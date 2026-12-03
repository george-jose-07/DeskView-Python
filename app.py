import configparser
import ctypes
import datetime
import json
import os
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
import sv_ttk
from PIL import Image, ImageDraw

from settings_ui import SettingsFrame
from signup_ui import SignUpForm, firebase_send_password_reset, firebase_sign_up

try:
    import keyring  # saves the login in Windows Credential Manager
except ImportError:
    keyring = None

FROZEN = getattr(sys, "frozen", False)      # True when running as DeskView.exe
START_HIDDEN = "--hidden" in sys.argv       # set by the "start with Windows" entry

# The folder that holds DeskView.exe (or app.py when running from source)
APP_DIR = (os.path.dirname(sys.executable) if FROZEN
           else os.path.dirname(os.path.abspath(__file__)))
CONFIG_FILE = os.path.join(APP_DIR, "config.ini")
CONFIG_HELP = ("config.ini was not found or has no web_api_key.\n"
               f"Create it in {APP_DIR} (copy config.ini) and restart DeskView.")


def load_web_api_key():
    """Reads the Firebase Web API key from config.ini, so it isn't in the code.
    (Firebase console -> Project settings -> General -> "Web API Key")"""
    parser = configparser.ConfigParser()
    try:
        if not parser.read(CONFIG_FILE, encoding="utf-8"):
            return ""
        return parser.get("firebase", "web_api_key", fallback="").strip().strip('"')
    except configparser.Error:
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
        # make Windows repaint the title bar right away
        ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0027)
    except Exception:
        pass  # an unsupported Windows version keeps the normal title bar


GREEN = (46, 160, 67, 255)
GREY = (128, 128, 128, 255)

THEME = system_theme()  # follows Windows: Settings > Personalization > Colors > Choose your mode
COLORS = {
    "dark":  {"ok": "#4caf50", "bad": "#ef5350", "warn": "#ffb74d", "muted": "#a0a0a0",
              "track": "#3a3a3a", "box_bg": "#1c1c1c", "box_fg": "#e6e6e6"},
    "light": {"ok": "#2e7d32", "bad": "#c62828", "warn": "#ef6c00", "muted": "#555555",
              "track": "#d6d6d6", "box_bg": "#ffffff", "box_fg": "#1a1a1a"},
}[THEME]

def apply_base_colors(window):
    """The theme sometimes leaves plain frames and labels on the old grey background.
    This sets the base colours explicitly so everything matches."""
    dark = THEME == "dark"
    bg = "#1c1c1c" if dark else "#fafafa"
    fg = "#fafafa" if dark else "#1c1c1c"
    style = ttk.Style()
    style.configure(".", background=bg, foreground=fg)
    for name in ("TFrame", "TLabel", "TLabelframe", "TCheckbutton"):
        style.configure(name, background=bg)
    style.configure("TLabel", foreground=fg)
    style.configure("TCheckbutton", foreground=fg)
    style.configure("TLabelframe.Label", background=bg, foreground=fg)
    window.configure(bg=bg)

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


def make_icon(color):
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((4, 4, 60, 60), fill=color)
    d.rectangle((18, 20, 46, 40), outline="white", width=3)  # a tiny monitor
    d.line((32, 40, 32, 48), fill="white", width=3)
    d.line((24, 48, 40, 48), fill="white", width=3)
    return img


class DeskViewApp:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("DeskView")
        sv_ttk.set_theme(THEME)   # the modern Windows 11 look
        apply_base_colors(self.root)  # make frames and labels follow the theme too
        set_title_bar(self.root, THEME == "dark")  # the title bar follows too
        height = min(680, self.root.winfo_screenheight() - 120)
        self.root.geometry(f"560x{height}")
        self.root.minsize(520, 480)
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

        self.build_login_frame()
        self.build_signup_frame()
        self.build_main_frame()
        self.build_settings_frame()
        self.show_login("Checking the saved login...")
        if START_HIDDEN:
            self.root.withdraw()  # started with Windows: live in the tray
        self.start_tray()
        self.root.after(300, self.tick)
        self.try_restore()

    # ---------- layout ----------

    def build_login_frame(self):
        f = self.login_frame = ttk.Frame(self.root, padding=24)
        ttk.Label(f, text="DeskView", font=("Segoe UI", 22, "bold")).pack(pady=(40, 4))
        ttk.Label(f, text="Sign in to add this laptop to your account").pack(pady=(0, 24))

        form = ttk.Frame(f)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="Email").grid(row=0, column=0, sticky="w", pady=4)
        self.email_var = tk.StringVar()
        ttk.Entry(form, textvariable=self.email_var).grid(
            row=0, column=1, sticky="ew", padx=(12, 0))
        ttk.Label(form, text="Password").grid(row=1, column=0, sticky="w", pady=4)
        self.password_var = tk.StringVar()
        password_entry = ttk.Entry(form, textvariable=self.password_var, show="*")
        password_entry.grid(row=1, column=1, sticky="ew", padx=(12, 0))
        password_entry.bind("<Return>", lambda e: self.do_sign_in())

        self.login_btn = ttk.Button(f, text="Sign in", command=self.do_sign_in)
        self.login_btn.pack(pady=16)
        self.login_msg = tk.StringVar()
        self.login_msg_label = ttk.Label(f, textvariable=self.login_msg,
                                         wraplength=420, justify="center")
        self.login_msg_label.pack()

        # a way to the sign-up screen for people who don't have an account yet
        new_here = ttk.Frame(f)
        new_here.pack(pady=(24, 0))
        ttk.Label(new_here, text="New to DeskView?").pack(side="left")
        self.signup_link = ttk.Button(new_here, text="Create an account",
                                      command=self.show_signup)
        self.signup_link.pack(side="left", padx=(8, 0))

    def build_signup_frame(self):
        self.signup_form = SignUpForm(
            self.root, COLORS, on_submit=self.do_sign_up, on_back=self.back_to_login)

    def build_main_frame(self):
        f = self.main_frame = ttk.Frame(self.root)

        top = ttk.Frame(f)
        top.pack(fill="x", padx=12, pady=(12, 0))
        ttk.Label(top, text="DeskView", font=("Segoe UI", 16, "bold")).pack(side="left")
        ttk.Button(top, text="Sign out", command=self.do_sign_out).pack(side="right")
        ttk.Button(top, text="Settings", command=self.show_settings
                   ).pack(side="right", padx=(0, 8))
        self.account_var = tk.StringVar()
        ttk.Label(f, textvariable=self.account_var).pack(anchor="w", padx=12, pady=(0, 6))

        # the bottom row is packed first so it always keeps its space
        bottom = ttk.Frame(f)
        bottom.pack(side="bottom", fill="x", padx=12, pady=(4, 10))
        ttk.Label(bottom, text="Closing this window keeps DeskView running in the tray."
                  ).pack(side="left")
        ttk.Button(bottom, text="Quit", command=self.quit_app).pack(side="right")

        tabs = ttk.Notebook(f)
        tabs.pack(fill="both", expand=True, padx=12, pady=4)

        # ----- Devices -----
        devices_tab = ttk.Frame(tabs, padding=10)
        tabs.add(devices_tab, text="  Devices  ")
        self.tree = ttk.Treeview(devices_tab, columns=("name", "access", "online"),
                                 show="headings", height=8, selectmode="browse")
        for col, text, width in (("name", "Device", 260), ("access", "Access", 70),
                                 ("online", "Online", 70)):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width, anchor="w")
        self.tree.pack(fill="both", expand=True)
        row = ttk.Frame(devices_tab)
        row.pack(fill="x", pady=(8, 0))
        ttk.Button(row, text="Refresh", command=self.refresh_devices).pack(side="left")
        ttk.Button(row, text="Remove selected", command=self.remove_selected
                   ).pack(side="left", padx=6)

        # ----- This laptop -----
        box = ttk.Frame(tabs, padding=10)
        tabs.add(box, text="  This laptop  ")
        box.columnconfigure(1, weight=1)
        ttk.Label(box, text="Remote access:").grid(row=0, column=0, sticky="w", pady=2)
        self.access_var = tk.StringVar(value="...")
        self.access_label = ttk.Label(box, textvariable=self.access_var,
                                      font=("Segoe UI", 10, "bold"))
        self.access_label.grid(row=0, column=1, sticky="w")
        ttk.Label(box, text="Server:").grid(row=1, column=0, sticky="w", pady=2)
        self.server_var = tk.StringVar(value="Stopped")
        ttk.Label(box, textvariable=self.server_var).grid(row=1, column=1, sticky="w")

        btns = ttk.Frame(box)
        btns.grid(row=2, column=0, columnspan=2, sticky="w", pady=8)
        self.grant_btn = ttk.Button(btns, text="Grant access", command=self.do_grant)
        self.revoke_btn = ttk.Button(btns, text="Revoke access", command=self.do_revoke)
        self.server_btn = ttk.Button(btns, text="Start server", command=self.toggle_server)
        for button in (self.grant_btn, self.revoke_btn, self.server_btn):
            button.pack(side="left", padx=(0, 6))

        # ----- Folders -----
        folders_tab = ttk.Frame(tabs, padding=10)
        tabs.add(folders_tab, text="  Folders  ")
        ttk.Label(folders_tab, text="Folders your phone can open:").pack(anchor="w")
        self.folder_list = tk.Listbox(folders_tab, height=8, activestyle="none",
                                      bg=COLORS["box_bg"], fg=COLORS["box_fg"],
                                      relief="flat", highlightthickness=0, borderwidth=6)
        self.folder_list.pack(fill="both", expand=True, pady=(4, 0))
        folder_buttons = ttk.Frame(folders_tab)
        folder_buttons.pack(fill="x", pady=(8, 0))
        ttk.Button(folder_buttons, text="Add folder...",
                   command=self.add_shared_folder).pack(side="left")
        ttk.Button(folder_buttons, text="Remove selected",
                   command=self.remove_shared_folder).pack(side="left", padx=6)
        self.refresh_folder_list()

        # ----- Activity -----
        log_tab = ttk.Frame(tabs, padding=10)
        tabs.add(log_tab, text="  Activity  ")
        self.log_text = tk.Text(log_tab, height=10, state="disabled", wrap="word",
                                font=("Consolas", 9), bg=COLORS["box_bg"],
                                fg=COLORS["box_fg"], relief="flat", borderwidth=8)
        scroll = ttk.Scrollbar(log_tab, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)

    def set_login_msg(self, text, error=False):
        self.login_msg.set(text)
        self.login_msg_label.configure(foreground=COLORS["bad"] if error else COLORS["muted"])

    def show_login(self, message="", error=False):
        self.main_frame.pack_forget()
        self.signup_form.pack_forget()
        self.settings.pack_forget()
        self.login_frame.pack(fill="both", expand=True)
        self.set_login_msg(message, error)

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
        self.settings.set_profile(self.user["email"], "", None)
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
        selected = self.tree.selection()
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
        self.refresh_devices()

    def render_devices(self, access, running):
        rows = []
        for d in self.devices:
            mine = d["id"] == server.DEVICE_ID
            rows.append((
                d["id"],
                d["name"] + ("  (this laptop)" if mine else ""),
                "ON" if (access if mine else d["access_granted"]) else "OFF",
                "Yes" if (running if mine else d["online"]) else "No",
            ))
        if rows == self.last_rows:
            return
        self.last_rows = rows
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        for row in rows:
            self.tree.insert("", "end", iid=row[0], values=row[1:])
        if selected and self.tree.exists(selected[0]):
            self.tree.selection_set(selected[0])

    # ---------- grant / revoke ----------

    def do_grant(self):
        self.set_busy(True)
        self.run_bg(lambda: server.set_access(True), self.after_grant)

    def after_grant(self, _result, error):
        self.set_busy(False)
        if error:
            server.log(f"Could not grant access: {error}")
            return
        self.access_cache = True
        server.log("Access granted from this laptop")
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
            return
        self.access_cache = False
        server.log("Access revoked")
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

    # ---------- name shown on the phone ----------

    def do_save_name(self):
        name = self.name_var.get()
        self.run_bg(lambda: server.set_display_name(name), self.after_save_name)

    def after_save_name(self, _result, error):
        if error:
            server.log(f"Could not save the name: {error}")
            return
        server.log("Name saved. Your phone will show it in the device list")
        self.refresh_devices()

    # ---------- shared folders ----------

    def refresh_folder_list(self):
        self.folder_list.delete(0, "end")
        for path in server.load_shared_folders():
            self.folder_list.insert("end", path)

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
        self.update_tray()
        self.root.after(300, self.tick)

    def drain_log(self):
        added = False
        while True:
            try:
                line = server.log_queue.get_nowait()
            except queue.Empty:
                break
            if not added:
                self.log_text.configure(state="normal")
                added = True
            self.log_text.insert("end", line + "\n")
        if added:
            lines = int(self.log_text.index("end-1c").split(".")[0])
            if lines > 300:
                self.log_text.delete("1.0", f"{lines - 300}.0")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")

    def refresh_ui(self):
        self.login_btn.configure(state="disabled" if self.busy else "normal")
        self.signup_link.configure(state="disabled" if self.busy else "normal")
        self.signup_form.set_busy(self.busy)
        if not self.user:
            return
        running = self.runner.running
        access = self.access_now()

        self.account_var.set(f"Signed in as {self.user['email']}")
        self.access_var.set("ON" if access else "OFF")
        self.access_label.configure(foreground=COLORS["ok"] if access else COLORS["bad"])
        self.server_var.set(server.status["text"])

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

    # ---------- tray ----------

    def start_tray(self):
        menu = pystray.Menu(
            pystray.MenuItem("Open DeskView",
                             lambda icon, item: self.ui_queue.put(self.show_window),
                             default=True),
            pystray.MenuItem("Quit", lambda icon, item: self.quit_app()),
        )
        self.tray = pystray.Icon("DeskView", make_icon(GREY), "DeskView", menu)
        self.tray.run_detached()

    def update_tray(self):
        if not self.tray:
            return
        state = (self.runner.running, server.status["text"])
        if state == self.last_tray_state:
            return
        self.last_tray_state = state
        self.tray.icon = make_icon(GREEN if state[0] else GREY)
        self.tray.title = f"DeskView - {state[1]}"

    def show_window(self):
        self.root.deiconify()
        set_title_bar(self.root, THEME == "dark")  # the title bar repaints when the window reappears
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