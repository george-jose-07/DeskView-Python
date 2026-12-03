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

class SignUpForm(ttk.Frame):
    """Name, email, password (with a strength bar) and date of birth.

    on_submit(profile) is called with {"name", "email", "password", "dob"} once
    everything checks out; dob is a datetime.date. on_back() returns to sign-in.
    """

    def __init__(self, parent, colors, on_submit, on_back):
        super().__init__(parent, padding=24)
        self.colors = colors
        self.on_submit = on_submit

        ttk.Label(self, text="Create your account",
                  font=("Segoe UI", 20, "bold")).pack(pady=(10, 2))
        ttk.Label(self, text="Sign up to add this laptop to your account"
                  ).pack(pady=(0, 18))

        self.name_var = tk.StringVar()
        self.email_var = tk.StringVar()
        self.password_var = tk.StringVar()
        self.show_var = tk.BooleanVar(value=False)
        self.day_var = tk.StringVar()
        self.month_var = tk.StringVar()
        self.year_var = tk.StringVar()

        form = ttk.Frame(self)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        pad = {"padx": (12, 0), "sticky": "ew"}

        ttk.Label(form, text="Full name").grid(row=0, column=0, sticky="w", pady=5)
        self.name_entry = ttk.Entry(form, textvariable=self.name_var)
        self.name_entry.grid(row=0, column=1, **pad)

        ttk.Label(form, text="Email").grid(row=1, column=0, sticky="w", pady=5)
        self.email_entry = ttk.Entry(form, textvariable=self.email_var)
        self.email_entry.grid(row=1, column=1, **pad)

        ttk.Label(form, text="Password").grid(row=2, column=0, sticky="w", pady=5)
        self.password_entry = ttk.Entry(form, textvariable=self.password_var, show="*")
        self.password_entry.grid(row=2, column=1, **pad)

        # strength bar: four segments that fill and change colour
        meter = ttk.Frame(form)
        meter.grid(row=3, column=1, padx=(12, 0), sticky="w", pady=(2, 0))
        background = ttk.Style().lookup("TFrame", "background") or "#1c1c1c"
        self.meter = tk.Canvas(meter, width=148, height=6, highlightthickness=0,
                               bd=0, bg=background)
        self.meter.pack(side="left")
        self.strength_label = ttk.Label(meter, text="")
        self.strength_label.pack(side="left", padx=(10, 0))

        ttk.Checkbutton(form, text="Show password", variable=self.show_var,
                        command=self.toggle_password
                        ).grid(row=4, column=1, padx=(12, 0), sticky="w", pady=(4, 0))

        ttk.Label(form, text="Date of birth").grid(row=5, column=0, sticky="w", pady=(8, 5))
        dob = ttk.Frame(form)
        dob.grid(row=5, column=1, padx=(12, 0), pady=(8, 5), sticky="w")
        today = datetime.date.today()
        ttk.Combobox(dob, textvariable=self.day_var, state="readonly", width=4,
                     values=[str(d) for d in range(1, 32)]).pack(side="left")
        ttk.Combobox(dob, textvariable=self.month_var, state="readonly", width=11,
                     values=MONTHS).pack(side="left", padx=6)
        ttk.Combobox(dob, textvariable=self.year_var, state="readonly", width=6,
                     values=[str(y) for y in range(today.year, 1899, -1)]).pack(side="left")

        self.submit_btn = ttk.Button(self, text="Create account", command=self.submit)
        self.submit_btn.pack(pady=(18, 6), ipadx=12)
        self.message = tk.StringVar()
        self.message_label = ttk.Label(self, textvariable=self.message,
                                       wraplength=420, justify="center")
        self.message_label.pack()

        back = ttk.Frame(self)
        back.pack(pady=(14, 0))
        ttk.Label(back, text="Already have an account?").pack(side="left")
        ttk.Button(back, text="Sign in", command=on_back).pack(side="left", padx=(8, 0))

        for entry in (self.name_entry, self.email_entry, self.password_entry):
            entry.bind("<Return>", lambda e: self.submit())
        self.password_var.trace_add("write", lambda *args: self.update_strength())
        self.update_strength()

    # ----- small helpers -----

    def toggle_password(self):
        self.password_entry.configure(show="" if self.show_var.get() else "*")

    def update_strength(self):
        score, label = password_strength(self.password_var.get())
        color = (self.colors["bad"] if score <= 1
                 else self.colors["warn"] if score == 2 else self.colors["ok"])
        self.meter.delete("all")
        for i in range(4):
            x = i * 40
            self.meter.create_rectangle(
                x, 0, x + 36, 6, width=0,
                fill=color if i < score else self.colors["track"])
        self.strength_label.configure(
            text=label or f"Use at least {MIN_PASSWORD} characters",
            foreground=color if label else self.colors["muted"])

    def set_message(self, text, error=False):
        self.message.set(text)
        self.message_label.configure(
            foreground=self.colors["bad"] if error else self.colors["muted"])

    def set_busy(self, busy):
        self.submit_btn.configure(state="disabled" if busy else "normal")

    def clear(self):
        for var in (self.name_var, self.email_var, self.password_var,
                    self.day_var, self.month_var, self.year_var):
            var.set("")
        self.show_var.set(False)
        self.toggle_password()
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
