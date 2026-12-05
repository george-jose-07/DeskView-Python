"""The "Create your account" screen of the laptop app, and the Firebase call behind it.

app.py owns the window and the theme; this module only builds the form and talks to
Firebase's sign-up service, so it needs the colours and the API key handed to it.
"""

import datetime
import json
import re
import tkinter as tk
import urllib.error
import urllib.request
from tkinter import ttk

import ui_kit
from ui_kit import Panel, RoundButton, RoundEntry

MONTHS = ["January", "February", "March", "April", "May", "June",
          "July", "August", "September", "October", "November", "December"]
MIN_PASSWORD = 8
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

SIGN_UP_ERRORS = {
    "EMAIL_EXISTS": "An account with this email already exists. Go back and sign in instead.",
    "INVALID_EMAIL": "That email address isn't valid.",
    "WEAK_PASSWORD": "Choose a stronger password.",
    "OPERATION_NOT_ALLOWED": "Creating accounts with email is turned off for this app.",
    "TOO_MANY_ATTEMPTS_TRY_LATER": "Too many attempts. Try again later.",
}


# ---------- Firebase sign-up (the Admin SDK can't create users with a password) ----------

def _post(url, payload):
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)


def firebase_sign_up(api_key, name, email, password):
    """Creates the account and returns the same kind of reply as signing in
    (localId, email, idToken, refreshToken). Raises RuntimeError with a message
    that can be shown as it is."""
    base = "https://identitytoolkit.googleapis.com/v1/accounts:"
    try:
        result = _post(base + "signUp?key=" + api_key,
                       {"email": email, "password": password, "returnSecureToken": True})
    except urllib.error.HTTPError as e:
        try:
            code = json.load(e)["error"]["message"].split(" ")[0]
        except Exception:
            code = "UNKNOWN"
        raise RuntimeError(SIGN_UP_ERRORS.get(code, f"Sign-up failed ({code})."))
    except urllib.error.URLError:
        raise RuntimeError("No internet connection.")

    try:  # the name is also saved in Firestore, so this one is only a nice-to-have
        _post(base + "update?key=" + api_key,
              {"idToken": result["idToken"], "displayName": name,
               "returnSecureToken": False})
    except Exception:
        pass
    return result


RESET_ERRORS = {
    "EMAIL_NOT_FOUND": "No account uses that email.",
    "INVALID_EMAIL": "That email address isn't valid.",
    "TOO_MANY_ATTEMPTS_TRY_LATER": "Too many attempts. Try again later.",
}


def firebase_send_password_reset(api_key, email):
    """Asks Firebase to email a password-reset link. Raises RuntimeError with a
    message that can be shown as it is."""
    url = "https://identitytoolkit.googleapis.com/v1/accounts:sendOobCode?key=" + api_key
    try:
        _post(url, {"requestType": "PASSWORD_RESET", "email": email})
    except urllib.error.HTTPError as e:
        try:
            code = json.load(e)["error"]["message"].split(" ")[0]
        except Exception:
            code = "UNKNOWN"
        raise RuntimeError(RESET_ERRORS.get(code, f"Could not send the email ({code})."))
    except urllib.error.URLError:
        raise RuntimeError("No internet connection.")


# ---------- password strength ----------

def password_strength(password):
    """(score from 0 to 4, label). Shorter than the minimum never scores above 1."""
    if not password:
        return 0, ""
    if len(password) < MIN_PASSWORD:
        return 1, "Too short"
    score = 1
    if re.search(r"[a-z]", password) and re.search(r"[A-Z]", password):
        score += 1
    if re.search(r"\d", password):
        score += 1
    if re.search(r"[^A-Za-z0-9]", password):
        score += 1
    return score, {1: "Weak", 2: "Fair", 3: "Good", 4: "Strong"}[score]


# ---------- the form ----------

class SignUpForm(tk.Frame):
    """Name, email, password (with a strength bar) and date of birth.

    on_submit(profile) is called with {"name", "email", "password", "dob"} once
    everything checks out; dob is a datetime.date. on_back() returns to sign-in.
    """

    def __init__(self, parent, colors, on_submit, on_back):
        super().__init__(parent, bg=colors["background"])
        self.colors = colors
        self.on_submit = on_submit
        pal = colors
        panel = pal["panel"]

        card = Panel(self, pal, pad=26, width=440)
        card.place(relx=0.5, rely=0.5, anchor="center")
        b = card.body

        head = tk.Frame(b, bg=panel)
        head.pack(fill="x")
        self.logo = ui_kit.load_logo(48)
        tk.Label(head, image=self.logo, bg=panel).pack(side="left")
        titles = tk.Frame(head, bg=panel)
        titles.pack(side="left", padx=(12, 0))
        tk.Label(titles, text="Create your account", font=ui_kit.display(28),
                 fg=pal["text"], bg=panel).pack(anchor="w")
        ui_kit.label(titles, "Sign up to add this laptop to your account", 9,
                     fg=pal["muted"]).pack(anchor="w")

        self.name_var = tk.StringVar()
        self.email_var = tk.StringVar()
        self.password_var = tk.StringVar()
        self.day_var = tk.StringVar()
        self.month_var = tk.StringVar()
        self.year_var = tk.StringVar()

        def field(text, **kw):
            ui_kit.label(b, text, 9, fg=pal["muted"]).pack(anchor="w", pady=(14, 4))
            entry = RoundEntry(b, pal, **kw)
            entry.pack(fill="x")
            return entry

        self.name_entry = field("Full name", textvariable=self.name_var)
        self.email_entry = field("Email", textvariable=self.email_var)
        self.password_entry = field("Password", textvariable=self.password_var, reveal=True)

        # strength bar: four segments that fill and change colour
        meter = tk.Frame(b, bg=panel)
        meter.pack(fill="x", pady=(8, 0))
        self.meter = tk.Canvas(meter, width=148, height=6, highlightthickness=0, bd=0, bg=panel)
        self.meter.pack(side="left")
        self.strength_label = ui_kit.label(meter, "", 9, fg=pal["muted"])
        self.strength_label.pack(side="left", padx=(10, 0))

        ui_kit.label(b, "Date of birth", 9, fg=pal["muted"]).pack(anchor="w", pady=(14, 4))
        dob = tk.Frame(b, bg=panel)
        dob.pack(anchor="w")
        today = datetime.date.today()
        ttk.Combobox(dob, textvariable=self.day_var, state="readonly", width=4,
                     values=[str(d) for d in range(1, 32)]).pack(side="left")
        ttk.Combobox(dob, textvariable=self.month_var, state="readonly", width=11,
                     values=MONTHS).pack(side="left", padx=8)
        ttk.Combobox(dob, textvariable=self.year_var, state="readonly", width=6,
                     values=[str(y) for y in range(today.year, 1899, -1)]).pack(side="left")

        self.submit_btn = RoundButton(b, pal, "Create account", self.submit,
                                      kind="primary", height=44)
        self.submit_btn.pack(fill="x", pady=(22, 0))
        self.message = tk.StringVar()
        self.message_label = ui_kit.label(b, "", 9, fg=pal["muted"], textvariable=self.message,
                                          wraplength=380, justify="center")
        self.message_label.pack(pady=(8, 0))

        back = tk.Frame(b, bg=panel)
        back.pack(pady=(6, 0))
        ui_kit.label(back, "Already have an account?", 9, fg=pal["muted"]).pack(side="left")
        RoundButton(back, pal, "Sign in", on_back, kind="link", height=28, padx=8,
                    size=9).pack(side="left")

        for entry in (self.name_entry, self.email_entry, self.password_entry):
            entry.entry.bind("<Return>", lambda e: self.submit())
        self.password_var.trace_add("write", lambda *args: self.update_strength())
        self.update_strength()

    # ----- small helpers -----

    def update_strength(self):
        score, label = password_strength(self.password_var.get())
        color = (self.colors["bad"] if score <= 1
                 else self.colors["warn"] if score == 2 else self.colors["good"])
        self.meter.delete("all")
        for i in range(4):
            x = i * 40
            self.meter.create_rectangle(
                x, 0, x + 36, 6, width=0,
                fill=color if i < score else self.colors["line"])
        self.strength_label.configure(
            text=label or f"Use at least {MIN_PASSWORD} characters",
            fg=color if label else self.colors["muted"])

    def set_message(self, text, error=False):
        self.message.set(text)
        self.message_label.configure(fg=self.colors["bad"] if error else self.colors["muted"])

    def set_busy(self, busy):
        self.submit_btn.configure(state="disabled" if busy else "normal")

    def clear(self):
        for var in (self.name_var, self.email_var, self.password_var,
                    self.day_var, self.month_var, self.year_var):
            var.set("")
        self.password_entry.reset_reveal()
        self.set_message("")

    # ----- checking and sending -----

    def read_dob(self):
        """(date or None, problem or None)"""
        parts = (self.day_var.get(), self.month_var.get(), self.year_var.get())
        if not all(parts):
            return None, "Choose your date of birth."
        try:
            dob = datetime.date(int(parts[2]), MONTHS.index(parts[1]) + 1, int(parts[0]))
        except ValueError:
            return None, "That date doesn't exist."
        if dob > datetime.date.today():
            return None, "Your date of birth can't be in the future."
        return dob, None

    def submit(self):
        name = " ".join(self.name_var.get().split())
        email = self.email_var.get().strip()
        password = self.password_var.get()

        problem, focus = None, None
        if len(name) < 2:
            problem, focus = "Enter your full name.", self.name_entry
        elif len(name) > 60:
            problem, focus = "That name is too long.", self.name_entry
        elif not EMAIL_PATTERN.match(email):
            problem, focus = "Enter a valid email address.", self.email_entry
        elif len(password) < MIN_PASSWORD:
            problem, focus = (f"Use at least {MIN_PASSWORD} characters for the password.",
                              self.password_entry)
        dob = None
        if problem is None:
            dob, problem = self.read_dob()

        if problem:
            self.set_message(problem, True)
            if focus is not None:
                focus.focus_set()
            return
        self.on_submit({"name": name, "email": email, "password": password, "dob": dob})
