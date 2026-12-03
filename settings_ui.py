"""The Settings screen of the laptop app.

Three tabs:
  Account        name, email, date of birth, and a password-reset email
  Remote access  view only, and who is allowed to change it
  General        start with Windows, and the name shown on the phone

app.py owns the window and the work behind each button; this module only builds
the screen. The variables it creates (view_only_var, view_lock_var, autostart_var,
name_var) are the ones app.py reads and writes.
"""

import datetime
import tkinter as tk
from tkinter import ttk

from signup_ui import MONTHS

WRAP = 440


class SettingsFrame(ttk.Frame):
    def __init__(self, parent, colors, can_autostart, on_back, on_save_profile,
                 on_send_reset, on_view_options, on_autostart, on_save_name):
        super().__init__(parent)
        self.colors = colors
        self.on_save_profile = on_save_profile

        top = ttk.Frame(self)
        top.pack(fill="x", padx=12, pady=(12, 0))
        ttk.Button(top, text="< Back", command=on_back).pack(side="left")
        ttk.Label(top, text="Settings", font=("Segoe UI", 16, "bold")
                  ).pack(side="left", padx=12)

        tabs = ttk.Notebook(self)
        tabs.pack(fill="both", expand=True, padx=12, pady=10)

        self._build_account(tabs, on_send_reset)
        self._build_remote(tabs, on_view_options)
        self._build_general(tabs, can_autostart, on_autostart, on_save_name)

    # ---------- small helpers ----------

    def _note(self, parent, text):
        return ttk.Label(parent, text=text, wraplength=WRAP, justify="left",
                         foreground=self.colors["muted"])

    def _message(self, var, label, text, error=False):
        var.set(text)
        label.configure(foreground=self.colors["bad"] if error else self.colors["muted"])

    # ---------- Account ----------

    def _build_account(self, tabs, on_send_reset):
        tab = ttk.Frame(tabs, padding=14)
        tabs.add(tab, text="  Account  ")
        tab.columnconfigure(1, weight=1)

        self.profile_name_var = tk.StringVar()
        self.email_var = tk.StringVar()
        self.day_var = tk.StringVar()
        self.month_var = tk.StringVar()
        self.year_var = tk.StringVar()

        ttk.Label(tab, text="Full name").grid(row=0, column=0, sticky="w", pady=5)
        self.profile_name_entry = ttk.Entry(tab, textvariable=self.profile_name_var)
        self.profile_name_entry.grid(row=0, column=1, sticky="ew", padx=(12, 0))

        ttk.Label(tab, text="Email").grid(row=1, column=0, sticky="w", pady=5)
        ttk.Label(tab, textvariable=self.email_var, foreground=self.colors["muted"]
                  ).grid(row=1, column=1, sticky="w", padx=(12, 0))

        ttk.Label(tab, text="Date of birth").grid(row=2, column=0, sticky="w", pady=5)
        dob = ttk.Frame(tab)
        dob.grid(row=2, column=1, sticky="w", padx=(12, 0))
        today = datetime.date.today()
        ttk.Combobox(dob, textvariable=self.day_var, state="readonly", width=4,
                     values=[str(d) for d in range(1, 32)]).pack(side="left")
        ttk.Combobox(dob, textvariable=self.month_var, state="readonly", width=11,
                     values=MONTHS).pack(side="left", padx=6)
        ttk.Combobox(dob, textvariable=self.year_var, state="readonly", width=6,
                     values=[str(y) for y in range(today.year, 1899, -1)]
                     ).pack(side="left")

        self.save_profile_btn = ttk.Button(tab, text="Save details",
                                           command=self._save_profile)
        self.save_profile_btn.grid(row=3, column=1, sticky="w", padx=(12, 0), pady=(12, 0))
        self.profile_msg = tk.StringVar()
        self.profile_msg_label = ttk.Label(tab, textvariable=self.profile_msg,
                                           wraplength=WRAP, justify="left")
        self.profile_msg_label.grid(row=4, column=0, columnspan=2, sticky="w", pady=(6, 0))

        ttk.Separator(tab).grid(row=5, column=0, columnspan=2, sticky="ew", pady=16)

        ttk.Label(tab, text="Password", font=("Segoe UI", 10, "bold")
                  ).grid(row=6, column=0, columnspan=2, sticky="w")
        self._note(tab, "To change your password, DeskView emails a link to your "
                        "address. Open it and choose a new one."
                   ).grid(row=7, column=0, columnspan=2, sticky="w", pady=(2, 8))
        self.reset_btn = ttk.Button(tab, text="Send password reset email",
                                    command=on_send_reset)
        self.reset_btn.grid(row=8, column=0, columnspan=2, sticky="w")
        self.reset_msg = tk.StringVar()
        self.reset_msg_label = ttk.Label(tab, textvariable=self.reset_msg,
                                         wraplength=WRAP, justify="left")
        self.reset_msg_label.grid(row=9, column=0, columnspan=2, sticky="w", pady=(6, 0))

    def set_profile(self, email, name, dob):
        """Fills in the Account tab. dob is a datetime.date or None."""
        self.email_var.set(email)
        self.profile_name_var.set(name)
        self.day_var.set(str(dob.day) if dob else "")
        self.month_var.set(MONTHS[dob.month - 1] if dob else "")
        self.year_var.set(str(dob.year) if dob else "")

    def set_profile_message(self, text, error=False):
        self._message(self.profile_msg, self.profile_msg_label, text, error)

    def set_password_message(self, text, error=False):
        self._message(self.reset_msg, self.reset_msg_label, text, error)

    def set_busy(self, busy):
        state = "disabled" if busy else "normal"
        self.save_profile_btn.configure(state=state)
        self.reset_btn.configure(state=state)

    def _save_profile(self):
        name = " ".join(self.profile_name_var.get().split())
        if len(name) < 2:
            self.set_profile_message("Enter your full name.", True)
            return
        if len(name) > 60:
            self.set_profile_message("That name is too long.", True)
            return
        parts = (self.day_var.get(), self.month_var.get(), self.year_var.get())
        if not all(parts):
            self.set_profile_message("Choose your date of birth.", True)
            return
        try:
            dob = datetime.date(int(parts[2]), MONTHS.index(parts[1]) + 1, int(parts[0]))
        except ValueError:
            self.set_profile_message("That date doesn't exist.", True)
            return
        if dob > datetime.date.today():
            self.set_profile_message("Your date of birth can't be in the future.", True)
            return
        self.on_save_profile(name, dob)

    # ---------- Remote access ----------

    def _build_remote(self, tabs, on_view_options):
        tab = ttk.Frame(tabs, padding=14)
        tabs.add(tab, text="  Remote access  ")

        self.view_only_var = tk.BooleanVar(value=False)
        self.view_lock_var = tk.BooleanVar(value=False)

        ttk.Checkbutton(tab, text="View only", variable=self.view_only_var,
                        command=on_view_options).pack(anchor="w")
        self._note(tab, "Your phone can watch this laptop's screen but can't move the "
                        "mouse or type."
                   ).pack(anchor="w", padx=(24, 0), pady=(0, 14))

        ttk.Checkbutton(tab, text="Only this laptop can change view only",
                        variable=self.view_lock_var, command=on_view_options
                        ).pack(anchor="w")
        self._note(tab, "When this is on, the View only switch in the phone app is "
                        "locked. You can only turn view only on or off here."
                   ).pack(anchor="w", padx=(24, 0))

    # ---------- General ----------

    def _build_general(self, tabs, can_autostart, on_autostart, on_save_name):
        tab = ttk.Frame(tabs, padding=14)
        tabs.add(tab, text="  General  ")
        tab.columnconfigure(0, weight=1)

        self.autostart_var = tk.BooleanVar(value=False)
        label = "Start DeskView when I sign in to Windows"
        if not can_autostart:
            label += " (packaged app only)"
        self.autostart_check = ttk.Checkbutton(tab, text=label,
                                               variable=self.autostart_var,
                                               command=on_autostart)
        self.autostart_check.grid(row=0, column=0, sticky="w")
        if not can_autostart:
            self.autostart_check.state(["disabled"])
        self._note(tab, "DeskView then starts quietly in the system tray, so your phone "
                        "can reach this laptop without you opening anything."
                   ).grid(row=1, column=0, sticky="w", padx=(24, 0), pady=(0, 18))

        ttk.Label(tab, text="Name shown on your phone", font=("Segoe UI", 10, "bold")
                  ).grid(row=2, column=0, sticky="w")
        row = ttk.Frame(tab)
        row.grid(row=3, column=0, sticky="ew", pady=(4, 0))
        row.columnconfigure(0, weight=1)
        self.name_var = tk.StringVar()
        self.name_entry = ttk.Entry(row, textvariable=self.name_var)
        self.name_entry.grid(row=0, column=0, sticky="ew")
        self.name_entry.bind("<Return>", lambda e: on_save_name())
        ttk.Button(row, text="Save name", command=on_save_name
                   ).grid(row=0, column=1, padx=(8, 0))
