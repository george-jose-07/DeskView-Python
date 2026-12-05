import asyncio
import base64
import http.client
import io
import ipaddress
import json
import os
import platform
import queue
import random
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
import zlib
from concurrent.futures import ThreadPoolExecutor, wait as wait_for_futures

import firebase_admin
import psutil
import pyautogui
import pynvml
from aiortc import RTCPeerConnection, RTCSessionDescription
from firebase_admin import credentials, firestore, auth
from google.cloud.firestore_v1.base_query import FieldFilter
from mss import MSS
from PIL import Image, ImageDraw

# Folder that holds serviceAccountKey.json and device_id.txt
if getattr(sys, "frozen", False):  # running as a packaged .exe
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

_key_outside = os.path.join(BASE_DIR, "serviceAccountKey.json")
_key_inside = os.path.join(getattr(sys, "_MEIPASS", BASE_DIR), "serviceAccountKey.json")
cred = credentials.Certificate(_key_outside if os.path.exists(_key_outside) else _key_inside)
firebase_admin.initialize_app(cred)
db = firestore.client()

pynvml.nvmlInit()
gpu_handle = pynvml.nvmlDeviceGetHandleByIndex(0)

pyautogui.FAILSAFE = False  # a cursor in a screen corner must not abort remote control
pyautogui.PAUSE = 0         # no built-in delay after each action

DEVICE_ID_FILE = os.path.join(BASE_DIR, "device_id.txt")

LOG_FILE = os.path.join(BASE_DIR, "deskview.log")
if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 1_000_000:
    os.remove(LOG_FILE)  # keep the log file small


# ---------- log + status (the window reads these) ----------

log_queue = queue.Queue()
status = {"text": "Stopped"}


def log(message):
    line = f"{time.strftime('%H:%M:%S')}  {message}"
    log_queue.put(line)
    print(line)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def set_status(text):
    status["text"] = text

# ---------- screen quality ----------
# Each level trades sharpness against how much data has to travel:
# max_width: picture width sent to the phone (height follows the screen's shape)
# quality:   JPEG quality 1-95 (higher = sharper but bigger frames)
# fps:       maximum frames per second
# sharp:     better colour detail and scaling for text (bigger frames, slower)
QUALITY_LEVELS = [
    {"max_width": 480,  "quality": 30, "fps": 4,  "sharp": False},  # 0
    {"max_width": 640,  "quality": 35, "fps": 5,  "sharp": False},  # 1  low
    {"max_width": 800,  "quality": 45, "fps": 6,  "sharp": False},  # 2
    {"max_width": 960,  "quality": 50, "fps": 8,  "sharp": False},  # 3  medium
    {"max_width": 1280, "quality": 60, "fps": 10, "sharp": False},  # 4  high
    {"max_width": 1600, "quality": 70, "fps": 12, "sharp": True},   # 5
    {"max_width": 1920, "quality": 75, "fps": 15, "sharp": True},   # 6  ultra
]
PRESET_LEVELS = {"low": 1, "medium": 3, "high": 4, "ultra": 6}
AUTO_MAX_LEVEL = 5  # "auto" never goes above this; ultra is chosen by hand

# A WebRTC data channel message must stay under 256 KB, so a bigger frame is re-encoded smaller
MAX_FRAME_BYTES = 240_000

screen_settings = {"preset": "medium", "auto": False, "level": 3}

# The screen being viewed. monitor: index into the list below (0 = all screens together).
# rect: (left, top, width, height) of that screen on the Windows desktop.
view = {"monitor": None, "rect": None}


def list_monitors():
    """Every screen on this PC as mss sees it. Entry 0 is all screens together."""
    with MSS() as sct:
        return [dict(m) for m in sct.monitors]


def default_monitor_index(monitors):
    """The primary screen is the one at the desktop origin."""
    for i, m in enumerate(monitors):
        if i > 0 and m["left"] == 0 and m["top"] == 0:
            return i
    return 1 if len(monitors) > 1 else 0

# ---------- device identity + account ----------

def get_or_create_device_id():
    if os.path.exists(DEVICE_ID_FILE):
        with open(DEVICE_ID_FILE) as f:
            return f.read().strip()
    new_id = str(uuid.uuid4())
    with open(DEVICE_ID_FILE, "w") as f:
        f.write(new_id)
    return new_id


DEVICE_ID = get_or_create_device_id()


class DeviceOwnedByOther(Exception):
    """This laptop is already registered to a different account."""


def register_device(user):
    """Adds this laptop to the signed-in account and refreshes its static details.
    Returns True if remote access is currently ON."""
    doc_ref = db.collection("devices").document(DEVICE_ID)
    doc = doc_ref.get()
    existing = doc.to_dict() if doc.exists else {}

    owner = existing.get("owner_uid")
    if owner and owner != user["uid"]:
        raise DeviceOwnedByOther(
            "This laptop already belongs to another account "
            f"({existing.get('owner_email', 'unknown')}). Remove it from that account first."
        )

    profile = {
        "name": platform.node(),
        "os": platform.platform(),
        "ram_total_gb": round(psutil.virtual_memory().total / (1024**3), 2),
        "storage_total_gb": round(psutil.disk_usage("D:\\").total / (1024**3), 2),
        "gpu_name": pynvml.nvmlDeviceGetName(gpu_handle),
        "owner_uid": user["uid"],
        "owner_email": user["email"],
    }
    if not doc.exists:
        profile["access_granted"] = False
        profile["created_at"] = firestore.SERVER_TIMESTAMP
        log("This laptop was added to your account")
    doc_ref.set(profile, merge=True)
    return bool(existing.get("access_granted", False))


def set_access(granted):
    """Turns remote access on or off for this laptop (one Firestore write)."""
    db.collection("devices").document(DEVICE_ID).set(
        {"access_granted": bool(granted)}, merge=True
    )

def clean_name(value, limit=40):
    """A short, printable name from text typed by a person."""
    text = " ".join(str(value or "").split())
    text = "".join(c for c in text if c.isprintable())
    return text[:limit].strip()


def set_display_name(name):
    """The friendly name shown for this laptop on your phone. Empty = use the PC's own name."""
    db.collection("devices").document(DEVICE_ID).set(
        {"display_name": clean_name(name)}, merge=True
    )

def set_view_options(view_only, locked):
    """View only: the phone can watch but not control. Locked: only this laptop can change it."""
    db.collection("devices").document(DEVICE_ID).set(
        {"view_only": bool(view_only), "view_only_locked": bool(locked)}, merge=True
    )

def set_online(flag):
    """Written once when the server starts and once when it stops."""
    try:
        db.collection("devices").document(DEVICE_ID).set({"online": bool(flag)}, merge=True)
    except Exception as e:
        log(f"Could not update the online flag: {e}")


def list_devices(owner_uid):
    """The devices that belong to this account."""
    docs = db.collection("devices").where(
        filter=FieldFilter("owner_uid", "==", owner_uid)
    ).stream()
    devices = []
    for doc in docs:
        d = doc.to_dict()
        devices.append({
            "id": doc.id,
            "name": d.get("display_name") or d.get("name", "Unknown"),
            "access_granted": bool(d.get("access_granted")),
            "online": bool(d.get("online")),
            "view_only": bool(d.get("view_only")),
            "view_only_locked": bool(d.get("view_only_locked")),
        })
    devices.sort(key=lambda device: device["name"].lower())
    return devices


def remove_device(device_id, owner_uid):
    ref = db.collection("devices").document(device_id)
    doc = ref.get()
    if not doc.exists or doc.to_dict().get("owner_uid") != owner_uid:
        raise RuntimeError("That device is not on your account.")
    ref.delete()


# ---------- helpers ----------

def clear_old_session(call_ref):
    """Cleanup of leftovers, done once each time the server starts."""
    for doc in call_ref.collection("callerCandidates").stream():
        doc.reference.delete()
    call_ref.delete()


def get_wifi_info():
    result = subprocess.run(
        ["netsh", "wlan", "show", "interfaces"], capture_output=True, text=True,
        creationflags=subprocess.CREATE_NO_WINDOW,  # no console window in the packaged app
    )
    raw = result.stdout

    def extract(field):
        match = re.search(rf"{field}\s*:\s*(.+)", raw)
        return match.group(1).strip() if match else None

    return {
        "ssid": extract("SSID"),
        "signal_percent": extract("Signal"),
        "band": extract("Band"),
        "channel": extract("Channel"),
        "receive_rate_mbps": extract("Receive rate \\(Mbps\\)"),
        "transmit_rate_mbps": extract("Transmit rate \\(Mbps\\)"),
        "state": extract("State"),
    }


# ---------- live readings (what the phone dashboard shows) ----------
# Everything below only reads and measures. Nothing here starts, stops or changes anything.

stats_lock = threading.Lock()
_rate_prev = {"at": None, "down": 0, "up": 0, "read": 0, "write": 0}
_proc_state = {"at": 0.0, "prev": {}, "top_cpu": [], "top_ram": []}


def _nvml(read):
    """One GPU-driver reading; None when this GPU does not offer it."""
    try:
        return read()
    except Exception:
        return None


def throttle_reason(mask):
    """Why the GPU is being slowed down, in plain words ('' when it isn't)."""
    if not mask:
        return ""
    if mask & (0x20 | 0x40):
        return "temperature"
    if mask & (0x4 | 0x80):
        return "power limit"
    if mask & 0x8:
        return "hardware slowdown"
    return ""


def gpu_hardware():
    h = gpu_handle

    def reasons():
        fn = (getattr(pynvml, "nvmlDeviceGetCurrentClocksEventReasons", None)
              or getattr(pynvml, "nvmlDeviceGetCurrentClocksThrottleReasons", None))
        return fn(h) if fn else None

    temp = _nvml(lambda: pynvml.nvmlDeviceGetTemperature(h, pynvml.NVML_TEMPERATURE_GPU))
    temp_limit = _nvml(lambda: pynvml.nvmlDeviceGetTemperatureThreshold(
        h, pynvml.NVML_TEMPERATURE_THRESHOLD_SLOWDOWN))
    power = _nvml(lambda: pynvml.nvmlDeviceGetPowerUsage(h))              # milliwatts
    power_limit = _nvml(lambda: pynvml.nvmlDeviceGetEnforcedPowerLimit(h))
    core = _nvml(lambda: pynvml.nvmlDeviceGetClockInfo(h, pynvml.NVML_CLOCK_GRAPHICS))
    core_max = _nvml(lambda: pynvml.nvmlDeviceGetMaxClockInfo(h, pynvml.NVML_CLOCK_GRAPHICS))
    mem_clock = _nvml(lambda: pynvml.nvmlDeviceGetClockInfo(h, pynvml.NVML_CLOCK_MEM))
    mem_max = _nvml(lambda: pynvml.nvmlDeviceGetMaxClockInfo(h, pynvml.NVML_CLOCK_MEM))
    fan = _nvml(lambda: pynvml.nvmlDeviceGetFanSpeed(h))
    vram = _nvml(lambda: pynvml.nvmlDeviceGetMemoryInfo(h))

    return {
        "temp_c": temp,
        "temp_limit_c": temp_limit,
        "power_w": round(power / 1000, 1) if power is not None else None,
        "power_limit_w": round(power_limit / 1000) if power_limit else None,
        "core_mhz": core,
        "core_max_mhz": core_max,
        "mem_mhz": mem_clock,
        "mem_max_mhz": mem_max,
        "fan_pct": fan,
        "vram_used_gb": round(vram.used / 1024**3, 2) if vram else None,
        "vram_total_gb": round(vram.total / 1024**3, 2) if vram else None,
        "throttle": throttle_reason(_nvml(reasons) or 0),
    }


def measure_rates():
    """Network and disk speed since the previous reading, in bytes per second."""
    now = time.time()
    down = up = 0
    try:
        for name, c in psutil.net_io_counters(pernic=True).items():
            lowered = name.lower()
            if "loopback" in lowered or "pseudo" in lowered:
                continue
            down += c.bytes_recv
            up += c.bytes_sent
    except Exception:
        pass
    read = write = 0
    try:
        io = psutil.disk_io_counters()
        if io:
            read, write = io.read_bytes, io.write_bytes
    except Exception:
        pass

    prev = dict(_rate_prev)
    _rate_prev.update(at=now, down=down, up=up, read=read, write=write)
    if prev["at"] is None or now <= prev["at"]:
        return {"net_down_bps": 0, "net_up_bps": 0, "disk_read_bps": 0, "disk_write_bps": 0}
    seconds = now - prev["at"]

    def rate(current, before):
        return max(0, int((current - before) / seconds))  # a counter that restarted counts as 0

    return {
        "net_down_bps": rate(down, prev["down"]),
        "net_up_bps": rate(up, prev["up"]),
        "disk_read_bps": rate(read, prev["read"]),
        "disk_write_bps": rate(write, prev["write"]),
    }


def top_processes():
    """The programs using the most CPU and memory. Recomputed about every 5 seconds."""
    state = _proc_state
    now = time.time()
    if now - state["at"] < 4.5:
        return state["top_cpu"], state["top_ram"]
    elapsed = now - state["at"] if state["at"] else 0
    ncpu = psutil.cpu_count() or 1
    cpu_by, ram_by, prev = {}, {}, {}
    for p in psutil.process_iter(["pid", "name", "memory_info", "cpu_times"]):
        try:
            info = p.info
            pid = info["pid"]
            if pid == 0:
                continue  # System Idle Process
            name = info["name"] or "?"
            if name.lower().endswith(".exe"):
                name = name[:-4]
            mem = info["memory_info"]
            if mem:
                ram_by[name] = ram_by.get(name, 0) + mem.rss
            times = info["cpu_times"]
            if times:
                total = times.user + times.system
                prev[pid] = total
                if elapsed > 0 and pid in state["prev"]:
                    used = total - state["prev"][pid]
                    if used > 0:
                        cpu_by[name] = cpu_by.get(name, 0) + used
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    state["prev"] = prev
    state["at"] = now
    if elapsed > 0:
        busiest = sorted(cpu_by.items(), key=lambda kv: kv[1], reverse=True)[:6]
        state["top_cpu"] = [
            {"name": n, "value": round(min(100.0, secs / elapsed / ncpu * 100), 1)}
            for n, secs in busiest
        ]
    biggest = sorted(ram_by.items(), key=lambda kv: kv[1], reverse=True)[:6]
    state["top_ram"] = [{"name": n, "value": round(b / 1048576)} for n, b in biggest]  # MB
    return state["top_cpu"], state["top_ram"]


def battery_info():
    try:
        b = psutil.sensors_battery()
    except Exception:
        return None
    if b is None:
        return None  # a desktop PC, or no battery found
    minutes = None
    if b.secsleft is not None and b.secsleft >= 0 and not b.power_plugged:
        minutes = int(b.secsleft // 60)
    return {"percent": round(b.percent), "plugged": bool(b.power_plugged), "minutes_left": minutes}


def drive_list():
    drives = []
    for part in psutil.disk_partitions(all=False):
        if "fixed" not in part.opts:
            continue  # skip CD drives and USB sticks
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except OSError:
            continue
        drives.append({
            "name": part.device.rstrip("\\"),
            "total_gb": round(usage.total / 1024**3, 1),
            "free_gb": round(usage.free / 1024**3, 1),
            "percent": usage.percent,
        })
    return drives


def collect_stats():
    # Blocking (cpu_percent waits 1s), so it is always called via a thread
    with stats_lock:
        cores = psutil.cpu_percent(interval=1, percpu=True)
        mem = psutil.virtual_memory()
        disk = psutil.disk_usage("D:\\")
        top_cpu, top_ram = top_processes()
        data = {
            "cpu_percent": round(sum(cores) / len(cores), 1) if cores else 0.0,
            "cpu_cores": [round(c) for c in cores],
            "ram_percent": mem.percent,
            "ram_used_gb": round(mem.used / 1024**3, 2),
            "ram_total_gb": round(mem.total / 1024**3, 2),
            "disk_percent": disk.percent,
            "disk_total_gb": round(disk.total / 1024**3, 2),
            "drives": drive_list(),
            "gpu_percent": pynvml.nvmlDeviceGetUtilizationRates(gpu_handle).gpu,
            "gpu_name": pynvml.nvmlDeviceGetName(gpu_handle),
            "gpu_hw": gpu_hardware(),
            "top_cpu": top_cpu,
            "top_ram": top_ram,
            "battery": battery_info(),
            "uptime_s": int(time.time() - psutil.boot_time()),
            "wifi": get_wifi_info(),
        }
        data.update(measure_rates())
        return data


# ---------- remote control ----------

# Special keys the phone may press
ALLOWED_KEYS = {
    "enter", "backspace", "tab", "esc", "space", "delete",
    "up", "down", "left", "right", "home", "end", "pageup", "pagedown",
}
# Keys the phone may use inside a shortcut such as Ctrl+C
MODIFIER_KEYS = {"ctrl", "alt", "shift", "win"}
SHORTCUT_KEYS = (ALLOWED_KEYS | set("abcdefghijklmnopqrstuvwxyz0123456789")
                 | {f"f{n}" for n in range(1, 13)})

held_buttons = set()  # mouse buttons currently held down by the phone


def release_all_inputs():
    """Lets go of any mouse button the phone is holding, so a dropped
    connection can never leave a button stuck down."""
    for button in list(held_buttons):
        try:
            pyautogui.mouseUp(button=button)
        except Exception:
            pass
    held_buttons.clear()


def to_pixels(msg):
    """Positions arrive as fractions (0..1) of the picture the phone shows, which is
    the screen being viewed right now (not always the primary one)."""
    left, top, width, height = view["rect"] or (0, 0, *pyautogui.size())
    x = left + int(min(max(float(msg["x"]), 0.0), 1.0) * (width - 1))
    y = top + int(min(max(float(msg["y"]), 0.0), 1.0) * (height - 1))
    return x, y


def button_name(msg):
    return "right" if msg.get("button") == "right" else "left"


def handle_control(raw):
    """Runs one command from the phone. Anything unexpected is ignored."""
    try:
        msg = json.loads(raw)
        kind = msg.get("type")

        # In view-only mode nothing from the phone may move the mouse or type.
        # Switching screens and changing the picture quality still work.
        if live.view_only and kind not in ("quality", "monitor"):
            release_all_inputs()
            return

        if kind == "move":
            x, y = to_pixels(msg)
            if held_buttons:  # a button is down, so this is a drag
                pyautogui.dragTo(x, y, button=next(iter(held_buttons)), mouseDownUp=False)
            else:
                pyautogui.moveTo(x, y)

        elif kind == "click":
            x, y = to_pixels(msg)
            pyautogui.click(x, y, button=button_name(msg))

        elif kind == "mousedown":
            x, y = to_pixels(msg)
            button = button_name(msg)
            pyautogui.mouseDown(x, y, button=button)
            held_buttons.add(button)

        elif kind == "mouseup":
            button = button_name(msg)
            pyautogui.mouseUp(button=button)
            held_buttons.discard(button)

        elif kind == "scroll":
            amount = int(max(min(float(msg["dy"]), 1200), -1200))
            pyautogui.scroll(amount)

        elif kind == "type":
            text = str(msg.get("text", ""))[:200]  # cap the length
            pyautogui.write(text, interval=0)

        elif kind == "key":
            key = str(msg.get("key", ""))
            if key in ALLOWED_KEYS:
                pyautogui.press(key)

        elif kind == "hotkey":
            keys = [str(k).lower() for k in msg.get("keys", [])][:4]
            if keys and all(k in MODIFIER_KEYS or k in SHORTCUT_KEYS for k in keys):
                pyautogui.hotkey(*keys)

        elif kind == "quality":
            preset = str(msg.get("preset", ""))
            if preset == "auto":
                screen_settings.update(preset="auto", auto=True, level=3)
                log("Screen quality set to: auto")
            elif preset in PRESET_LEVELS:
                screen_settings.update(preset=preset, auto=False, level=PRESET_LEVELS[preset])
                log(f"Screen quality set to: {preset}")

        elif kind == "monitor":
            try:
                view["monitor"] = int(msg.get("index"))
            except (TypeError, ValueError):
                pass  # the stream loop picks a valid screen
    except Exception as e:
        log(f"Ignored a bad control message: {e}")

# ---------- channel workers ----------

async def send_stats(channel):
    log("Stats streaming started")
    while channel.readyState == "open":
        try:
            data = await asyncio.to_thread(collect_stats)
            channel.send(json.dumps(data))
        except Exception as e:
            log(f"Stats send failed: {e}")
            break
        await asyncio.sleep(1.5)
    log("Stats streaming stopped")


def encode_frame(raw, size, cursor, settings):
    """Resize + draw the mouse pointer + JPEG-encode. Runs in a worker thread so it
    never blocks the connection. cursor is None when the pointer is on another screen."""
    img = Image.frombytes("RGB", size, raw, "raw", "BGRX")

    scale = min(1.0, settings["max_width"] / img.width)
    if scale < 1.0:
        resample = Image.Resampling.BICUBIC if settings["sharp"] else Image.Resampling.BILINEAR
        img = img.resize((int(img.width * scale), int(img.height * scale)), resample)

    # The screen capture does not include the mouse pointer, so draw a marker
    if cursor is not None:
        cx, cy = int(cursor[0] * img.width), int(cursor[1] * img.height)
        r = max(4, img.width // 120)
        ImageDraw.Draw(img).ellipse((cx - r, cy - r, cx + r, cy + r),
                                    outline=(255, 0, 0), width=2)

    quality = settings["quality"]
    subsampling = 0 if settings["sharp"] else 2  # 0 keeps coloured text crisp
    buffer = io.BytesIO()
    img.save(buffer, format="JPEG", quality=quality, subsampling=subsampling)
    while buffer.tell() > MAX_FRAME_BYTES and quality > 15:
        quality -= 10
        buffer = io.BytesIO()
        img.save(buffer, format="JPEG", quality=quality, subsampling=subsampling)
    return buffer.getvalue()


async def stream_screen(channel):
    screen_settings.update(preset="medium", auto=False, level=3)  # every viewing starts on Medium
    view["monitor"] = None   # start on the primary screen
    sct = MSS()
    monitors = []
    current = None           # the screen being streamed (index into monitors)
    listed_at = 0.0
    last_info = None         # what the phone was last told
    last_key = None
    window_start = time.perf_counter()
    waited = 0.0             # time spent waiting for a congested connection
    calm_windows = 0
    no_upgrade_until = 0.0
    log("Screen streaming started")

    while channel.readyState == "open":
        started = time.perf_counter()

        # Which screen? Re-read the list now and then (screens can be plugged in or out)
        if current is None or view["monitor"] != current or started - listed_at > 10:
            monitors = list_monitors()
            listed_at = started
            wanted = view["monitor"]
            if wanted is None or not 0 <= wanted < len(monitors):
                wanted = default_monitor_index(monitors)
            if wanted != current:
                last_key = None
            current = wanted
            view["monitor"] = current
            m = monitors[current]
            view["rect"] = (m["left"], m["top"], m["width"], m["height"])

        # Auto quality: step down fast when the connection can't keep up, back up slowly
        if started - window_start >= 2.0:
            if screen_settings["auto"]:
                level = screen_settings["level"]
                busy = waited / (started - window_start)
                if busy > 0.30 and level > 0:
                    screen_settings["level"] = level - 1
                    no_upgrade_until = started + 30
                    calm_windows = 0
                elif busy < 0.05:
                    calm_windows += 1
                    if (calm_windows >= 3 and level < AUTO_MAX_LEVEL
                            and started >= no_upgrade_until):
                        screen_settings["level"] = level + 1
                        calm_windows = 0
                else:
                    calm_windows = 0
            window_start, waited = started, 0.0

        level = screen_settings["level"]
        settings = QUALITY_LEVELS[level]

        # Tell the phone which screens exist and what quality is being sent (only when it changes)
        info = json.dumps({
            "type": "screen_info",
            "monitors": [{"index": i, "width": mon["width"], "height": mon["height"]}
                         for i, mon in enumerate(monitors)],
            "monitor": current,
            "preset": screen_settings["preset"],
            "width": settings["max_width"],
        })
        if info != last_info:
            last_info = info
            try:
                channel.send(info)
            except Exception as e:
                log(f"Screen send failed: {e}")
                break

        # Previous frame still on its way out: wait instead of piling up
        if channel.bufferedAmount > 65536:
            await asyncio.sleep(0.02)
            waited += 0.02
            continue

        try:
            shot = sct.grab(monitors[current])
        except Exception as e:
            log(f"Screen capture failed: {e}")
            listed_at = 0.0  # re-read the screen list and try again
            await asyncio.sleep(1)
            continue

        left, top, width, height = view["rect"]
        pos = pyautogui.position()
        inside = left <= pos.x < left + width and top <= pos.y < top + height
        cursor = ((pos.x - left) / width, (pos.y - top) / height) if inside else None

        # Skip the frame when nothing changed (screen, pointer, screen choice or quality)
        key = (zlib.crc32(shot.raw), current, level,
               None if cursor is None else (round(cursor[0], 3), round(cursor[1], 3)))
        if key != last_key:
            last_key = key
            frame = await asyncio.to_thread(
                encode_frame, shot.raw, shot.size, cursor, settings
            )
            try:
                channel.send(frame)
            except Exception as e:
                log(f"Screen send failed: {e}")
                break

        elapsed = time.perf_counter() - started
        await asyncio.sleep(max(0.0, 1 / settings["fps"] - elapsed))

    log("Screen streaming stopped")

# ---------- device details (read-only) ----------
# The phone asks "what hardware is this?" and the laptop answers from its own fixed code.
# Nothing the phone sends is ever run: the only PowerShell text used is the fixed block below.

DETAILS_SCRIPT = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'SilentlyContinue'
$ProgressPreference = 'SilentlyContinue'
function T($x) { if ($null -eq $x) { return '' }; return (([string]$x -replace '\s+', ' ').Trim()) }
function D($x) { try { return ([datetime]$x).ToString('yyyy-MM-dd') } catch { return '' } }

$cpu = @(Get-CimInstance Win32_Processor | ForEach-Object {
  @{ name = (T $_.Name); maker = (T $_.Manufacturer); cores = [int]$_.NumberOfCores;
     threads = [int]$_.NumberOfLogicalProcessors; max_mhz = [int]$_.MaxClockSpeed;
     l2_kb = [int]$_.L2CacheSize; l3_kb = [int]$_.L3CacheSize; socket = (T $_.SocketDesignation);
     arch = [int]$_.Architecture; virtualization = $_.VirtualizationFirmwareEnabled } })

$gpu = @(Get-CimInstance Win32_VideoController | ForEach-Object {
  @{ name = (T $_.Name); adapter_ram = [double]$_.AdapterRAM; driver = (T $_.DriverVersion);
     driver_date = (D $_.DriverDate); width = [int]$_.CurrentHorizontalResolution;
     height = [int]$_.CurrentVerticalResolution; hz = [int]$_.CurrentRefreshRate } })

$sticks = @(Get-CimInstance Win32_PhysicalMemory | ForEach-Object {
  $mhz = [int]$_.ConfiguredClockSpeed; if ($mhz -le 0) { $mhz = [int]$_.Speed }
  @{ bytes = [double]$_.Capacity; mhz = $mhz; type = [int]$_.SMBIOSMemoryType; form = [int]$_.FormFactor;
     maker = (T $_.Manufacturer); part = (T $_.PartNumber); slot = (T $_.DeviceLocator) } })
$ramArray = Get-CimInstance Win32_PhysicalMemoryArray | Select-Object -First 1
$cs = Get-CimInstance Win32_ComputerSystem
$os = Get-CimInstance Win32_OperatingSystem
$bb = Get-CimInstance Win32_BaseBoard
$bi = Get-CimInstance Win32_BIOS

$disks = @()
try {
  $disks = @(Get-PhysicalDisk -ErrorAction Stop | ForEach-Object {
    @{ name = (T $_.FriendlyName); bytes = [double]$_.Size; kind = (T $_.MediaType); bus = (T $_.BusType);
       health = (T $_.HealthStatus); firmware = (T $_.FirmwareVersion) } })
} catch { }
if ($disks.Count -eq 0) {
  $disks = @(Get-CimInstance Win32_DiskDrive | ForEach-Object {
    @{ name = (T $_.Model); bytes = [double]$_.Size; kind = ''; bus = (T $_.InterfaceType);
       health = ''; firmware = (T $_.FirmwareRevision) } })
}

$result = @{
  cpu = $cpu; gpu = $gpu; disks = $disks
  ram = @{ sticks = $sticks; slots = [int]$ramArray.MemoryDevices; total_bytes = [double]$cs.TotalPhysicalMemory }
  system = @{ maker = (T $cs.Manufacturer); model = (T $cs.Model); type = (T $cs.SystemType);
              os = (T $os.Caption); os_version = (T $os.Version); os_build = (T $os.BuildNumber);
              os_arch = (T $os.OSArchitecture); installed = (D $os.InstallDate) }
  board = @{ maker = (T $bb.Manufacturer); product = (T $bb.Product) }
  bios = @{ maker = (T $bi.Manufacturer); version = (T $bi.SMBIOSBIOSVersion); date = (D $bi.ReleaseDate) }
}
ConvertTo-Json -InputObject $result -Depth 6 -Compress
"""

MEMORY_TYPES = {20: "DDR", 21: "DDR2", 24: "DDR3", 26: "DDR4", 27: "LPDDR", 28: "LPDDR2",
                29: "LPDDR3", 30: "LPDDR4", 34: "DDR5", 35: "LPDDR5"}
FORM_FACTORS = {8: "DIMM", 12: "SODIMM"}
ARCHITECTURES = {0: "x86", 5: "ARM", 9: "x64", 12: "ARM64"}
_details_cache = {"at": 0.0, "data": None}


def _as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _clean_cpu_name(name):
    name = re.sub(r"\((R|TM|r|tm)\)", "", name or "")
    name = re.sub(r"\s*CPU\s*@\s*[\d.]+\s*GHz", "", name)
    name = re.sub(r"\s+\d+-Core Processor", "", name)
    return " ".join(name.split())


def read_device_details():
    """One read-only snapshot of this PC's hardware. Takes a few seconds."""
    encoded = base64.b64encode(DETAILS_SCRIPT.encode("utf-16-le")).decode()
    done = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-EncodedCommand", encoded],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    start = done.stdout.find("{")
    if start < 0:
        raise RuntimeError((done.stderr or "Windows did not return any details").strip()[:200])
    raw = json.loads(done.stdout[start:])

    # processor
    cpus = _as_list(raw.get("cpu"))
    cpu = None
    if cpus:
        first = cpus[0]
        maker = first.get("maker") or ""
        maker = {"GenuineIntel": "Intel", "AuthenticAMD": "AMD"}.get(maker, maker)
        cpu = {
            "name": _clean_cpu_name(first.get("name")),
            "maker": maker or None,
            "cores": sum(int(c.get("cores") or 0) for c in cpus),
            "threads": sum(int(c.get("threads") or 0) for c in cpus),
            "sockets": len(cpus),
            "max_mhz": first.get("max_mhz") or None,
            "l2_kb": sum(int(c.get("l2_kb") or 0) for c in cpus) or None,
            "l3_kb": sum(int(c.get("l3_kb") or 0) for c in cpus) or None,
            "socket": first.get("socket") or None,
            "arch": ARCHITECTURES.get(first.get("arch")),
            "virtualization": first.get("virtualization"),
        }

    # graphics cards (the NVIDIA card's memory and driver come from the driver itself,
    # because Windows can't report more than 4 GB here)
    nvidia_vram = _nvml(lambda: pynvml.nvmlDeviceGetMemoryInfo(gpu_handle).total)
    nvidia_driver = _nvml(lambda: pynvml.nvmlSystemGetDriverVersion())
    if isinstance(nvidia_driver, bytes):
        nvidia_driver = nvidia_driver.decode(errors="replace")
    gpus, used_nvidia = [], False
    for g in _as_list(raw.get("gpu")):
        name = g.get("name") or ""
        if not name:
            continue
        vram, approx, driver = None, False, g.get("driver") or None
        if "nvidia" in name.lower() and not used_nvidia and nvidia_vram:
            used_nvidia = True
            vram = nvidia_vram
            driver = nvidia_driver or driver
        else:
            adapter = float(g.get("adapter_ram") or 0)
            if 0 < adapter < 4_290_000_000:
                vram = adapter
            else:
                approx = adapter >= 4_290_000_000
        resolution = None
        if (g.get("width") or 0) > 0:
            resolution = f"{g['width']} x {g['height']}"
            if (g.get("hz") or 0) > 0:
                resolution += f" at {g['hz']} Hz"
        gpus.append({
            "name": name,
            "vram_gb": round(vram / 1024**3, 1) if vram else None,
            "vram_approx": approx,
            "driver": driver,
            "driver_date": g.get("driver_date") or None,
            "resolution": resolution,
        })

    # memory
    ram_raw = raw.get("ram") or {}
    sticks = [{
        "slot": s.get("slot") or None,
        "gb": round(float(s.get("bytes") or 0) / 1024**3),
        "mhz": s.get("mhz") or None,
        "type": MEMORY_TYPES.get(s.get("type")),
        "form": FORM_FACTORS.get(s.get("form")),
        "maker": s.get("maker") or None,
        "part": s.get("part") or None,
    } for s in _as_list(ram_raw.get("sticks"))]
    speeds = [s["mhz"] for s in sticks if s["mhz"]]
    ram = {
        "total_gb": round(float(ram_raw.get("total_bytes") or 0) / 1024**3, 1),
        "slots": ram_raw.get("slots") or None,
        "type": next((s["type"] for s in sticks if s["type"]), None),
        "mhz": max(speeds) if speeds else None,
        "sticks": sticks,
    }

    # drives
    disks = []
    for d in _as_list(raw.get("disks")):
        kind, bus = d.get("kind") or "", d.get("bus") or ""
        parts = []
        if kind and kind.lower() != "unspecified":
            parts.append(kind)
        if bus:
            parts.append(bus)
        disks.append({
            "name": d.get("name") or "Disk",
            "size_gb": round(float(d.get("bytes") or 0) / 1e9),
            "kind": " · ".join(parts) or None,
            "health": d.get("health") or None,
            "firmware": d.get("firmware") or None,
        })

    system, board, bios = raw.get("system") or {}, raw.get("board") or {}, raw.get("bios") or {}
    return {
        "system": {k: system.get(k) or None for k in (
            "maker", "model", "type", "os", "os_version", "os_build", "os_arch", "installed")},
        "cpu": cpu,
        "gpus": gpus,
        "ram": ram,
        "disks": disks,
        "board": {"maker": board.get("maker") or None, "product": board.get("product") or None},
        "bios": {"maker": bios.get("maker") or None, "version": bios.get("version") or None,
                 "date": bios.get("date") or None},
        "read_at": time.strftime("%H:%M"),
    }


async def get_device_details(fresh=False):
    if not fresh and _details_cache["data"] and time.time() - _details_cache["at"] < 600:
        return _details_cache["data"]  # hardware rarely changes, so a read is reused for 10 minutes
    data = await asyncio.to_thread(read_device_details)
    _details_cache["data"], _details_cache["at"] = data, time.time()
    return data


def attach_info_channel(channel):
    """The 'info' channel: read-only questions from the phone. The laptop answers from its
    own fixed code, and nothing the phone sends is ever executed."""

    def reply(**data):
        try:
            channel.send(json.dumps(data))
        except Exception as e:
            log(f"Could not send an info reply: {e}")

    async def answer(op, req, msg):
        try:
            if op == "device":
                log("Phone asked for this PC's details")
                reply(op=op, id=req, data=await get_device_details(bool(msg.get("fresh"))))
            elif op == "wifi":
                reply(op=op, id=req, data=await asyncio.to_thread(read_wifi_connection))
            elif op == "wifi_quality":
                log("Phone asked for a connection quality check")
                reply(op=op, id=req, data=await check_connection_quality())
            elif op == "wifi_scan":
                log("Phone asked for the nearby Wi-Fi networks")
                reply(op=op, id=req, data=await asyncio.to_thread(scan_wifi))
            elif op == "lan_scan":
                log("Phone asked for the devices on the network")
                reply(op=op, id=req, data=await run_exclusive("lan", scan_lan))
            elif op == "speed_latency":
                log("Phone started an internet speed test")
                reply(op=op, id=req, data=await run_exclusive("speed", speed_latency))
            elif op == "speed_down":
                reply(op=op, id=req, data=await run_exclusive("speed", speed_download))
            elif op == "speed_up":
                reply(op=op, id=req, data=await run_exclusive("speed", speed_upload))
            elif op == "network_history":
                reply(op=op, id=req, data=network_monitor.snapshot())
            else:
                reply(op="error", id=req, message="Unknown request")
        except RuntimeError as e:  # plain-language messages written in this file
            reply(op="error", id=req, message=str(e))
        except Exception as e:
            log(f"Could not read the details: {e}")
            reply(op="error", id=req, message="The laptop could not read that information")

    @channel.on("message")
    def on_message(message):
        if isinstance(message, bytes):
            return
        try:
            msg = json.loads(message)
        except ValueError:
            return
        op, req = msg.get("op"), msg.get("id")
        if op == "hello":
            reply(op="hello")  # lets the phone know the channel is ready
        else:
            asyncio.ensure_future(answer(op, req, msg))

# ---------- Wi-Fi details (read-only) ----------
# Everything here only looks: it reads the Wi-Fi connection, sends a few harmless test pings
# and one DNS question, and lists the networks Windows already sees. Nothing is changed.

NETWORK_SCRIPT = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'SilentlyContinue'
$rows = @(Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway -and $_.NetAdapter.Status -eq 'Up' } | ForEach-Object {
  @{ alias = [string]$_.InterfaceAlias
     ipv4 = [string]($_.IPv4Address | Select-Object -First 1).IPAddress
     prefix = [int]($_.IPv4Address | Select-Object -First 1).PrefixLength
     gateway = [string]($_.IPv4DefaultGateway | Select-Object -First 1).NextHop
     dns = @($_.DNSServer | Where-Object { $_.AddressFamily -eq 2 } | ForEach-Object { $_.ServerAddresses }) } })
ConvertTo-Json -InputObject @{ rows = $rows } -Depth 5 -Compress
"""

INTERNET_TEST_IP = "1.1.1.1"  # Cloudflare's public DNS server, pinged to test the internet
_net_cache = {"at": 0.0, "data": None}
_quality_state = {"busy": False}


def _powershell_json(script, timeout=30):
    encoded = base64.b64encode(script.encode("utf-16-le")).decode()
    done = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-EncodedCommand", encoded],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    start = done.stdout.find("{")
    if start < 0:
        return None
    return json.loads(done.stdout[start:])


def network_config():
    """Laptop address, router and DNS servers of each connected network. Reused for a minute."""
    if _net_cache["data"] is not None and time.time() - _net_cache["at"] < 60:
        return _net_cache["data"]
    try:
        raw = _powershell_json(NETWORK_SCRIPT) or {}
    except Exception:
        raw = {}
    rows = _as_list(raw.get("rows"))
    _net_cache["data"], _net_cache["at"] = rows, time.time()
    return rows


def _ipv4_only(values):
    return [str(v) for v in _as_list(values) if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", str(v))]


def _number(text):
    """'79%' -> 79.0, '-65' -> -65.0, '866.7' -> 866.7"""
    m = re.search(r"-?\d+(?:\.\d+)?", text or "")
    return float(m.group()) if m else None


def read_wifi_connection():
    """The Wi-Fi connection as Windows reports it right now."""
    done = subprocess.run(
        ["netsh", "wlan", "show", "interfaces"],
        capture_output=True, text=True, errors="replace", timeout=15,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    fields = {}
    for line in done.stdout.splitlines():
        if ":" not in line:
            continue
        key, value = [p.strip() for p in line.split(":", 1)]
        fields.setdefault(key, value)  # the first line wins if a name appears twice

    connected = bool(fields.get("SSID")) and fields.get("State", "").lower() == "connected"
    rows = network_config()
    row = next((r for r in rows if r.get("alias") == fields.get("Name")), None)
    if row is None and rows:
        row = rows[0]  # not on Wi-Fi: use whichever network is carrying the traffic

    def when_connected(value):
        return value if connected else None

    channel = _number(fields.get("Channel"))
    return {
        "connected": connected,
        "ssid": when_connected(fields.get("SSID")),
        "bssid": when_connected(fields.get("AP BSSID") or fields.get("BSSID")),
        "radio": when_connected(fields.get("Radio type")),
        "band": when_connected(fields.get("Band")),
        "channel": int(channel) if (connected and channel) else None,
        "signal_percent": when_connected(_number(fields.get("Signal"))),
        "rssi_dbm": when_connected(_number(fields.get("Rssi"))),
        "rx_mbps": when_connected(_number(fields.get("Receive rate (Mbps)"))),
        "tx_mbps": when_connected(_number(fields.get("Transmit rate (Mbps)"))),
        "auth": when_connected(fields.get("Authentication")),
        "cipher": when_connected(fields.get("Cipher")),
        "adapter": fields.get("Description"),
        "local_ip": (row.get("ipv4") or None) if row else None,
        "router_ip": (row.get("gateway") or None) if row else None,
        "dns": _ipv4_only(row.get("dns")) if row else [],
    }


def _ping_stats(ip, count=8):
    """A few harmless test pings, sent with Windows' own ping tool."""
    done = subprocess.run(
        ["ping", "-n", str(count), "-w", "1000", ip],
        capture_output=True, text=True, errors="replace",
        timeout=count * 2 + 10, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    times = []
    for line in done.stdout.splitlines():
        if "TTL" not in line.upper():  # only the real replies, not the summary lines
            continue
        m = re.search(r"[=<]\s*(\d+)\s*ms", line, re.IGNORECASE)
        if m:
            times.append(int(m.group(1)))
    received = len(times)
    jitter = (sum(abs(a - b) for a, b in zip(times, times[1:])) / (received - 1)) if received > 1 else 0.0
    return {
        "ip": ip,
        "sent": count,
        "received": received,
        "loss_pct": round((count - received) / count * 100),
        "avg_ms": round(sum(times) / received, 1) if received else None,
        "min_ms": min(times) if received else None,
        "max_ms": max(times) if received else None,
        "jitter_ms": round(jitter, 1),
    }


def _dns_time_ms(server, name="example.com", timeout=2.0):
    """Asks one DNS server one question directly and times the answer."""
    query_id = random.randrange(65536)
    packet = struct.pack(">HHHHHH", query_id, 0x0100, 1, 0, 0, 0)
    for label in name.split("."):
        packet += bytes([len(label)]) + label.encode()
    packet += b"\x00" + struct.pack(">HH", 1, 1)  # type A, class IN
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        started = time.perf_counter()
        s.sendto(packet, (server, 53))
        data, _ = s.recvfrom(512)
    if len(data) < 12 or struct.unpack(">H", data[:2])[0] != query_id:
        raise ValueError("unexpected DNS reply")
    return (time.perf_counter() - started) * 1000


def _dns_check(server):
    times = []
    for _ in range(3):
        try:
            times.append(_dns_time_ms(server))
        except Exception:
            pass
    return {"server": server, "ms": round(sorted(times)[len(times) // 2], 1) if times else None}


def _verdict(info, router, internet, dns):
    """A plain-language reading of the test results."""
    messages, level = [], "good"
    order = {"good": 0, "warn": 1, "bad": 2}

    def note(new_level, text):
        nonlocal level
        messages.append(text)
        if order[new_level] > order[level]:
            level = new_level

    signal = info.get("signal_percent")
    if signal is not None and signal < 40:
        note("warn", f"The Wi-Fi signal is weak ({round(signal)}%). Moving closer to the router should help.")
    if router is None:
        note("warn", "No router address was found, so the router could not be tested.")
    elif router["received"] == 0:
        note("bad", "The router did not answer any test pings. The laptop may be disconnected from the network.")
    elif router["loss_pct"] >= 15 or (router["avg_ms"] or 0) > 100:
        note("bad", f"The connection to your router is poor ({router['loss_pct']}% lost, {router['avg_ms']} ms).")
    elif router["loss_pct"] >= 3 or (router["avg_ms"] or 0) > 30 or router["jitter_ms"] > 20:
        note("warn", f"The connection to your router is a little unstable ({router['loss_pct']}% lost, "
                     f"{router['avg_ms']} ms, jitter {router['jitter_ms']} ms).")
    router_ok = router is not None and router["received"] > 0
    if internet["received"] == 0:
        note("bad", "The router answers but the internet does not. The problem is beyond your router, "
                    "probably with your internet provider." if router_ok
             else "The internet test pings did not get through.")
    elif internet["loss_pct"] >= 5 or (internet["avg_ms"] or 0) > 150:
        note("warn", f"The internet connection is slow or unstable ({internet['loss_pct']}% lost, {internet['avg_ms']} ms).")
    if any(d["ms"] is None or d["ms"] > 200 for d in dns):
        note("warn", "A DNS server answers slowly or not at all, which makes websites slow to start loading.")
    if not messages:
        messages.append("Everything looks healthy: the Wi-Fi, the router, the internet and DNS all responded well.")
    return {"level": level, "messages": messages}


async def check_connection_quality():
    """About 10 seconds of test pings and DNS timing. One check at a time."""
    if _quality_state["busy"]:
        raise RuntimeError("A check is already running")
    _quality_state["busy"] = True
    try:
        info = await asyncio.to_thread(read_wifi_connection)
        router_ip = info.get("router_ip")
        dns_servers = (info.get("dns") or [])[:2] or [INTERNET_TEST_IP]

        tasks = {"internet": asyncio.to_thread(_ping_stats, INTERNET_TEST_IP)}
        if router_ip:
            tasks["router"] = asyncio.to_thread(_ping_stats, router_ip)
        for i, dns_server in enumerate(dns_servers):
            tasks[f"dns{i}"] = asyncio.to_thread(_dns_check, dns_server)
        results = dict(zip(tasks.keys(), await asyncio.gather(*tasks.values())))

        router, internet = results.get("router"), results["internet"]
        dns = [results[k] for k in results if k.startswith("dns")]
        return {
            "router": router,
            "internet": internet,
            "internet_ip": INTERNET_TEST_IP,
            "dns": dns,
            "verdict": _verdict(info, router, internet, dns),
            "read_at": time.strftime("%H:%M"),
        }
    finally:
        _quality_state["busy"] = False


def parse_networks(text):
    """Turns 'netsh wlan show networks mode=bssid' into networks and a flat list of access points."""
    networks, current, ap = [], None, None
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        m = re.match(r"^SSID\s+\d+\s*:\s*(.*)$", s)
        if m:
            current = {"ssid": m.group(1).strip() or "(hidden network)", "auth": None, "aps": []}
            networks.append(current)
            ap = None
            continue
        if current is None:
            continue
        m = re.match(r"^BSSID\s+\d+\s*:\s*(.+)$", s)
        if m:
            ap = {"bssid": m.group(1).strip().lower(), "signal": None, "radio": None,
                  "band": None, "channel": None}
            current["aps"].append(ap)
            continue
        if ":" not in s:
            continue
        key, value = [p.strip() for p in s.split(":", 1)]
        if ap is not None:
            if key == "Signal":
                ap["signal"] = int(_number(value) or 0)
            elif key == "Radio type":
                ap["radio"] = value
            elif key == "Band":
                ap["band"] = value
            elif key == "Channel":
                ap["channel"] = int(_number(value) or 0) or None
        elif key == "Authentication":
            current["auth"] = value

    flat, result = [], []
    for n in networks:
        good = [a for a in n["aps"] if a["signal"] is not None]
        for a in good:
            if not a["band"] and a["channel"]:
                a["band"] = "2.4 GHz" if a["channel"] <= 14 else "5 GHz"
            flat.append({"bssid": a["bssid"], "band": a["band"], "channel": a["channel"],
                         "signal": a["signal"]})
        if not good:
            continue
        best = max(good, key=lambda a: a["signal"])
        result.append({
            "ssid": n["ssid"], "signal": best["signal"], "band": best["band"],
            "channel": best["channel"], "radio": best["radio"], "auth": n["auth"],
            "aps": len(n["aps"]),
        })
    result.sort(key=lambda r: r["signal"], reverse=True)
    return result, flat


def channel_advice(band, channel, aps, own_bssid):
    """Which channel is quietest in the band this laptop uses. Advice only: nothing is changed."""
    if not band or not channel:
        return None
    others = [a for a in aps if a["band"] == band and a["channel"] and a["bssid"] != own_bssid]
    if band.startswith("2.4"):
        candidates = [1, 6, 11]  # the only channels that don't overlap each other

        def load(ch):
            return sum(a["signal"] for a in others if abs(a["channel"] - ch) <= 4)
    elif band.startswith("5"):
        candidates = [36, 40, 44, 48, 149, 153, 157, 161]

        def load(ch):
            return sum(a["signal"] for a in others if a["channel"] == ch)
    else:
        return None
    here = load(channel)
    best = min(candidates, key=load)
    neighbours = sum(1 for a in others if (abs(a["channel"] - channel) <= 4 if band.startswith("2.4")
                                           else a["channel"] == channel))
    if best != channel and load(best) + 40 < here:
        message = (f"Channel {channel} is shared with {neighbours} other access point(s). "
                   f"Channel {best} looks quieter, so it may give a steadier connection.")
    elif neighbours == 0:
        message = f"Channel {channel} has no other networks on it right now."
    else:
        message = f"Channel {channel} is shared with {neighbours} other access point(s), but no channel looks clearly better."
    return {"band": band, "channel": channel, "neighbours": neighbours, "suggested": best,
            "message": message}


def scan_wifi():
    """The networks Windows can see right now (Windows rescans by itself, so it can be a little old)."""
    done = subprocess.run(
        ["netsh", "wlan", "show", "networks", "mode=bssid"],
        capture_output=True, text=True, errors="replace", timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    networks, aps = parse_networks(done.stdout)
    me = read_wifi_connection()
    for n in networks:
        n["connected"] = bool(me.get("ssid")) and n["ssid"] == me["ssid"]
    advice = channel_advice(me.get("band"), me.get("channel"), aps, (me.get("bssid") or "").lower())
    return {"networks": networks[:20], "total": len(networks), "advice": advice,
            "read_at": time.strftime("%H:%M")}

# ---------- network tools (read-only) ----------
# Who is on your network, how fast your internet is, and a record of outages and data use.
# These only look and measure. Nothing is blocked, changed or started on any device.

SPEED_HOST = "speed.cloudflare.com"  # Cloudflare's public speed test
SPEED_HEADERS = {"User-Agent": "Mozilla/5.0 (DeskView speed test)"}
HISTORY_FILE = os.path.join(BASE_DIR, "network_history.json")
history_lock = threading.Lock()
_busy_ops = set()


async def run_exclusive(name, fn):
    """Runs a slow measurement in a worker thread, one at a time per kind."""
    if name in _busy_ops:
        raise RuntimeError("That check is already running")
    _busy_ops.add(name)
    try:
        return await asyncio.to_thread(fn)
    finally:
        _busy_ops.discard(name)


# --- devices on the network ---

def _poke_addresses(addresses):
    """Sends one tiny packet to each address. For an address on your own network, Windows first
    asks 'who has this IP?', and every device that exists answers. That fills Windows' own address
    list, which is then read. Nothing is installed or changed on any device."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setblocking(False)
        for ip in addresses:
            try:
                s.sendto(b"\x00", (ip, 9))
            except OSError:
                pass


def _read_arp(local_ip):
    """The addresses Windows has learned on this laptop's own network."""
    done = subprocess.run(
        ["arp", "-a"], capture_output=True, text=True, errors="replace",
        timeout=15, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    found, in_our_block = {}, False
    for line in done.stdout.splitlines():
        text = line.strip()
        if text.lower().startswith("interface:"):
            parts = text.split()
            in_our_block = len(parts) > 1 and parts[1] == local_ip
            continue
        if not in_our_block:
            continue
        parts = text.split()
        if len(parts) < 2:
            continue
        ip, mac = parts[0], parts[1].lower().replace("-", ":")
        if not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", ip):
            continue
        if not re.fullmatch(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", mac) or mac == "ff:ff:ff:ff:ff:ff":
            continue
        if int(ip.split(".")[0]) >= 224:  # multicast and broadcast entries
            continue
        found[ip] = mac
    return found


def _hostname(ip):
    try:
        name = socket.gethostbyaddr(ip)[0]
    except OSError:
        return None
    if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", name):
        return None
    return name.split(".")[0]


def scan_lan():
    """Lists the devices that answer on this laptop's network. Takes about 10 seconds."""
    me = read_wifi_connection()
    local_ip, gateway = me.get("local_ip"), me.get("router_ip")
    if not local_ip:
        raise RuntimeError("The laptop is not connected to a network")
    row = next((r for r in network_config() if r.get("ipv4") == local_ip), None)
    prefix = int((row or {}).get("prefix") or 24)
    network = ipaddress.ip_network(f"{local_ip}/{prefix}", strict=False)
    if network.num_addresses > 256:  # a very large network: scan the part around this laptop
        network = ipaddress.ip_network(f"{local_ip}/24", strict=False)
    hosts = [str(h) for h in network.hosts() if str(h) != local_ip]

    for _ in range(2):
        _poke_addresses(hosts)
        time.sleep(1.2)
    found = {ip: mac for ip, mac in _read_arp(local_ip).items()
             if ipaddress.ip_address(ip) in network}

    pool = ThreadPoolExecutor(max_workers=16)
    futures = {ip: pool.submit(_hostname, ip) for ip in found}
    wait_for_futures(list(futures.values()), timeout=6)

    def name_of(future):
        try:
            return future.result() if future.done() else None
        except Exception:
            return None

    names = {ip: name_of(f) for ip, f in futures.items()}
    pool.shutdown(wait=False, cancel_futures=True)

    devices = [{
        "ip": ip,
        "mac": mac,
        "name": names.get(ip),
        "role": "router" if ip == gateway else None,
        "private_mac": mac[1] in "26ae",  # a randomised address, as phones use for privacy
    } for ip, mac in found.items()]
    devices.append({"ip": local_ip, "mac": None, "name": platform.node(),
                    "role": "this laptop", "private_mac": False})
    devices.sort(key=lambda d: tuple(int(p) for p in d["ip"].split(".")))
    return {"devices": devices[:120], "total": len(devices), "network": str(network),
            "read_at": time.strftime("%H:%M")}


# --- speed test ---

def speed_latency():
    """How quickly the speed test server answers, over one open connection."""
    times = []
    try:
        conn = http.client.HTTPSConnection(SPEED_HOST, timeout=8)
        try:
            for i in range(7):
                started = time.perf_counter()
                conn.request("GET", "/__down?bytes=0", headers=SPEED_HEADERS)
                resp = conn.getresponse()
                resp.read()
                if resp.status != 200:
                    raise RuntimeError(f"The speed test server answered {resp.status}")
                if i > 0:  # the first request also sets up the connection
                    times.append((time.perf_counter() - started) * 1000)
        finally:
            conn.close()
    except (OSError, http.client.HTTPException) as e:
        raise RuntimeError(f"Could not reach the speed test server ({e})")
    jitter = sum(abs(a - b) for a, b in zip(times, times[1:])) / (len(times) - 1)
    return {"latency_ms": round(sorted(times)[len(times) // 2]), "jitter_ms": round(jitter, 1)}


def speed_download(seconds=8, streams=4, cap_bytes=150_000_000):
    """Downloads test data for a few seconds (stopping early at 150 MB) and reports the speed."""
    started = time.perf_counter()
    deadline = started + seconds
    total, lock, problems = [0], threading.Lock(), []

    def worker():
        try:
            while time.perf_counter() < deadline and total[0] < cap_bytes:
                conn = http.client.HTTPSConnection(SPEED_HOST, timeout=10)
                try:
                    conn.request("GET", "/__down?bytes=25000000", headers=SPEED_HEADERS)
                    resp = conn.getresponse()
                    if resp.status != 200:
                        raise RuntimeError(f"The speed test server answered {resp.status}")
                    while time.perf_counter() < deadline and total[0] < cap_bytes:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        with lock:
                            total[0] += len(chunk)
                finally:
                    conn.close()
        except Exception as e:
            problems.append(e)

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(streams)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=seconds + 15)
    if total[0] == 0:
        detail = str(problems[0]) if problems else "no data arrived"
        raise RuntimeError(f"The speed test could not download anything ({detail})")
    elapsed = max(0.5, time.perf_counter() - started)
    return {"down_mbps": round(total[0] * 8 / 1e6 / elapsed, 1), "down_mb": round(total[0] / 1e6, 1)}


def speed_upload(seconds=6, streams=3, cap_bytes=60_000_000):
    """Uploads random test data for a few seconds (stopping early at 60 MB) and reports the speed."""
    started = time.perf_counter()
    deadline = started + seconds
    payload = os.urandom(2_000_000)  # random data, so compression can't make it look faster
    total, lock, problems = [0], threading.Lock(), []
    headers = {**SPEED_HEADERS, "Content-Type": "application/octet-stream"}

    def worker():
        try:
            while time.perf_counter() < deadline and total[0] < cap_bytes:
                conn = http.client.HTTPSConnection(SPEED_HOST, timeout=20)
                try:
                    conn.request("POST", "/__up", body=payload, headers=headers)
                    resp = conn.getresponse()
                    resp.read()
                    if resp.status != 200:
                        raise RuntimeError(f"The speed test server answered {resp.status}")
                finally:
                    conn.close()
                with lock:
                    total[0] += len(payload)
        except Exception as e:
            problems.append(e)

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(streams)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=seconds + 25)
    if total[0] == 0:
        detail = str(problems[0]) if problems else "nothing was accepted"
        raise RuntimeError(f"The speed test could not upload anything ({detail})")
    elapsed = max(0.5, time.perf_counter() - started)  # uploads finishing after the deadline still count
    return {"up_mbps": round(total[0] * 8 / 1e6 / elapsed, 1), "up_mb": round(total[0] / 1e6, 1)}


# --- outages and data use ---

class NetworkMonitor:
    """Quietly records internet outages and daily data use while the server runs."""

    CHECK_EVERY = 10  # seconds between checks
    SAVE_EVERY = 300  # seconds between saves to disk

    def __init__(self):
        self._thread = None
        self._stop = threading.Event()
        self._data = {"first_seen": None, "saved_at": None, "days": {}, "outages": []}
        self._counters = None
        self._fails = 0
        self._first_fail = None
        self.online = None  # None until the first check
        self.since = None

    def start(self):
        self._stop.clear()
        if self._thread is not None and self._thread.is_alive():
            return
        self._load()
        self._counters, self._fails, self._first_fail = None, 0, None
        self.online, self.since = None, None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._save()

    # -- saved file --

    def _load(self):
        try:
            with open(HISTORY_FILE, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        with history_lock:
            self._data = {
                "first_seen": data.get("first_seen") or time.time(),
                "saved_at": data.get("saved_at"),
                "days": data.get("days") or {},
                "outages": data.get("outages") or [],
            }
            for outage in self._data["outages"]:
                if outage.get("end") is None:  # DeskView was closed during that outage
                    outage["end"] = self._data["saved_at"] or outage["start"]

    def _save(self):
        with history_lock:
            self._data["saved_at"] = time.time()
            cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - 30 * 86400))
            self._data["days"] = {d: v for d, v in self._data["days"].items() if d >= cutoff}
            self._data["outages"] = self._data["outages"][-200:]
            tmp = HISTORY_FILE + ".tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self._data, f)
                os.replace(tmp, HISTORY_FILE)
            except OSError:
                pass

    # -- the checking loop --

    def _run(self):
        last_save = time.time()
        while not self._stop.is_set():
            started = time.time()
            try:
                self._count_data()
                self._check()
            except Exception as e:
                log(f"Network monitor: {e}")
            if time.time() - last_save > self.SAVE_EVERY:
                self._save()
                last_save = time.time()
            self._stop.wait(max(1.0, self.CHECK_EVERY - (time.time() - started)))
        self._save()

    def _count_data(self):
        down = up = 0
        for name, c in psutil.net_io_counters(pernic=True).items():
            lowered = name.lower()
            if "loopback" in lowered or "pseudo" in lowered:
                continue
            down += c.bytes_recv
            up += c.bytes_sent
        last, self._counters = self._counters, (down, up)
        if last is None:
            return
        gained_down = down - last[0] if down >= last[0] else down  # counters restart after a reboot
        gained_up = up - last[1] if up >= last[1] else up
        day = time.strftime("%Y-%m-%d")
        with history_lock:
            entry = self._data["days"].setdefault(day, {"down": 0, "up": 0})
            entry["down"] += gained_down
            entry["up"] += gained_up

    @staticmethod
    def _internet_ok():
        try:
            with socket.create_connection((INTERNET_TEST_IP, 53), timeout=2):
                return True
        except OSError:
            return False

    @staticmethod
    def _cause():
        """The internet, or the Wi-Fi and router? Asks the router once."""
        try:
            info = read_wifi_connection()
            router = info.get("router_ip")
            if router and _ping_stats(router, 2)["received"] > 0:
                return "internet"
            return "wifi"
        except Exception:
            return "unknown"

    def _check(self):
        now = time.time()
        if self._internet_ok():
            self._fails, self._first_fail = 0, None
            with history_lock:
                outages = self._data["outages"]
                was_down = bool(outages) and outages[-1]["end"] is None
                if was_down:
                    outages[-1]["end"] = now
            if was_down or self.online is not True:
                self.online, self.since = True, now
            if was_down:
                self._save()
            return
        if self._fails == 0:
            self._first_fail = now
        self._fails += 1
        if self._fails >= 2 and self.online is not False:  # two misses in a row = an outage
            cause = self._cause()
            with history_lock:
                self._data["outages"].append({"start": self._first_fail, "end": None, "cause": cause})
            self.online, self.since = False, self._first_fail
            self._save()

    # -- what the phone sees --

    def snapshot(self):
        now = time.time()
        with history_lock:
            days = [{"date": d, "down": v.get("down", 0), "up": v.get("up", 0)}
                    for d, v in sorted(self._data["days"].items())][-14:]
            outages = [dict(o) for o in self._data["outages"]]
            first_seen = self._data["first_seen"] or now
        window_start = max(now - 86400, first_seen)
        window = now - window_start
        downtime = 0.0
        for o in outages:
            end = o["end"] if o["end"] is not None else now
            overlap = min(end, now) - max(o["start"], window_start)
            if overlap > 0:
                downtime += overlap
        return {
            "online": self.online,
            "since": self.since,
            "now": now,
            "monitoring_since": first_seen,
            "availability_24h": round(max(0.0, 100 - downtime / window * 100), 2) if window >= 300 else None,
            "days": days,
            "outages": list(reversed(outages[-20:])),
        }


network_monitor = NetworkMonitor()

# ---------- shared folders + file transfer ----------
# The phone can only see the folders listed in shared_folders.json, which you
# manage in the laptop app. Everything else on the PC is out of reach.

SHARED_FOLDERS_FILE = os.path.join(BASE_DIR, "shared_folders.json")
DEFAULT_SHARE = os.path.join(os.path.expanduser("~"), "DeskView Share")
CHUNK_SIZE = 16 * 1024            # a safe message size for a WebRTC data channel
MAX_UPLOAD_BYTES = 2 * 1024**3    # 2 GB per uploaded file


def save_shared_folders(folders):
    with open(SHARED_FOLDERS_FILE, "w", encoding="utf-8") as f:
        json.dump(folders, f, indent=2)


def load_shared_folders():
    try:
        with open(SHARED_FOLDERS_FILE, encoding="utf-8") as f:
            return [p for p in json.load(f) if isinstance(p, str)]
    except (OSError, ValueError):
        # First run: one folder the phone can use right away
        os.makedirs(DEFAULT_SHARE, exist_ok=True)
        folders = [DEFAULT_SHARE]
        save_shared_folders(folders)
        return folders


def split_path(virtual_path):
    return [p for p in str(virtual_path).replace("\\", "/").split("/") if p]


def share_map():
    """Label -> real folder, for every shared folder that exists."""
    mapping = {}
    for path in load_shared_folders():
        real = os.path.realpath(path)
        if not os.path.isdir(real):
            continue
        label = os.path.basename(real.rstrip("\\/")) or "Drive"
        label = "".join(c for c in label if c not in '\\/:*?"<>|') or "Folder"
        base, n = label, 2
        while label in mapping:
            label = f"{base} ({n})"
            n += 1
        mapping[label] = real
    return mapping


def resolve(virtual_path):
    """Maps a phone path such as '/Documents/notes/a.txt' to a real path, but only
    inside a shared folder. Returns None for anything else, '..' tricks included."""
    parts = split_path(virtual_path)
    if not parts:
        return None
    root = share_map().get(parts[0])
    if root is None:
        return None
    try:
        real = os.path.realpath(os.path.join(root, *parts[1:]))
    except (ValueError, OSError):
        return None
    root_n = os.path.normcase(root).rstrip("\\/")
    real_n = os.path.normcase(real).rstrip("\\/")
    if real_n == root_n or real_n.startswith(root_n + os.sep):
        return real
    return None


def list_directory(virtual_path):
    """Returns (entries, truncated) for a folder as the phone sees it."""
    if not split_path(virtual_path):  # the top level lists the shared folders
        return [{"name": label, "dir": True, "size": 0} for label in share_map()], False
    real = resolve(virtual_path)
    if real is None or not os.path.isdir(real):
        raise FileNotFoundError("Folder not found")
    entries = []
    with os.scandir(real) as it:
        for entry in it:
            try:
                is_dir = entry.is_dir()
                size = 0 if is_dir else entry.stat().st_size
                entries.append({"name": entry.name, "dir": is_dir, "size": size})
            except OSError:
                continue
    entries.sort(key=lambda e: (not e["dir"], e["name"].lower()))
    kept, total = [], 0
    for e in entries:  # one reply has to stay under the data channel's message limit
        total += len(json.dumps(e)) + 2
        if total > 50_000:
            break
        kept.append(e)
    return kept, len(kept) < len(entries)


def safe_filename(name):
    name = os.path.basename(str(name).replace("\\", "/"))
    name = "".join(c for c in name if c not in '<>:"/\\|?*' and ord(c) >= 32).strip(" .")
    return name or "upload"


def unique_path(folder, name):
    """Never overwrites: report.pdf becomes report (1).pdf if it already exists."""
    base, ext = os.path.splitext(name)
    candidate, n = os.path.join(folder, name), 1
    while os.path.exists(candidate):
        candidate = os.path.join(folder, f"{base} ({n}){ext}")
        n += 1
    return candidate


def attach_file_channel(channel):
    """Handles one 'files' data channel: list folders, send files, receive uploads."""
    upload = {"id": None, "file": None, "tmp": None, "final": None,
              "size": 0, "received": 0, "chunks": 0}

    def reply(**data):
        try:
            channel.send(json.dumps(data))
        except Exception as e:
            log(f"Could not send a file reply: {e}")

    def abort_upload():
        if upload["file"] is not None:
            try:
                upload["file"].close()
            except Exception:
                pass
        if upload["tmp"] and os.path.exists(upload["tmp"]):
            try:
                os.remove(upload["tmp"])
            except OSError:
                pass
        upload.update(id=None, file=None, tmp=None, final=None,
                      size=0, received=0, chunks=0)

    async def do_list(req, path):
        try:
            entries, truncated = await asyncio.to_thread(list_directory, path)
            reply(op="list", id=req, path=path, entries=entries, truncated=truncated)
        except Exception as e:
            reply(op="error", id=req, message=str(e) or "Could not open that folder")

    async def do_download(req, path):
        real = resolve(path)
        if real is None or not os.path.isfile(real):
            reply(op="error", id=req, message="File not found")
            return
        try:
            size = os.path.getsize(real)
            name = os.path.basename(real)
            log(f"Phone is downloading: {name} ({size // 1024} KB)")
            reply(op="file_start", id=req, name=name, size=size)
            sent = 0
            with open(real, "rb") as f:
                while channel.readyState == "open":
                    block = await asyncio.to_thread(f.read, 256 * 1024)
                    if not block:
                        break
                    for i in range(0, len(block), CHUNK_SIZE):
                        while channel.readyState == "open" and channel.bufferedAmount > 512 * 1024:
                            await asyncio.sleep(0.01)  # wait for the phone to catch up
                        if channel.readyState != "open":
                            return
                        piece = block[i:i + CHUNK_SIZE]
                        channel.send(piece)
                        sent += len(piece)
            reply(op="file_end", id=req, size=sent)
        except Exception as e:
            reply(op="error", id=req, message=f"Download failed: {e}")

    def start_upload(msg):
        abort_upload()
        req = msg.get("id")
        folder = resolve(msg.get("path", ""))
        try:
            size = int(msg.get("size", -1))
        except (TypeError, ValueError):
            size = -1
        if folder is None or not os.path.isdir(folder):
            reply(op="error", id=req, message="Open a shared folder first")
            return
        if size < 0 or size > MAX_UPLOAD_BYTES:
            reply(op="error", id=req, message="That file is too large (limit 2 GB)")
            return
        final = unique_path(folder, safe_filename(msg.get("name", "")))
        tmp = final + ".part"
        try:
            upload.update(id=req, file=open(tmp, "wb"), tmp=tmp, final=final,
                          size=size, received=0, chunks=0)
        except OSError as e:
            reply(op="error", id=req, message=f"Could not create the file: {e}")
            return
        log(f"Phone is uploading: {os.path.basename(final)} ({size // 1024} KB)")

    def on_chunk(data):
        if upload["file"] is None:
            return
        upload["received"] += len(data)
        if upload["received"] > upload["size"]:
            reply(op="error", id=upload["id"], message="More data than announced")
            abort_upload()
            return
        try:
            upload["file"].write(data)
        except OSError as e:
            reply(op="error", id=upload["id"], message=f"Write failed: {e}")
            abort_upload()
            return
        upload["chunks"] += 1
        if upload["chunks"] % 16 == 0:  # tells the phone it may keep sending
            reply(op="ack", id=upload["id"], received=upload["received"])

    def finish_upload(msg):
        if upload["file"] is None or upload["id"] != msg.get("id"):
            return
        req, final, tmp = upload["id"], upload["final"], upload["tmp"]
        complete = upload["received"] == upload["size"]
        upload["file"].close()
        upload["file"] = None
        if not complete:
            reply(op="error", id=req, message="The upload was incomplete")
            abort_upload()
            return
        os.replace(tmp, final)
        upload.update(id=None, tmp=None, final=None, size=0, received=0, chunks=0)
        reply(op="upload_done", id=req, name=os.path.basename(final))
        log(f"Upload finished: {os.path.basename(final)}")

    @channel.on("message")
    def on_message(message):
        if isinstance(message, bytes):
            on_chunk(message)
            return
        try:
            msg = json.loads(message)
        except ValueError:
            return
        op, req = msg.get("op"), msg.get("id")
        if op != "hello":
            log(f"Files request: {op}")
        if op == "hello":
            reply(op="hello")  # lets the phone know the channel is ready
        elif op == "list":
            asyncio.ensure_future(do_list(req, msg.get("path", "/")))
        elif op == "download":
            asyncio.ensure_future(do_download(req, msg.get("path", "")))
        elif op == "upload_start":
            start_upload(msg)
        elif op == "upload_end":
            finish_upload(msg)

    @channel.on("close")
    def on_close():
        abort_upload()  # an unfinished upload leaves nothing behind

# ---------- live Firestore listeners (these replace polling) ----------
# A listener only costs a read when a document actually changes, so an idle
# server costs almost nothing.

class Live:
    def __init__(self):
        self.reset()

    def reset(self):
        self.access_granted = False
        self.owner_uid = None
        self.view_only = False          # the phone may watch but not control
        self.view_only_locked = False
        self.access_ready = threading.Event()
        self.call_data = None
        self.call_changed = None   # asyncio.Event, created in start_listeners
        self.warned = False
        self.watches = []          # keep references so the listeners stay alive


live = Live()


def start_listeners(loop):
    live.call_changed = asyncio.Event()
    call_ref = db.collection("calls").document(DEVICE_ID)

    def on_device(snapshots, changes, read_time):
        if not snapshots:
            live.access_granted = False
            live.owner_uid = None
            live.view_only = False
            live.view_only_locked = False
        for snap in snapshots:
            data = snap.to_dict() or {}
            live.access_granted = bool(data.get("access_granted", False))
            live.owner_uid = data.get("owner_uid")
            view_only = bool(data.get("view_only", False))
            if view_only != live.view_only:
                log("View only is ON: the phone can watch but not control" if view_only
                    else "View only is OFF: the phone can control this laptop")
            live.view_only = view_only
            live.view_only_locked = bool(data.get("view_only_locked", False))
        live.access_ready.set()

    def on_call(snapshots, changes, read_time):
        if not snapshots:
            live.call_data = None
        for snap in snapshots:
            live.call_data = snap.to_dict() if snap.exists else None
        try:
            loop.call_soon_threadsafe(live.call_changed.set)
        except RuntimeError:
            pass  # the loop is already closed (server stopped)

    live.watches.append(db.collection("devices").document(DEVICE_ID).on_snapshot(on_device))
    live.watches.append(call_ref.on_snapshot(on_call))


def stop_listeners():
    for watch in live.watches:
        try:
            watch.unsubscribe()
        except Exception:
            pass
    live.watches.clear()


async def access_watchdog(pc, session_over):
    """Turning access off in Firestore ends a live connection within ~1 second.
    This only reads memory - the listener keeps the value fresh."""
    while not session_over.is_set():
        await asyncio.sleep(1)
        if not live.access_granted:
            log("Access revoked - closing connection")
            session_over.set()
            await pc.close()


# ---------- one connection lifecycle ----------
# The phone tags every offer with a sessionId and puts all its network
# addresses inside the offer. The newest offer always wins, so pressing
# Reconnect on the phone switches over right away.

async def offer_is_from_owner(data):
    """True when the offer carries a valid login token from this laptop's owner account."""
    try:
        # clock_skew_seconds tolerates a phone clock that is a few seconds off
        decoded = await asyncio.to_thread(
            lambda: auth.verify_id_token(data.get("idToken", ""), clock_skew_seconds=30)
        )
    except Exception as e:
        log(f"Rejected an offer with an invalid login token: {e}")
        return False
    if not live.owner_uid or decoded.get("uid") != live.owner_uid:
        log("Rejected an offer from an account that does not own this laptop")
        return False
    return True


async def wait_for_offer(handled_ids):
    """Sleeps until a new offer from the owner shows up."""
    while True:
        live.call_changed.clear()
        data = live.call_data
        session_id = data.get("sessionId") if data else None
        if data and data.get("offer") and session_id and session_id not in handled_ids:
            if await offer_is_from_owner(data):
                return data
            handled_ids.add(session_id)  # don't check the same bad offer again
        await live.call_changed.wait()


async def new_offer_watcher(current_id, handled_ids, session_over):
    """If a newer offer from the owner appears, end the current session so the new one starts at once."""
    while not session_over.is_set():
        live.call_changed.clear()
        data = live.call_data
        session_id = data.get("sessionId") if data else None
        if (data and data.get("offer") and session_id
                and session_id != current_id and session_id not in handled_ids):
            if await offer_is_from_owner(data):
                log("A newer connection request arrived - switching to it")
                session_over.set()
                return
            handled_ids.add(session_id)  # an invalid offer must never kick a live session
        try:
            await asyncio.wait_for(live.call_changed.wait(), timeout=5)
        except asyncio.TimeoutError:
            pass


async def serve_one_session(handled_ids):
    call_ref = db.collection("calls").document(DEVICE_ID)

    if not live.access_granted:
        set_status("Access is off")
        if not live.warned:
            log("Access is off for this device. Waiting for it to be granted...")
            live.warned = True
        await asyncio.sleep(2)
        return
    live.warned = False

    set_status("Waiting for the phone")
    pc = RTCPeerConnection()
    session_over = asyncio.Event()
    state = {"ever_connected": False, "phone": "Phone"}
    watchdog = None
    watcher = None

    try:
        @pc.on("connectionstatechange")
        async def on_state():
            log(f"Connection state: {pc.connectionState}")
            if pc.connectionState == "connected":
                state["ever_connected"] = True
                set_status(f"Phone connected: {state['phone']}")
                log(f"Phone connected: {state['phone']}")
            if pc.connectionState in ("failed", "closed"):
                session_over.set()

        @pc.on("datachannel")
        def on_datachannel(channel):
            log(f"Data channel opened: {channel.label}")
            if channel.label == "stats":
                asyncio.ensure_future(send_stats(channel))
            elif channel.label == "screen":
                asyncio.ensure_future(stream_screen(channel))
            elif channel.label == "control":
                @channel.on("message")
                def on_control_message(message):
                    handle_control(message)

                @channel.on("close")
                def on_control_close():
                    release_all_inputs()
            elif channel.label == "files":
                attach_file_channel(channel)
            elif channel.label == "info":
                attach_info_channel(channel)

        log("Waiting for an offer from the phone...")
        offer_data = await wait_for_offer(handled_ids)
        session_id = offer_data["sessionId"]
        handled_ids.add(session_id)
        offer = offer_data["offer"]
        state["phone"] = clean_name(offer_data.get("clientName")) or "Phone"
        log(f"Connection request from: {state['phone']}")

        await pc.setRemoteDescription(
            RTCSessionDescription(sdp=offer["sdp"], type=offer["type"])
        )
        answer = await pc.createAnswer()
        await pc.setLocalDescription(answer)
        await asyncio.to_thread(
            call_ref.update,
            {
                "answer": {"sdp": pc.localDescription.sdp, "type": pc.localDescription.type},
                "answerFor": session_id,  # lets the phone ignore answers meant for older attempts
            },
        )
        log("Answer sent. Waiting for the connection...")

        watchdog = asyncio.ensure_future(access_watchdog(pc, session_over))
        watcher = asyncio.ensure_future(new_offer_watcher(session_id, handled_ids, session_over))
        answered_at = time.time()

        while not session_over.is_set():
            if not state["ever_connected"] and time.time() - answered_at > 40:
                log("Phone never connected - resetting")
                break
            await asyncio.sleep(0.5)
    finally:
        for task in (watchdog, watcher):
            if task is not None:
                task.cancel()
        await pc.close()
        release_all_inputs()  # never leave a mouse button stuck down
        log("Session ended")


async def main():
    loop = asyncio.get_running_loop()
    live.reset()
    set_status("Starting...")
    call_ref = db.collection("calls").document(DEVICE_ID)
    handled_ids = set()
    try:
        await asyncio.to_thread(clear_old_session, call_ref)
        start_listeners(loop)
        await asyncio.to_thread(live.access_ready.wait, 15)
        await asyncio.to_thread(set_online, True)
        network_monitor.start()  # records outages and data use while the server runs
        log("Server started")
        while True:
            try:
                await serve_one_session(handled_ids)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log(f"Session error: {e}")
                await asyncio.sleep(3)
    finally:
        network_monitor.stop()
        stop_listeners()
        try:
            await asyncio.to_thread(set_online, False)
        except Exception:
            pass


class ServerRunner:
    """Runs the server on a background thread so a window can start and stop it."""

    def __init__(self):
        self._thread = None
        self._loop = None
        self._task = None
        self._stop_requested = False

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        if self.running:
            return
        self._stop_requested = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        if not self.running:
            return
        set_status("Stopping...")
        self._stop_requested = True
        loop, task = self._loop, self._task
        if loop is not None and task is not None:
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                pass  # the loop already closed

    def _run(self):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._task = loop.create_task(main())
        if self._stop_requested:
            self._task.cancel()
        try:
            loop.run_until_complete(self._task)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            log(f"Server crashed: {e}")
        finally:
            try:
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass
            loop.close()
            self._loop = None
            self._task = None
            set_status("Stopped")
            log("Server stopped")


if __name__ == "__main__":
    print("Run app.py instead - it starts and stops this server from a window.")