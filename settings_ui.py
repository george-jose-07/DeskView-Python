"""The Settings screen of the laptop app.

Four tabs:
  Account        name, email, date of birth, password reset, and Sign out
  Appearance     the colour theme (same ones as the phone app) and Reduce motion
  Remote access  view only, and who is allowed to change it
  General        start with Windows, and the name shown on the phone

app.py owns the window and the work behind each button; this module only builds
the screen. The variables it creates (view_only_var, view_lock_var, autostart_var,
name_var) are the ones app.py reads and writes.
"""

import datetime
import tkinter as tk
from tkinter import ttk

import ui_kit
from signup_ui import MONTHS
from ui_kit import Panel, RoundButton, RoundEntry, Switch, TabView, ThemeSwatch

WRAP = 420


class SettingsFrame(tk.Frame):
    def __init__(self, parent, colors, can_autostart, on_back, on_save_profile,
                 on_send_reset, on_view_options, on_autostart, on_save_name,
                 on_sign_out, on_theme, theme_choice, on_motion, reduce_motion):
        super().__init__(parent, bg=colors["background"])
        self.colors = colors
        self.pal = colors
        self.on_save_profile = on_save_profile
        bg = colors["background"]

        top = tk.Frame(self, bg=bg)
        top.pack(fill="x", padx=20, pady=(18, 0))
        RoundButton(top, colors, "\u2039  Back", on_back, kind="ghost", surface=bg,
                    height=32, padx=12).pack(side="left")
        tk.Label(top, text="Settings", font=ui_kit.display(26), fg=colors["text"],
                 bg=bg).pack(side="left", padx=(10, 0))

        tabs = self.tabs = TabView(self, colors,
                                   ["Account", "Appearance", "Remote access", "General"])
        tabs.pack(fill="both", expand=True, padx=20, pady=(12, 16))

        self._build_account(tabs.pages[0], on_send_reset, on_sign_out)
        self._build_appearance(tabs.pages[1], on_theme, theme_choice, on_motion, reduce_motion)
        self._build_remote(tabs.pages[2], on_view_options)
        self._build_general(tabs.pages[3], can_autostart, on_autostart, on_save_name)

    # ---------- small helpers ----------

    def _title(self, parent, text):
        return ui_kit.label(parent, text, 10, "bold", fg=self.pal["text"])

    def _note(self, parent, text):
        return ui_kit.label(parent, text, 9, fg=self.pal["muted"], wraplength=WRAP,
                            justify="left")

    def _divider(self, parent):
        return tk.Frame(parent, height=1, bg=self.pal["line"])

    def _message(self, var, label, text, error=False):
        var.set(text)
        label.configure(fg=self.pal["bad"] if error else self.pal["muted"])

    def _switch_row(self, parent, title, note, variable, command, enabled=True):
        row = tk.Frame(parent, bg=self.pal["panel"])
        row.columnconfigure(0, weight=1)
        self._title(row, title).grid(row=0, column=0, sticky="w")
        self._note(row, note).grid(row=1, column=0, sticky="w", pady=(2, 0))
        switch = Switch(row, self.pal, variable, command, enabled)
        switch.grid(row=0, column=1, rowspan=2, sticky="e", padx=(16, 0))
        return row, switch

    # ---------- Account ----------

    def _build_account(self, page, on_send_reset, on_sign_out):
        pal = self.pal
        card = Panel(page, pal, pad=22)
        card.pack(fill="x")
        b = card.body

        self.profile_name_var = tk.StringVar()
        self.email_var = tk.StringVar()
        self.day_var = tk.StringVar()
        self.month_var = tk.StringVar()
        self.year_var = tk.StringVar()

        ui_kit.label(b, "Full name", 9, fg=pal["muted"]).pack(anchor="w")
        self.profile_name_entry = RoundEntry(b, pal, self.profile_name_var)
        self.profile_name_entry.pack(fill="x", pady=(4, 0))

        ui_kit.label(b, "Email", 9, fg=pal["muted"]).pack(anchor="w", pady=(12, 0))
        ui_kit.label(b, "", 10, fg=pal["text"], textvariable=self.email_var
                     ).pack(anchor="w", pady=(2, 0))

        ui_kit.label(b, "Date of birth", 9, fg=pal["muted"]).pack(anchor="w", pady=(12, 4))
        dob = tk.Frame(b, bg=pal["panel"])
        dob.pack(anchor="w")
        today = datetime.date.today()
        ttk.Combobox(dob, textvariable=self.day_var, state="readonly", width=4,
                     values=[str(d) for d in range(1, 32)]).pack(side="left")
        ttk.Combobox(dob, textvariable=self.month_var, state="readonly", width=11,
                     values=MONTHS).pack(side="left", padx=8)
        ttk.Combobox(dob, textvariable=self.year_var, state="readonly", width=6,
                     values=[str(y) for y in range(today.year, 1899, -1)]
                     ).pack(side="left")

        row = tk.Frame(b, bg=pal["panel"])
        row.pack(fill="x", pady=(16, 0))
        self.save_profile_btn = RoundButton(row, pal, "Save details", self._save_profile,
                                            kind="primary")
        self.save_profile_btn.pack(side="left")
        self.profile_msg = tk.StringVar()
        self.profile_msg_label = ui_kit.label(row, "", 9, fg=pal["muted"],
                                              textvariable=self.profile_msg, wraplength=260,
                                              justify="left")
        self.profile_msg_label.pack(side="left", padx=(14, 0))

        self._divider(b).pack(fill="x", pady=18)

        self._title(b, "Password").pack(anchor="w")
        self._note(b, "To change your password, DeskView emails a link to your address. "
                      "Open it and choose a new one.").pack(anchor="w", pady=(2, 10))
        row = tk.Frame(b, bg=pal["panel"])
        row.pack(fill="x")
        self.reset_btn = RoundButton(row, pal, "Send password reset email", on_send_reset)
        self.reset_btn.pack(side="left")
        self.reset_msg = tk.StringVar()
        self.reset_msg_label = ui_kit.label(row, "", 9, fg=pal["muted"],
                                            textvariable=self.reset_msg, wraplength=200,
                                            justify="left")
        self.reset_msg_label.pack(side="left", padx=(14, 0))

        self._divider(b).pack(fill="x", pady=18)

        row = tk.Frame(b, bg=pal["panel"])
        row.pack(fill="x")
        row.columnconfigure(0, weight=1)
        self._title(row, "Sign out").grid(row=0, column=0, sticky="w")
        self._note(row, "Remote access on this laptop stops until you sign in again."
                   ).grid(row=1, column=0, sticky="w", pady=(2, 0))
        RoundButton(row, pal, "Sign out", on_sign_out, kind="danger").grid(
            row=0, column=1, rowspan=2, padx=(16, 0))

    # ---------- Appearance ----------

    def _build_appearance(self, page, on_theme, theme_choice, on_motion, reduce_motion):
        pal = self.pal
        card = Panel(page, pal, pad=22)
        card.pack(fill="x")
        b = card.body

        self._title(b, "Theme").pack(anchor="w")
        self._note(b, "The same colour themes as the phone app. Auto follows Windows."
                   ).pack(anchor="w", pady=(2, 12))
        grid = tk.Frame(b, bg=pal["panel"])
        grid.pack(anchor="w")
        for i, name in enumerate(ui_kit.THEMES):
            ThemeSwatch(grid, pal, name, ui_kit.THEME_TITLES[name], name == theme_choice,
                        on_theme).grid(row=i // 4, column=i % 4, padx=(0, 10), pady=(0, 10))

        self._divider(b).pack(fill="x", pady=(6, 16))
        self.reduce_motion_var = tk.BooleanVar(value=reduce_motion)
        row, _ = self._switch_row(
            b, "Reduce motion",
            "Turns off the sliding, sweeping and fading animations.",
            self.reduce_motion_var, on_motion)
        row.pack(fill="x")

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

    def _build_remote(self, page, on_view_options):
        pal = self.pal
        card = Panel(page, pal, pad=22)
        card.pack(fill="x")
        b = card.body

        self.view_only_var = tk.BooleanVar(value=False)
        self.view_lock_var = tk.BooleanVar(value=False)

        row, _ = self._switch_row(
            b, "View only",
            "Your phone can watch this laptop's screen but can't move the mouse or type.",
            self.view_only_var, on_view_options)
        row.pack(fill="x")
        self._divider(b).pack(fill="x", pady=16)
        row, _ = self._switch_row(
            b, "Only this laptop can change view only",
            "When this is on, the View only switch in the phone app is locked. "
            "You can only turn view only on or off here.",
            self.view_lock_var, on_view_options)
        row.pack(fill="x")

    # ---------- General ----------

    def _build_general(self, page, can_autostart, on_autostart, on_save_name):
        pal = self.pal
        card = Panel(page, pal, pad=22)
        card.pack(fill="x")
        b = card.body

        self.autostart_var = tk.BooleanVar(value=False)
        note = ("DeskView then starts quietly in the system tray, so your phone can "
                "reach this laptop without you opening anything.")
        if not can_autostart:
            note += " This works in the packaged app (DeskView.exe) only."
        row, self.autostart_switch = self._switch_row(
            b, "Start DeskView when I sign in to Windows", note,
            self.autostart_var, on_autostart, enabled=can_autostart)
        row.pack(fill="x")

        self._divider(b).pack(fill="x", pady=16)

        self._title(b, "Name shown on your phone").pack(anchor="w")
        self._note(b, "This is how this laptop appears in the phone app's device list."
                   ).pack(anchor="w", pady=(2, 8))
        row = tk.Frame(b, bg=pal["panel"])
        row.pack(fill="x")
        row.columnconfigure(0, weight=1)
        self.name_var = tk.StringVar()
        self.name_entry = RoundEntry(row, pal, self.name_var)
        self.name_entry.grid(row=0, column=0, sticky="ew")
        self.name_entry.entry.bind("<Return>", lambda e: on_save_name())
        RoundButton(row, pal, "Save name", on_save_name, kind="primary", height=42
                    ).grid(row=0, column=1, padx=(10, 0))
