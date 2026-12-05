import configparser
import ctypes
import datetime
import json
import os
import re
import platform
import queue
import sys
import threading
import time
import tkinter as tk
import traceback
import urllib.error
import urllib.parse
import urllib.request
import winreg
from tkinter import filedialog, messagebox, ttk

import pystray
from PIL import Image, ImageDraw

import ui_kit
from ui_kit import (Avatar, Chip, DeviceList, Panel, Pulse, Ring, RoundButton, RoundEntry,
                    Spark, TabView, Toaster, resource_path)

from settings_ui import SettingsFrame
from signup_ui import SignUpForm, firebase_send_password_reset, firebase_sign_up

try:
    import keyring  # saves the login in Windows Credential Manager
except ImportError:
    keyring = None

try:
    import psutil  # live numbers for the System tab (webrtc_server needs it too)
except ImportError:
    psutil = None

FROZEN = getattr(sys, "frozen", False)      # True when running as DeskView.exe
START_HIDDEN = "--hidden" in sys.argv       # set by the "start with Windows" entry

# The folder that holds DeskView.exe (or app.py when running from source)
APP_DIR = (os.path.dirname(sys.executable) if FROZEN
           else os.path.dirname(os.path.abspath(__file__)))

# config.ini is packed INSIDE DeskView.exe when it is built (see build.bat), so the
# .exe needs no extra file. A config.ini placed next to the .exe (or app.py) is read
# first, so the key can be changed without rebuilding.
CONFIG_NAME = "config.ini"
CONFIG_FILE = os.path.join(APP_DIR, CONFIG_NAME)            # optional override
BUNDLED_CONFIG_FILE = resource_path(CONFIG_NAME)            # inside the .exe
if FROZEN:
    CONFIG_HELP = ("This build of DeskView has no web_api_key in its config.ini.\n"
                   "Add the key to config.ini and rebuild with build.bat.")
else:
    CONFIG_HELP = ("config.ini was not found or has no web_api_key.\n"
                   f"Create it in {APP_DIR} (copy config.ini.example) and restart DeskView.")


def load_web_api_key():
    """Reads the Firebase Web API key from config.ini, so it isn't in the code.
    (Firebase console -> Project settings -> General -> "Web API Key")
    Looks next to the program first, then at the copy packed inside the .exe."""
    for path in (CONFIG_FILE, BUNDLED_CONFIG_FILE):
        parser = configparser.ConfigParser()
        try:
            if not parser.read(path, encoding="utf-8"):
                continue
            key = parser.get("firebase", "web_api_key", fallback="").strip().strip('"')
        except configparser.Error:
            continue
        if key:
            return key
    return ""


FIREBASE_WEB_API_KEY = load_web_api_key()


# ---------- only one copy at a time ----------

_instance_mutex = None


def another_copy_is_running():
    global _instance_mutex
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _instance_mutex = kernel32.CreateMutexW(None, False, "DeskViewSingleInstance")
    return ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS


if another_copy_is_running():
    ctypes.windll.user32.MessageBoxW(
        0,
        "DeskView is already running.\n\n"
        "Look for its icon in the system tray (it may be under the ^ arrow).",
        "DeskView", 0x40)
    raise SystemExit(0)

try:
    import webrtc_server as server
except Exception as e:  # missing key file, Firebase error, GPU driver problem, ...
    ctypes.windll.user32.MessageBoxW(
        0, f"Could not load the server module:\n\n{e}", "DeskView", 0x10)
    raise SystemExit(1)

from firebase_admin import auth as fb_auth  # already set up by webrtc_server


# ---------- look and feel ----------

def system_theme():
    """'dark' or 'light', following the Windows app-mode setting."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            return "light" if winreg.QueryValueEx(key, "AppsUseLightTheme")[0] else "dark"
    except OSError:
        return "dark"


def set_title_bar(window, dark):
    """Makes the Windows title bar (minimize / maximize / close) match the theme."""
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        value = ctypes.c_int(1 if dark else 0)
        for attribute in (20, 19):  # 20 on current Windows 10/11, 19 on older builds
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                break
        # Windows 11: paint the title bar in the window's own colours
        def colorref(hex_color):
            r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
            return ctypes.c_int(r | (g << 8) | (b << 16))
        for attribute, hex_color in ((35, PAL["background"]), (36, PAL["text"]),
                                     (34, PAL["background"])):  # caption, text, border
            value = colorref(hex_color)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value))
        # make Windows repaint the title bar right away
        ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0027)
    except Exception:
        pass  # an unsupported Windows version keeps the normal title bar


GREEN = (46, 160, 67, 255)
GREY = (128, 128, 128, 255)

# ---------- preferences: colour theme and reduced motion ----------
# Saved next to the program in prefs.json (each laptop picks its own).

PREFS_FILE = os.path.join(APP_DIR, "prefs.json")


def load_prefs():
    prefs = {"theme": "auto", "reduce_motion": False}
    try:
        with open(PREFS_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        if saved.get("theme") in ui_kit.THEMES:
            prefs["theme"] = saved["theme"]
        prefs["reduce_motion"] = bool(saved.get("reduce_motion", False))
    except Exception:
        pass  # no file yet, or it is damaged: use the defaults
    return prefs


def save_prefs(prefs):
    try:
        with open(PREFS_FILE, "w", encoding="utf-8") as f:
            json.dump(prefs, f)
    except OSError:
        pass


def resolve_theme(choice):
    """'auto' follows Windows (dark -> Midnight, light -> Light); the rest are by name."""
    if choice == "auto":
        return "midnight" if system_theme() == "dark" else "light"
    return choice


def format_speed(bytes_per_second):
    if bytes_per_second < 1024:
        return f"{bytes_per_second:.0f} B/s"
    kb = bytes_per_second / 1024
    return f"{kb:.0f} KB/s" if kb < 1024 else f"{kb / 1024:.1f} MB/s"


SYSTEM_DRIVE = os.environ.get("SystemDrive", "C:") + "\\"
PREFS = load_prefs()
ui_kit.set_motion(not PREFS["reduce_motion"])
PAL = ui_kit.palette(resolve_theme(PREFS["theme"]))  # the phone app's colours
COLORS = PAL   # the forms and older code read the same dictionary; theme changes update it in place

SIGN_IN_ERRORS = {
    "INVALID_LOGIN_CREDENTIALS": "Wrong email or password.",
    "INVALID_PASSWORD": "Wrong email or password.",
    "EMAIL_NOT_FOUND": "Wrong email or password.",
    "USER_DISABLED": "This account is disabled.",
    "INVALID_EMAIL": "That email address isn't valid.",
    "TOO_MANY_ATTEMPTS_TRY_LATER": "Too many attempts. Try again later.",
}


# ---------- start with Windows (packaged app only) ----------

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "DeskView"


def autostart_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, RUN_NAME)
            return True
    except OSError:
        return False


def set_autostart(enabled):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                        winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ,
                              f'"{sys.executable}" --hidden')
        else:
            try:
                winreg.DeleteValue(key, RUN_NAME)
            except FileNotFoundError:
                pass


# ---------- Firebase sign-in (the Admin SDK can't sign users in) ----------

def firebase_sign_in(email, password):
    url = ("https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key="
           + FIREBASE_WEB_API_KEY)
    body = json.dumps({"email": email, "password": password,
                       "returnSecureToken": True}).encode()
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        try:
            code = json.load(e)["error"]["message"].split(" ")[0]
        except Exception:
            code = "UNKNOWN"
        raise RuntimeError(SIGN_IN_ERRORS.get(code, f"Sign-in failed ({code})."))
    except urllib.error.URLError:
        raise RuntimeError("No internet connection.")


def create_account(profile):
    """Creates the account, then saves the extra details (name, date of birth) in
    Firestore under users/<uid>, the same record the phone app writes.
    Runs on a background thread."""
    result = firebase_sign_up(FIREBASE_WEB_API_KEY, profile["name"],
                              profile["email"], profile["password"])
    try:
        server.db.collection("users").document(result["localId"]).set({
            "name": profile["name"],
            "email": result.get("email", profile["email"]),
            "dob": profile["dob"].isoformat(),       # e.g. 2001-03-12
            "created_at": server.firestore.SERVER_TIMESTAMP,
        }, merge=True)
    except Exception as e:  # the account exists either way, so don't fail the sign-up
        server.log(f"The account was created, but its profile could not be saved: {e}")
    return result


def load_profile(uid):
    """The saved name and date of birth (a date, or None) from users/<uid>."""
    data = server.db.collection("users").document(uid).get().to_dict() or {}
    try:
        dob = datetime.date.fromisoformat(str(data.get("dob", "")))
    except ValueError:
        dob = None
    return {"name": data.get("name", ""), "dob": dob}


def save_profile(uid, email, name, dob):
    """Saves the name and date of birth, and updates the name on the account itself.
    Runs on a background thread."""
    server.db.collection("users").document(uid).set({
        "name": name,
        "email": email,
        "dob": dob.isoformat(),
        "updated_at": server.firestore.SERVER_TIMESTAMP,
    }, merge=True)
    try:
        fb_auth.update_user(uid, display_name=name)
    except Exception as e:  # the Firestore record is the one the apps read
        server.log(f"Could not update the account's display name: {e}")


# ---------- saved login (a refresh token, never the password) ----------

KEYRING_SERVICE = "DeskView"
KEYRING_ENTRY = "saved-login"


def save_login(email, refresh_token):
    if keyring is None:
        server.log("'keyring' is not installed, so you'll have to sign in each time.")
        return
    try:
        keyring.set_password(KEYRING_SERVICE, KEYRING_ENTRY,
                             json.dumps({"email": email, "refresh_token": refresh_token}))
    except Exception as e:
        server.log(f"Could not save the login on this PC: {e}")


def load_login():
    if keyring is None:
        return None
    try:
        raw = keyring.get_password(KEYRING_SERVICE, KEYRING_ENTRY)
        return json.loads(raw) if raw else None
    except Exception:
        return None


def clear_login():
    if keyring is None:
        return
    try:
        keyring.delete_password(KEYRING_SERVICE, KEYRING_ENTRY)
    except Exception:
        pass


def restore_login():
    """Signs in again from the saved login. Returns the user, or None if there is
    no saved login or it no longer works."""
    saved = load_login()
    if not saved:
        return None
    body = urllib.parse.urlencode({
        "grant_type": "refresh_token",
        "refresh_token": saved["refresh_token"],
    }).encode()
    url = "https://securetoken.googleapis.com/v1/token?key=" + FIREBASE_WEB_API_KEY
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"}
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            data = json.load(response)
    except urllib.error.HTTPError:
        clear_login()  # rejected: password changed, account removed, ...
        return None
    except urllib.error.URLError:
        raise RuntimeError("No internet connection.")
    save_login(saved["email"], data.get("refresh_token", saved["refresh_token"]))
    return {"email": saved["email"], "uid": data["user_id"]}


ICON_NAME = "deskview.ico"


ICON_PATH = resource_path(ICON_NAME)


def make_fallback_icon(color):
    """The old drawn circle-and-monitor icon, used only if deskview.ico is missing."""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((4, 4, 60, 60), fill=color)
    d.rectangle((18, 20, 46, 40), outline="white", width=3)  # a tiny monitor
    d.line((32, 40, 32, 48), fill="white", width=3)
    d.line((24, 48, 40, 48), fill="white", width=3)
    return img


_icon_cache = {}


def make_icon(active):
    """The tray icon: the DeskView logo in colour while the server runs, and a dimmed
    grey version while it is stopped."""
    if active in _icon_cache:
        return _icon_cache[active]
    try:
        ico = Image.open(ICON_PATH)
        biggest = max(ico.ico.sizes())
        base = ico.ico.getimage(biggest).convert("RGBA").resize((64, 64), Image.LANCZOS)
        if not active:
            alpha = base.getchannel("A")
            grey = base.convert("L").convert("RGBA")
            grey.putalpha(alpha.point(lambda a: int(a * 0.55)))
            base = grey
        img = base
    except Exception:
        img = make_fallback_icon(GREEN if active else GREY)
    _icon_cache[active] = img
    return img


class DeskViewApp:
    def __init__(self):
        # own taskbar identity, so Windows shows the DeskView icon (not Python's) when run from source
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DeskView.App")
        except Exception:
            pass
        self.root = tk.Tk()
        self.root.title("DeskView")
        try:  # title bar, taskbar and every dialog window
            self.root.iconbitmap(default=ICON_PATH)
        except Exception:
            pass  # missing icon file: keep the default feather icon
        ui_kit.init_fonts(self.root)        # Bebas Neue, the phone app's font
        ui_kit.apply_theme(self.root, PAL)  # colours for the table, scrollbars, drop-downs
        set_title_bar(self.root, PAL["dark"])  # the title bar follows too
        height = min(780, self.root.winfo_screenheight() - 90)
        self.root.geometry(f"660x{height}")
        self.root.minsize(620, 620)
        self.root.protocol("WM_DELETE_WINDOW", self.hide_window)

        self.runner = server.ServerRunner()
        self.ui_queue = queue.Queue()   # jobs for the main (window) thread
        self.user = None                # {"email": ..., "uid": ...} while signed in
        self.devices = []               # the account's devices, from the last refresh
        self.last_rows = None
        self.access_cache = False
        self.busy = False
        self.register_failures = 0
        self.tray = None
        self.last_tray_state = None
        self.hint_shown = False
        self.name_loaded = False
        self.devices_loaded = False     # until the first list arrives, show placeholders
        self.access_colour = None
        self.chip_key = None
        self.log_lines = []
        self.last_sample = 0.0
        self.net_prev = None
        self.chips_key = None
        if psutil:
            psutil.cpu_percent(None)    # the first reading is always 0, so take it now

        self.build_login_frame()
        self.build_signup_frame()
        self.build_main_frame()
        self.build_settings_frame()
        self.toaster = Toaster(self.root, PAL)
        self.show_login("Checking the saved login...")
        if START_HIDDEN:
            self.root.withdraw()  # started with Windows: live in the tray
        else:
            self.fade_in()
        self.start_tray()
        self.root.after(300, self.tick)
        self.try_restore()

    # ---------- layout ----------

    def build_login_frame(self):
        pal = PAL
        panel = pal["panel"]
        f = self.login_frame = tk.Frame(self.root, bg=pal["background"])

        card = Panel(f, pal, pad=30, width=400)
        card.place(relx=0.5, rely=0.46, anchor="center")
        b = card.body

        self.logo_large = ui_kit.load_logo(88)
        tk.Label(b, image=self.logo_large, bg=panel).pack()
        tk.Label(b, text="DeskView", font=ui_kit.display(42), fg=pal["text"],
                 bg=panel).pack(pady=(8, 0))
        ui_kit.label(b, "Sign in to add this laptop to your account", 10,
                     fg=pal["muted"]).pack()

        self.email_var = tk.StringVar()
        self.password_var = tk.StringVar()
        ui_kit.label(b, "Email", 9, fg=pal["muted"]).pack(anchor="w", pady=(20, 4))
        self.email_entry = RoundEntry(b, pal, self.email_var)
        self.email_entry.pack(fill="x")
        ui_kit.label(b, "Password", 9, fg=pal["muted"]).pack(anchor="w", pady=(14, 4))
        self.password_entry = RoundEntry(b, pal, self.password_var, reveal=True)
        self.password_entry.pack(fill="x")
        self.email_entry.entry.bind("<Return>", lambda e: self.password_entry.focus_set())
        self.password_entry.entry.bind("<Return>", lambda e: self.do_sign_in())

        self.login_btn = RoundButton(b, pal, "Sign in", self.do_sign_in, kind="primary",
                                     height=44)
        self.login_btn.pack(fill="x", pady=(22, 0))
        self.login_msg = tk.StringVar()
        self.login_msg_label = ui_kit.label(b, "", 9, fg=pal["muted"],
                                            textvariable=self.login_msg, wraplength=340,
                                            justify="center")
        self.login_msg_label.pack(pady=(10, 0))

        # a way to the sign-up screen for people who don't have an account yet
        new_here = tk.Frame(b, bg=panel)
        new_here.pack(pady=(4, 0))
        ui_kit.label(new_here, "New to DeskView?", 9, fg=pal["muted"]).pack(side="left")
        self.signup_link = RoundButton(new_here, pal, "Create an account", self.show_signup,
                                       kind="link", height=28, padx=8, size=9)
        self.signup_link.pack(side="left")

    def build_signup_frame(self):
        self.signup_form = SignUpForm(
            self.root, PAL, on_submit=self.do_sign_up, on_back=self.back_to_login)

    def build_main_frame(self):
        pal = PAL
        bg, panel = pal["background"], pal["panel"]
        f = self.main_frame = tk.Frame(self.root, bg=bg)

        # ----- header: logo and name on the left, you on the right -----
        top = tk.Frame(f, bg=bg)
        top.pack(fill="x", padx=20, pady=(16, 0))
        self.logo_small = ui_kit.load_logo(34)
        tk.Label(top, image=self.logo_small, bg=bg).pack(side="left")
        tk.Label(top, text="DeskView", font=ui_kit.display(28), fg=pal["text"],
                 bg=bg).pack(side="left", padx=(10, 0))
        RoundButton(top, pal, "Settings", self.show_settings, kind="ghost", surface=bg,
                    height=34, padx=12).pack(side="right")
        me = tk.Frame(top, bg=bg, cursor="hand2")
        me.pack(side="right", padx=(0, 10))
        self.avatar = Avatar(me, pal, "", 38, surface=bg)
        self.avatar.pack(side="left")
        words = tk.Frame(me, bg=bg)
        words.pack(side="left", padx=(10, 0))
        self.greeting_var = tk.StringVar()
        self.user_name_var = tk.StringVar()
        ui_kit.label(words, "", 8, fg=pal["muted"], textvariable=self.greeting_var,
                     anchor="w").pack(anchor="w")
        ui_kit.label(words, "", 11, "bold", fg=pal["text"], textvariable=self.user_name_var,
                     anchor="w").pack(anchor="w")
        for widget in (me, self.avatar, *words.winfo_children()):
            widget.bind("<Button-1>", lambda e: self.show_settings())

        # the bottom row is packed first so it always keeps its space
        bottom = tk.Frame(f, bg=bg)
        bottom.pack(side="bottom", fill="x", padx=20, pady=(8, 14))
        ui_kit.label(bottom, "Closing this window keeps DeskView running in the tray.", 9,
                     fg=pal["muted"]).pack(side="left")
        RoundButton(bottom, pal, "Quit", self.quit_app, kind="ghost", surface=bg,
                    height=30, padx=12, size=9).pack(side="right")

        # ----- this laptop: the status that matters most -----
        hero = Panel(f, pal, pad=18)
        hero.pack(fill="x", padx=20, pady=(14, 0))
        h = hero.body
        h.columnconfigure(0, weight=1)
        ui_kit.label(h, "Remote access", 10, fg=pal["muted"]).grid(row=0, column=0, sticky="w")
        self.access_var = tk.StringVar(value="...")
        self.access_label = tk.Label(h, textvariable=self.access_var, font=ui_kit.display(52),
                                     fg=pal["muted"], bg=panel)
        self.access_label.grid(row=1, column=0, sticky="w")
        server_row = tk.Frame(h, bg=panel)
        server_row.grid(row=2, column=0, sticky="w")
        ui_kit.label(server_row, "Server", 10, fg=pal["muted"]).pack(side="left")
        self.server_var = tk.StringVar(value="Stopped")
        ui_kit.label(server_row, "", 10, fg=pal["text"], textvariable=self.server_var
                     ).pack(side="left", padx=(8, 0))
        self.pulse = Pulse(h, pal, width=200, height=72)
        self.pulse.grid(row=0, column=1, rowspan=3, sticky="e")

        btns = tk.Frame(h, bg=panel)
        btns.grid(row=3, column=0, columnspan=2, sticky="w", pady=(14, 0))
        self.grant_btn = RoundButton(btns, pal, "Grant access", self.do_grant, kind="primary")
        self.revoke_btn = RoundButton(btns, pal, "Revoke access", self.do_revoke, kind="danger")
        self.server_btn = RoundButton(btns, pal, "Start server", self.toggle_server)
        for button in (self.grant_btn, self.revoke_btn, self.server_btn):
            button.pack(side="left", padx=(0, 8))

        # ----- tabs -----
        tabs = self.tabs = TabView(f, pal, ["Devices", "Folders", "System", "Activity"],
                                   on_change=self.tab_changed)
        tabs.pack(fill="both", expand=True, padx=20, pady=(14, 0))

        # Devices
        devices_tab = tabs.pages[0]
        row = tk.Frame(devices_tab, bg=bg)
        row.pack(side="bottom", fill="x", pady=(10, 0))
        RoundButton(row, pal, "Refresh", self.refresh_devices, surface=bg, height=34
                    ).pack(side="left")
        RoundButton(row, pal, "Remove selected", self.remove_selected, surface=bg, height=34
                    ).pack(side="left", padx=8)
        card = Panel(devices_tab, pal, pad=6, expand=True)
        card.pack(fill="both", expand=True)
        self.device_list = DeviceList(card.body, pal)
        self.device_list.pack(fill="both", expand=True)
        if not self.devices_loaded:
            self.device_list.show_loading()

        # Folders
        folders_tab = tabs.pages[1]
        folder_buttons = tk.Frame(folders_tab, bg=bg)
        folder_buttons.pack(side="bottom", fill="x", pady=(10, 0))
        RoundButton(folder_buttons, pal, "Add folder...", self.add_shared_folder,
                    kind="primary", surface=bg, height=34).pack(side="left")
        RoundButton(folder_buttons, pal, "Remove selected", self.remove_shared_folder,
                    surface=bg, height=34).pack(side="left", padx=8)
        ui_kit.label(folder_buttons, "Double-click a folder to open it", 9, fg=pal["muted"],
                     bg=bg).pack(side="right")
        card = Panel(folders_tab, pal, pad=14, expand=True)
        card.pack(fill="both", expand=True)
        self.folder_list = tk.Listbox(
            card.body, activestyle="none", height=3, bg=panel, fg=pal["text"],
            selectbackground=pal["selected"], selectforeground=pal["text"],
            relief="flat", highlightthickness=0, borderwidth=0, font=ui_kit.body(10))
        self.folder_list.pack(fill="both", expand=True)
        self.folder_list.bind("<Double-Button-1>", self.open_shared_folder)
        self.folder_hint = ui_kit.label(
            card.body, "No folders shared yet.\nAdd one and your phone can open its files.",
            10, fg=pal["muted"], justify="center")
        self.refresh_folder_list()

        # System: live numbers for this laptop
        self.build_system_tab(tabs.pages[2])

        # Activity
        log_tab = tabs.pages[3]
        log_buttons = tk.Frame(log_tab, bg=bg)
        log_buttons.pack(side="bottom", fill="x", pady=(10, 0))
        RoundButton(log_buttons, pal, "Copy", self.copy_log, surface=bg, height=34
                    ).pack(side="left")
        RoundButton(log_buttons, pal, "Clear", self.clear_log, surface=bg, height=34
                    ).pack(side="left", padx=8)
        card = Panel(log_tab, pal, pad=12, expand=True)
        card.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(card.body, style="Slim.Vertical.TScrollbar")
        scroll.pack(side="right", fill="y")
        self.log_text = tk.Text(card.body, state="disabled", wrap="word", height=3,
                                font=(ui_kit.MONO, 9), bg=panel, fg=pal["text"],
                                relief="flat", borderwidth=0, highlightthickness=0,
                                padx=2, pady=2, yscrollcommand=scroll.set,
                                selectbackground=pal["selected"])
        self.log_text.tag_configure("time", foreground=pal["muted"])
        self.log_text.tag_configure("bad", foreground=pal["bad"])
        scroll.configure(command=self.log_text.yview)
        self.log_text.pack(side="left", fill="both", expand=True)

    def build_system_tab(self, page):
        pal = PAL
        bg = pal["background"]
        if psutil is None:
            ui_kit.label(page, "Live system numbers need the psutil package.", 10,
                         fg=pal["muted"], bg=bg).pack(pady=40)
            self.rings, self.net_spark = {}, None
            return
        row = tk.Frame(page, bg=bg)
        row.pack(fill="x")
        self.rings, self.ring_notes = {}, {}
        for i, (key, title) in enumerate((("cpu", "Processor"), ("mem", "Memory"),
                                          ("disk", "Storage"))):
            row.columnconfigure(i, weight=1, uniform="rings")
            card = Panel(row, pal, pad=12)
            card.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 8, 0))
            b = card.body
            ring = Ring(b, pal, size=82)
            ring.pack()
            ui_kit.label(b, title, 10, "bold", fg=pal["text"]).pack(pady=(8, 0))
            note = tk.StringVar(value=" ")
            ui_kit.label(b, "", 9, fg=pal["muted"], textvariable=note).pack()
            self.rings[key], self.ring_notes[key] = ring, note

        net = Panel(page, pal, pad=14)
        net.pack(fill="x", pady=(8, 0))
        head = tk.Frame(net.body, bg=pal["panel"])
        head.pack(fill="x")
        ui_kit.label(head, "Network", 10, "bold", fg=pal["text"]).pack(side="left")
        self.net_var = tk.StringVar(value="")
        ui_kit.label(head, "", 9, fg=pal["muted"], textvariable=self.net_var).pack(side="right")
        self.net_spark = Spark(net.body, pal, ["series2", "series1"], height=56)
        self.net_spark.pack(fill="x", pady=(8, 0))

        self.sys_chips = tk.Frame(page, bg=bg)
        self.sys_chips.pack(fill="x", pady=(8, 0))

    def set_login_msg(self, text, error=False):
        self.login_msg.set(text)
        self.login_msg_label.configure(foreground=COLORS["bad"] if error else COLORS["muted"])

    def show_login(self, message="", error=False):
        self.main_frame.pack_forget()
        self.signup_form.pack_forget()
        self.settings.pack_forget()
        self.login_frame.pack(fill="both", expand=True)
        self.set_login_msg(message, error)
        self.email_entry.focus_set()

    def show_signup(self):
        self.main_frame.pack_forget()
        self.login_frame.pack_forget()
        self.settings.pack_forget()
        self.signup_form.set_message("")
        self.signup_form.pack(fill="both", expand=True)
        self.signup_form.name_entry.focus_set()

    def back_to_login(self):
        self.show_login()

    def show_main(self):
        self.login_frame.pack_forget()
        self.signup_form.pack_forget()
        self.settings.pack_forget()
        self.main_frame.pack(fill="both", expand=True)

    # ---------- settings ----------

    def build_settings_frame(self):
        self.settings = SettingsFrame(
            self.root, COLORS, can_autostart=FROZEN,
            on_back=self.show_main,
            on_save_profile=self.do_save_profile,
            on_send_reset=self.do_send_reset,
            on_view_options=self.do_save_view_options,
            on_autostart=self.toggle_autostart,
            on_save_name=self.do_save_name,
            on_sign_out=self.confirm_sign_out,
            on_theme=self.change_theme,
            theme_choice=PREFS["theme"],
            on_motion=self.toggle_motion,
            reduce_motion=PREFS["reduce_motion"],
        )
        # the variables the rest of the app already reads and writes
        self.view_only_var = self.settings.view_only_var
        self.view_lock_var = self.settings.view_lock_var
        self.autostart_var = self.settings.autostart_var
        self.name_var = self.settings.name_var
        self.view_pause_until = 0.0  # while a change is being saved, don't read the old value back
        self.autostart_var.set(autostart_enabled())

    def show_settings(self):
        if not self.user:
            return
        self.main_frame.pack_forget()
        self.settings.set_profile(self.user["email"], self.user.get("name", ""), None)
        self.settings.set_profile_message("")
        self.settings.set_password_message("")
        self.settings.pack(fill="both", expand=True)
        uid = self.user["uid"]
        self.run_bg(lambda: load_profile(uid), self.after_profile_loaded)

    def after_profile_loaded(self, profile, error):
        if not self.user:
            return
        if error:
            self.settings.set_profile_message(f"Could not load your details: {error}", True)
            return
        self.settings.set_profile(self.user["email"], profile["name"], profile["dob"])

    def do_save_profile(self, name, dob):
        user = self.user
        if not user:
            return
        self.settings.set_busy(True)
        self.settings.set_profile_message("Saving...")
        self.run_bg(lambda: save_profile(user["uid"], user["email"], name, dob),
                    self.after_save_profile)

    def after_save_profile(self, _result, error):
        self.settings.set_busy(False)
        if error:
            self.settings.set_profile_message(f"Could not save: {error}", True)
            return
        self.settings.set_profile_message("Details saved.")
        server.log("Account details saved")
        self.user["name"] = " ".join(self.settings.profile_name_var.get().split())
        self.refresh_user_chip()
        self.toast("Details saved", "good")

    def do_send_reset(self):
        user = self.user
        if not user:
            return
        if not messagebox.askyesno(
                "DeskView", f"Send a password reset email to {user['email']}?"):
            return
        self.settings.set_busy(True)
        self.settings.set_password_message("Sending...")
        email = user["email"]
        self.run_bg(lambda: firebase_send_password_reset(FIREBASE_WEB_API_KEY, email),
                    self.after_send_reset)

    def after_send_reset(self, _result, error):
        self.settings.set_busy(False)
        if error:
            self.settings.set_password_message(str(error), True)
            return
        email = self.user["email"] if self.user else "your email"
        self.settings.set_password_message(
            f"We sent a link to {email}. Open it to choose a new password "
            "(check your spam folder if you can't find it).")

    # ---------- helpers ----------

    def run_bg(self, work, done=None):
        """Runs work() on a thread, then done(result, error) on the window thread."""
        def runner():
            try:
                result, error = work(), None
            except Exception as e:
                result, error = None, e
            if done:
                self.ui_queue.put(lambda: done(result, error))
        threading.Thread(target=runner, daemon=True).start()

    def set_busy(self, value):
        self.busy = value
        self.refresh_ui()

    def access_now(self):
        if self.runner.running and server.live.access_ready.is_set():
            self.access_cache = server.live.access_granted
        return self.access_cache

    def ensure_visible(self):
        """If the app started hidden but needs the user (to sign in), show the window."""
        if self.root.state() == "withdrawn":
            self.show_window()

    # ---------- start with Windows ----------

    def toggle_autostart(self):
        wanted = self.autostart_var.get()
        try:
            set_autostart(wanted)
            server.log("DeskView will start when you sign in to Windows" if wanted
                       else "DeskView will no longer start with Windows")
        except Exception as e:
            server.log(f"Could not change the startup setting: {e}")
            self.autostart_var.set(not wanted)

    # ---------- sign in ----------

    def try_restore(self):
        if self.user:
            return
        if not FIREBASE_WEB_API_KEY:
            self.set_login_msg(CONFIG_HELP, True)
            self.ensure_visible()
            return
        self.run_bg(restore_login, self.after_restore)

    def after_restore(self, user, error):
        if self.user:
            return
        if error:
            server.log(f"Could not restore the saved login: {error}")
            self.set_login_msg("Waiting for the internet...")
            self.root.after(10000, self.try_restore)
            return
        if user:
            self.enter_main(user)
        else:
            self.set_login_msg("")
            self.ensure_visible()  # nobody is signed in: the user has to see this

    def do_sign_in(self):
        email = self.email_var.get().strip()
        password = self.password_var.get()
        if not FIREBASE_WEB_API_KEY:
            self.set_login_msg(CONFIG_HELP, True)
            return
        if not email or not password:
            self.set_login_msg("Enter your email and password.", True)
            return
        self.set_login_msg("Signing in...")
        self.set_busy(True)
        self.run_bg(lambda: firebase_sign_in(email, password), self.after_sign_in)

    def after_sign_in(self, result, error):
        self.set_busy(False)
        self.password_var.set("")
        if error:
            self.set_login_msg(str(error), True)
            return
        email = result.get("email", "")
        save_login(email, result.get("refreshToken", ""))
        self.enter_main({"email": email, "uid": result["localId"]})

    # ---------- sign up ----------

    def do_sign_up(self, profile):
        if not FIREBASE_WEB_API_KEY:
            self.signup_form.set_message(CONFIG_HELP, True)
            return
        self.signup_form.set_message("Creating your account...")
        self.set_busy(True)
        self.run_bg(lambda: create_account(profile), self.after_sign_up)

    def after_sign_up(self, result, error):
        self.set_busy(False)
        if error:
            self.signup_form.set_message(str(error), True)
            return
        email = result.get("email", "")
        save_login(email, result.get("refreshToken", ""))
        self.signup_form.clear()
        self.enter_main({"email": email, "uid": result["localId"]})

    def enter_main(self, user):
        self.user = user
        self.show_main()
        server.log(f"Signed in as {user['email']}")
        self.run_bg(lambda: load_profile(user["uid"]), self.after_name_loaded)
        self.set_busy(True)
        self.run_bg(lambda: server.register_device(user), self.after_register)

    def after_register(self, access, error):
        self.set_busy(False)
        if isinstance(error, server.DeviceOwnedByOther):
            self.do_sign_out(str(error), True)
            return
        if error:
            self.register_failures += 1
            wait = min(30 * 2 ** (self.register_failures - 1), 600)  # 30s, 60s, 2min ... max 10min
            server.log(f"Could not reach Firebase: {error}. Trying again in {wait} seconds...")
            self.root.after(wait * 1000, self.retry_register)
            return
        self.register_failures = 0
        self.access_cache = access
        self.refresh_devices()
        if access:
            server.log("Remote access is already ON - starting the server")
            self.runner.start()
        else:
            server.log("Remote access is OFF. Press 'Grant access' to turn it on.")

    def retry_register(self):
        user = self.user
        if not user:
            return  # signed out in the meantime
        self.set_busy(True)
        self.run_bg(lambda: server.register_device(user), self.after_register)

    def do_sign_out(self, message="", error=False):
        self.runner.stop()
        clear_login()
        self.user = None
        self.devices = []
        self.last_rows = None
        self.access_cache = False
        self.name_loaded = False
        self.devices_loaded = False
        self.device_list.show_loading()
        server.log("Signed out")
        self.show_login(message, error)
        self.ensure_visible()

    # ---------- devices ----------

    def refresh_devices(self):
        if not self.user:
            return
        uid = self.user["uid"]
        self.run_bg(lambda: server.list_devices(uid), self.after_devices)

    def after_devices(self, result, error):
        self.devices_loaded = True
        self.last_rows = None
        if error:
            server.log(f"Could not load your devices: {error}")
            return
        self.devices = result
        for d in result:
            if d["id"] != server.DEVICE_ID:
                continue
            if time.time() > self.view_pause_until:
                self.view_only_var.set(d["view_only"])
                self.view_lock_var.set(d["view_only_locked"])
            if not self.name_loaded:  # first time only, so what you type is never overwritten
                self.name_var.set(d["name"])
                self.name_loaded = True

    def remove_selected(self):
        selected = self.device_list.selection()
        if not selected or not self.user:
            return
        device_id = selected[0]
        if device_id == server.DEVICE_ID:
            messagebox.showinfo("DeskView", "That's the laptop you're using. "
                                "Use 'Revoke access' to turn remote access off.")
            return
        if not messagebox.askyesno("DeskView", "Remove this device from your account?"):
            return
        uid = self.user["uid"]
        self.run_bg(lambda: server.remove_device(device_id, uid), self.after_remove)

    def after_remove(self, _result, error):
        if error:
            server.log(f"Could not remove the device: {error}")
        else:
            server.log("Device removed from your account")
            self.toast("Device removed", "good")
        self.refresh_devices()

    def render_devices(self, access, running):
        if not self.devices_loaded:
            return
        rows = []
        for d in self.devices:
            mine = d["id"] == server.DEVICE_ID
            rows.append({
                "id": d["id"], "name": d["name"], "mine": mine,
                "access": bool(access if mine else d["access_granted"]),
                "online": bool(running if mine else d["online"]),
            })
        if rows == self.last_rows:
            return
        self.last_rows = rows
        self.device_list.render(rows)

    # ---------- grant / revoke ----------

    def do_grant(self):
        self.set_busy(True)
        self.run_bg(lambda: server.set_access(True), self.after_grant)

    def after_grant(self, _result, error):
        self.set_busy(False)
        if error:
            server.log(f"Could not grant access: {error}")
            self.toast("Could not turn remote access on", "bad")
            return
        self.access_cache = True
        server.log("Access granted from this laptop")
        self.toast("Remote access is on", "good")
        self.runner.start()
        self.refresh_devices()

    def do_revoke(self):
        self.runner.stop()
        self.set_busy(True)
        self.run_bg(lambda: server.set_access(False), self.after_revoke)

    def after_revoke(self, _result, error):
        self.set_busy(False)
        if error:
            server.log(f"Could not revoke access: {error}")
            self.toast("Could not turn remote access off", "bad")
            return
        self.access_cache = False
        server.log("Access revoked")
        self.toast("Remote access is off")
        self.refresh_devices()

    # ---------- view only ----------

    def do_save_view_options(self):
        self.view_pause_until = time.time() + 3  # let the write land before reading the live value back
        view_only, locked = self.view_only_var.get(), self.view_lock_var.get()
        self.run_bg(lambda: server.set_view_options(view_only, locked), self.after_save_view)

    def after_save_view(self, _result, error):
        if error:
            self.view_pause_until = 0.0
            server.log(f"Could not save the view-only setting: {error}")
            return
        server.log("View-only settings saved")
        self.toast("View-only settings saved", "good")

    # ---------- name shown on the phone ----------

    def do_save_name(self):
        name = self.name_var.get()
        self.run_bg(lambda: server.set_display_name(name), self.after_save_name)

    def after_save_name(self, _result, error):
        if error:
            server.log(f"Could not save the name: {error}")
            return
        server.log("Name saved. Your phone will show it in the device list")
        self.toast("Name saved", "good")
        self.refresh_devices()

    # ---------- shared folders ----------

    def refresh_folder_list(self):
        self.folder_list.delete(0, "end")
        for path in server.load_shared_folders():
            self.folder_list.insert("end", path)
        if self.folder_list.size():
            self.folder_hint.place_forget()
        else:
            self.folder_hint.place(relx=0.5, rely=0.45, anchor="center")
            self.folder_hint.lift()

    def add_shared_folder(self):
        path = filedialog.askdirectory(title="Choose a folder to share with your phone")
        if not path:
            return
        path = os.path.normpath(path)
        folders = server.load_shared_folders()
        if path in folders:
            return
        folders.append(path)
        server.save_shared_folders(folders)
        server.log(f"Shared folder added: {path}")
        self.toast("Folder shared", "good")
        self.refresh_folder_list()

    def remove_shared_folder(self):
        selected = self.folder_list.curselection()
        if not selected:
            return
        path = self.folder_list.get(selected[0])
        folders = server.load_shared_folders()
        if path in folders:
            folders.remove(path)
            server.save_shared_folders(folders)
            server.log(f"Shared folder removed: {path}")
        self.toast("Folder removed")
        self.refresh_folder_list()

    # ---------- start / stop ----------

    def toggle_server(self):
        if self.runner.running:
            self.runner.stop()
        elif self.access_now():
            self.runner.start()
        else:
            messagebox.showinfo("DeskView", "Press 'Grant access' first.")

    # ---------- refresh loop ----------

    def tick(self):
        while True:
            try:
                job = self.ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                job()
            except Exception as e:
                server.log(f"UI error: {e}")
        self.drain_log()
        self.refresh_ui()
        self.sample_system()
        self.update_tray()
        self.root.after(300, self.tick)

    def drain_log(self):
        while True:
            try:
                line = server.log_queue.get_nowait()
            except queue.Empty:
                break
            self.log_lines.append(line)
            del self.log_lines[:-300]
            self.append_log(line)

    def refresh_ui(self):
        self.login_btn.configure(state="disabled" if self.busy else "normal")
        self.signup_link.configure(state="disabled" if self.busy else "normal")
        self.signup_form.set_busy(self.busy)
        if not self.user:
            return
        running = self.runner.running
        access = self.access_now()

        self.refresh_user_chip()
        self.access_var.set("ON" if access else "OFF")
        self.set_access_colour(PAL["good"] if access else PAL["bad"])
        self.server_var.set(server.status["text"])
        self.pulse.set_active(running)

        self.grant_btn.configure(
            state="normal" if not access and not self.busy else "disabled")
        self.revoke_btn.configure(
            state="normal" if access and not self.busy else "disabled")
        self.server_btn.configure(
            text="Stop server" if running else "Start server",
            state="normal" if (running or access) and not self.busy else "disabled")
        if (self.runner.running and server.live.access_ready.is_set()
                and time.time() > self.view_pause_until):
            self.view_only_var.set(server.live.view_only)
            self.view_lock_var.set(server.live.view_only_locked)
        self.render_devices(access, running)

    # ---------- who is signed in ----------

    def display_name(self):
        """The name to show: the profile name, or the start of the email as a fallback."""
        if not self.user:
            return ""
        name = " ".join((self.user.get("name") or "").split())
        return name or self.user["email"].split("@")[0]

    def refresh_user_chip(self, force=False):
        name = self.display_name()
        hour = time.localtime().tm_hour
        greeting = ("Good morning" if hour < 12 else "Good afternoon" if hour < 18
                    else "Good evening")
        key = (name, greeting)
        if key == self.chip_key and not force:
            return
        self.chip_key = key
        shown = name if len(name) <= 24 else name[:23] + "\u2026"
        self.avatar.set_name(name)
        self.user_name_var.set(shown)
        self.greeting_var.set(greeting)

    def after_name_loaded(self, profile, error):
        if error or not self.user:
            return
        self.user["name"] = profile["name"]
        self.refresh_user_chip()

    def confirm_sign_out(self):
        if messagebox.askyesno("DeskView", "Sign out of DeskView on this laptop?\n\n"
                               "Remote access stops until you sign in again."):
            self.do_sign_out()

    # ---------- toasts, motion and themes ----------

    def toast(self, text, kind="info"):
        self.toaster.show(text, kind)

    def set_alpha(self, value):
        try:
            self.root.attributes("-alpha", max(0.0, min(1.0, value)))
        except tk.TclError:
            pass

    def fade_in(self, ms=380):
        self.set_alpha(0.0)
        ui_kit.tween(self.root, ms, self.set_alpha)
        self.root.after(ms + 1200, lambda: self.set_alpha(1.0))  # never leave it see-through

    def set_access_colour(self, colour):
        """The big ON/OFF fades to its new colour instead of snapping."""
        if colour == self.access_colour:
            return
        old = self.access_colour or colour
        self.access_colour = colour
        label = self.access_label
        ui_kit.tween(label, 320, lambda t: label.configure(foreground=ui_kit.blend(old, colour, t)))

    def change_theme(self, choice):
        if choice == PREFS["theme"]:
            return
        PREFS["theme"] = choice
        save_prefs(PREFS)

        def swap():
            PAL.clear()
            PAL.update(ui_kit.palette(resolve_theme(choice)))
            self.rebuild_ui(reopen_tab=1)
            ui_kit.tween(self.root, 240, lambda t: self.set_alpha(0.55 + 0.45 * t))

        ui_kit.tween(self.root, 140, lambda t: self.set_alpha(1 - 0.45 * t), done=swap)

    def toggle_motion(self):
        PREFS["reduce_motion"] = bool(self.settings.reduce_motion_var.get())
        ui_kit.set_motion(not PREFS["reduce_motion"])
        save_prefs(PREFS)

    def rebuild_ui(self, reopen_tab=None):
        """Builds every screen again in the new colours and returns to where you were."""
        on_settings = self.settings.winfo_ismapped()
        on_signup = self.signup_form.winfo_ismapped()
        email, password = self.email_var.get(), self.password_var.get()
        tab = self.tabs.selected
        for screen in (self.login_frame, self.signup_form, self.main_frame, self.settings):
            screen.destroy()
        ui_kit.apply_theme(self.root, PAL)
        set_title_bar(self.root, PAL["dark"])
        self.access_colour = None
        self.chip_key = None
        self.last_rows = None
        self.name_loaded = False
        self.build_login_frame()
        self.build_signup_frame()
        self.build_main_frame()
        self.build_settings_frame()
        self.email_var.set(email)
        self.password_var.set(password)
        for line in self.log_lines:
            self.append_log(line)
        self.tabs.select(tab)
        if not self.user:
            self.signup_form.pack(fill="both", expand=True) if on_signup else self.show_login()
            return
        self.refresh_user_chip(force=True)
        if on_settings:
            self.show_settings()
            if reopen_tab is not None:
                self.settings.tabs.select(reopen_tab)
        else:
            self.show_main()
        self.refresh_devices()

    # ---------- the System tab ----------

    def tab_changed(self, index):
        if index == 2:
            self.last_sample = 0.0   # take a fresh reading right away
            self.net_prev = None

    def sample_system(self):
        if psutil is None or not self.rings or self.net_spark is None:
            return
        if self.tabs.selected != 2 or not self.main_frame.winfo_ismapped():
            return
        now = time.time()
        if now - self.last_sample < 1.0:
            return
        elapsed = now - self.last_sample if self.last_sample else 0.0
        self.last_sample = now
        try:
            cpu = psutil.cpu_percent(None)
            mem = psutil.virtual_memory()
            try:
                disk = psutil.disk_usage(SYSTEM_DRIVE)
            except Exception:
                disk = psutil.disk_usage(os.path.abspath(os.sep))
            counters = psutil.net_io_counters()
            uptime = int(now - psutil.boot_time())
            battery = psutil.sensors_battery()
        except Exception:
            return
        gb = 1024 ** 3
        self.rings["cpu"].set_value(cpu)
        self.rings["mem"].set_value(mem.percent)
        self.rings["disk"].set_value(disk.percent)
        threads = psutil.cpu_count() or 1
        self.ring_notes["cpu"].set(f"{threads} thread" + ("" if threads == 1 else "s"))
        self.ring_notes["mem"].set(f"{mem.used / gb:.1f} of {mem.total / gb:.0f} GB")
        self.ring_notes["disk"].set(f"{disk.used / gb:.0f} of {disk.total / gb:.0f} GB")
        if self.net_prev is not None and elapsed > 0:
            down = (counters.bytes_recv - self.net_prev.bytes_recv) / elapsed
            up = (counters.bytes_sent - self.net_prev.bytes_sent) / elapsed
            self.net_spark.push(down, up)
            self.net_var.set(f"Down {format_speed(down)}      Up {format_speed(up)}")
        self.net_prev = counters

        days, rest = divmod(uptime, 86400)
        hours, minutes = divmod(rest // 60, 60)
        chips = [(f"Up {days}d {hours}h" if days else f"Up {hours}h {minutes}m", "accent")]
        if battery is not None:
            text = f"Battery {round(battery.percent)}%" + (", charging" if battery.power_plugged else "")
            chips.append((text, "good" if battery.power_plugged or battery.percent > 25 else "warn"))
        if chips != self.chips_key:
            self.chips_key = chips
            for child in self.sys_chips.winfo_children():
                child.destroy()
            for text, kind in chips:
                Chip(self.sys_chips, PAL, text, kind, surface=PAL["background"]).pack(
                    side="left", padx=(0, 8))

    # ---------- activity log and folders ----------

    def append_log(self, line):
        """Adds one line to the Activity tab: time in grey, problems in red."""
        self.log_text.configure(state="normal")
        self.log_text.insert("end", line[:8], "time")
        rest = line[8:] + "\n"
        problem = re.search(r"could not|failed|error|fatal|unreachable", rest, re.I)
        self.log_text.insert("end", rest, "bad" if problem else ())
        lines = int(self.log_text.index("end-1c").split(".")[0])
        if lines > 300:
            self.log_text.delete("1.0", f"{lines - 300}.0")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def copy_log(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.log_text.get("1.0", "end-1c"))
        self.toast("Activity copied", "good")

    def clear_log(self):
        self.log_lines.clear()
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def open_shared_folder(self, _event=None):
        selected = self.folder_list.curselection()
        if not selected:
            return
        try:
            os.startfile(self.folder_list.get(selected[0]))
        except Exception as e:
            self.toast(f"Could not open the folder: {e}", "bad")

    # ---------- tray ----------

    def start_tray(self):
        menu = pystray.Menu(
            pystray.MenuItem("Open DeskView",
                             lambda icon, item: self.ui_queue.put(self.show_window),
                             default=True),
            pystray.MenuItem("Quit", lambda icon, item: self.quit_app()),
        )
        self.tray = pystray.Icon("DeskView", make_icon(False), "DeskView", menu)
        self.tray.run_detached()

    def update_tray(self):
        if not self.tray:
            return
        state = (self.runner.running, server.status["text"])
        if state == self.last_tray_state:
            return
        self.last_tray_state = state
        self.tray.icon = make_icon(bool(state[0]))
        self.tray.title = f"DeskView - {state[1]}"

    def show_window(self):
        self.root.deiconify()
        set_title_bar(self.root, PAL["dark"])  # the title bar repaints when the window reappears
        self.fade_in(160)
        self.root.lift()
        self.root.focus_force()
        self.refresh_devices()

    def hide_window(self):
        self.root.withdraw()
        if not self.hint_shown:
            self.hint_shown = True
            server.log("Still running in the system tray. Right-click the tray icon "
                       "(it may be under the ^ arrow) to open or quit.")

    # ---------- quit ----------

    def quit_app(self):
        """Quits for real. Used by the Quit button and the tray menu."""
        threading.Thread(target=self._shutdown_and_exit, daemon=True).start()

    def _shutdown_and_exit(self):
        server.log("Quitting...")
        self.runner.stop()  # lets the server mark this laptop offline
        deadline = time.time() + 4
        while self.runner.running and time.time() < deadline:
            time.sleep(0.1)
        try:
            if self.tray:
                self.tray.stop()  # removes the tray icon
        except Exception:
            pass
        time.sleep(0.3)
        os._exit(0)  # ends the process even if a background thread is still busy


if __name__ == "__main__":
    try:
        DeskViewApp().root.mainloop()
    except Exception:
        server.log("Fatal error:\n" + traceback.format_exc())
        ctypes.windll.user32.MessageBoxW(
            0, f"DeskView stopped unexpectedly.\n\nDetails are in deskview.log in:\n{server.BASE_DIR}",
            "DeskView", 0x10)
        raise
