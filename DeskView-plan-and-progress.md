# DeskView: plan and progress

Last updated: December 2, 2026

## 1. What DeskView is

DeskView lets you watch and control your Windows laptop from your Android phone, from anywhere.

- **Phone app** (Flutter, Android): sign in, pick a laptop, then use the dashboard, screen view, files and the information screens.
- **Laptop app** (Python, Windows): a window plus a tray icon. You sign in, grant access, and it keeps running quietly in the background.
- **Firebase** (free plan): login, plus a few small notes in Firestore (device info and the connection handshake). It never carries screen pictures, files or live readings.
- **WebRTC**: after the handshake, the phone and the laptop talk directly to each other over an encrypted connection. No VPN or Tailscale is needed.

## 2. How it works

```
Phone (Flutter) ---- login ----> Firebase Authentication
Phone <---- small handshake note (Firestore) ----> Laptop (Python)
Phone <======== direct WebRTC connection ========> Laptop
        channels: stats | screen | control | files | info
```

| Channel | What it carries |
|---|---|
| stats | Live readings every ~2.5 seconds: CPU (per thread), RAM, GPU (temperature, power, clocks, fan, video memory), disk and network speed, top programs, battery, uptime, drives |
| screen | Screen pictures (JPEG), the list of screens, quality settings |
| control | Mouse, typing, keyboard shortcuts, drag, quality and screen choice |
| files | Browse the shared folders, download, upload |
| info | Read-only questions: computer details, Wi-Fi details, network tools |

## 3. Progress at a glance

These percentages are my own estimates of the original plan.

| Area | Progress | Status |
|---|---|---|
| Accounts, login, devices | 100% | Done |
| Dashboard and live readings | 100% | Done |
| Screen view | 95% | Done, with one open idea (real video stream) |
| Mouse and keyboard control | 90% | Done, small gaps |
| File transfer | 80% | Done, management extras missing |
| Information screens (details, Wi-Fi, network) | 90% | Network tools built, needs your test |
| Security | 85% | Good for personal use, a few hardening ideas left |
| Laptop app and packaging | 90% | Done, rebuild needed to include the newest code |
| Looks and polish | 60% | Theme and tabs done, more possible |

**Overall: about 90% of what we planned is built.** What is left is extras, polish and hardening.

## 4. Done (you confirmed it works)

### Accounts and devices
- Email and password login on the phone, with a saved session and a log-out button.
- Laptop app login screen with a saved login (kept in Windows Credential Manager, never the password).
- Every laptop that signs in with your account joins your device list.
- Access is **granted on the laptop** and can be revoked there. A revoked laptop refuses connections within about a second.
- Friendly names: each laptop has a name (set on the laptop or by long-pressing it on the phone), and each phone has a name that the laptop shows when it connects.
- Only your account can connect to your laptop. The laptop checks this itself, and Firestore rules check it too.

### Connection
- Direct WebRTC connection that works over Wi-Fi and mobile data.
- Automatic reconnect with a retry limit, and a Reconnect button.
- Tailscale was tried first and then replaced, so nothing extra has to be installed.

### Dashboard
- Gauges for CPU, RAM, GPU and disk, a history chart, and a Wi-Fi card.
- Live readings: per-thread CPU, GPU temperature, power, clocks, fan and video memory, network and disk speed, busiest programs, drives, battery and uptime.

### Screen view
- Quality levels (Low, Medium, High, Ultra) and an Auto mode that follows your connection.
- A red marker shows where the laptop's mouse pointer is.
- Unchanged pictures are not sent again, which saves data.

### Control
- Tap to click, long-press to right-click, one-finger move, two-finger scroll.
- Typing, special keys, shortcuts (Copy, Paste, Alt+Tab and more) and a drag mode for selecting text and moving windows.
- A mouse button can never get stuck if the connection drops.

### Files
- Browse only the folders you share from the laptop, download, upload, and **Save to phone**.
- Uploads never overwrite an existing file, and partly uploaded files are cleaned up.

### Laptop app
- Window with tabs (Devices, This laptop, Folders, Activity), tray icon, and only one copy can run.
- Start with Windows (packaged app), shared folder list, dark or light theme that follows Windows, including the title bar.
- Packaged into one `DeskView.exe` with no console window.

### Information screens
- **Device details:** computer, processor, graphics, memory modules, drives, motherboard and BIOS.
- **Wi-Fi:** live signal and history, strength, band, channel, standard, link speed, router and DNS, a connection quality check (ping, jitter, loss, DNS time with a plain-language verdict), and nearby networks with channel advice.

## 5. Built, waiting for your test

| Item | What to check |
|---|---|
| Network tools | Devices on the network, internet speed test, outage and data-use history |
| Second monitor fit, Stretch, horizontal view | The whole monitor fits, rotation works, taps land correctly |
| View only and its lock | Switch on from the phone and from the laptop, and confirm the mouse and keyboard stay still |
| Live readings screen | Check the values against Task Manager |

## 6. Still planned (not started)

In the order I would do them:

1. **File manager extras:** delete, rename, new folder, a Downloads default, and files over 300 MB.
2. **Clipboard sync** between phone and laptop.
3. **Phone alerts** for high temperature, low battery, or a laptop going offline (push notifications).
4. **Phone dark theme** and a settings screen.
5. **More polish on the laptop app** (icons, spacing).
6. **Teams:** more than one person on a laptop, with roles (for example view-only for some people).
7. **Wake-on-LAN** to switch a laptop on remotely.
8. **Sharper, faster screen:** send a real video stream (H.264 or VP8) instead of pictures.
9. **TURN relay** as a fallback for networks that block direct connections.
10. **Hardening:** a laptop that signs in as you instead of holding an admin key, and a code-signed `.exe` to avoid antivirus warnings.
11. **Handshake on Realtime Database** only if Firestore's daily limits ever become a problem again.

## 7. Not possible, or deliberately left out

- **Control at the Windows lock screen or before login.** The app runs inside your signed-in Windows session, so it works after you log in.
- **Ctrl+Alt+Del and Win+L.** Windows does not let any app send these.
- **Windows run as administrator** ignore the mouse and keyboard unless DeskView itself runs as administrator.
- **Running or opening things from the information screens.** They only show data. The laptop answers from its own fixed code, and nothing the phone sends is ever executed.
- **Blocking devices or changing router settings.** DeskView only shows information.
- **CPU temperature.** Windows does not expose it without a third-party driver.
- **Serial numbers** are left out on purpose.

## 8. Files and what they do

### Laptop (project folder)
| File | Purpose |
|---|---|
| `app.py` | The window, tray icon, login, device list, grant and revoke |
| `webrtc_server.py` | The server: connection, screen, control, files, readings, information |
| `build.bat` | Builds `DeskView.exe` with PyInstaller |
| `serviceAccountKey.json` | Firebase admin key. **Secret. Never share it or put it in Git** |
| `device_id.txt` | This laptop's permanent ID |
| `shared_folders.json` | The folders your phone may open |
| `deskview.log` | Activity log (useful when the app has no console) |
| `network_history.json` | Recorded outages and daily data use |

### Phone (Flutter `lib/` folder)
| File | Purpose |
|---|---|
| `main.dart`, `login_screen.dart` | Start-up and login |
| `devices_screen.dart` | Your laptops, renaming, phone name |
| `dashboard_screen.dart` | Gauges, charts, live readings and the buttons to other screens |
| `screen_webrtc.dart` | Screen view, control, horizontal view, view only |
| `files_screen.dart` | File browser, download, upload, save to phone |
| `details_screen.dart`, `wifi_screen.dart`, `network_screen.dart` | The information screens |
| `info_client.dart`, `info_widgets.dart` | Shared helpers for the information screens |
| `rtc_service.dart` | The connection to the laptop |
| `phone_name.dart` | This phone's name |
| `firebase_options.dart` | Generated by FlutterFire |

## 9. What Firebase stores

Only small, slow-changing notes.

**`devices/{id}`:** PC name, display name, system, RAM and storage sizes, GPU name, owner account, `access_granted`, `online`, `view_only`, `view_only_locked`.

**`calls/{id}`:** a temporary handshake note (offer, answer, session id, phone name). Nothing else.

**Free plan limits:** about 50,000 reads and 20,000 writes per day. The current design uses a few hundred. Earlier versions polled every second and hit the limit, which is why the laptop now uses live listeners and the phone writes one note per connection.

**Rules in short:** only the owner can read their devices; the phone may rename a device and may flip `view_only` unless the laptop has locked it; only the owner can use that laptop's handshake note.

## 10. Security in short

- Access is granted on the laptop, and the laptop can switch it off at any time.
- The laptop checks that every connection request comes from the owner account.
- The phone can only ask for things on a fixed list. File access is limited to shared folders, and typed keys are limited to a safe set.
- View only stops all mouse and keyboard input, and can be locked so only the laptop can change it.
- The saved login lives in Windows Credential Manager.
- The admin key file sits on the laptop. Keep that folder private.

## 11. Set-up and build cheat sheet

**Laptop:** conda environment `deskview` (Python 3.11) with `aiortc`, `firebase-admin`, `psutil`, `nvidia-ml-py`, `mss`, `pillow`, `pyautogui`, `pystray`, `sv-ttk`, `keyring`, `pyinstaller`.

- Run while developing: `python app.py`
- Build the app: run `build.bat`, then copy `dist\DeskView` to `C:\DeskView`
- Put your Firebase Web API key in `app.py` (`FIREBASE_WEB_API_KEY`) before building
- Quit the running DeskView (tray icon, or `taskkill /F /IM DeskView.exe`) before rebuilding

**Phone:** Flutter project with `firebase_core`, `firebase_auth`, `cloud_firestore`, `flutter_webrtc`, `file_picker` (kept on version 8), `path_provider`, `open_filex`, `shared_preferences` and `device_info_plus`. After adding a package, do a full restart (`q`, then `flutter run`).

## 12. Problems we hit and how they were fixed

| Problem | Cause and fix |
|---|---|
| Build fails with just `25.0.4.1` | That is a Java version string. Point Gradle at JDK 23 with `org.gradle.java.home` in `android/gradle.properties` |
| Kotlin version errors after adding Firebase Auth | Raise the Kotlin plugin version in `settings.gradle.kts` and switch to the `compilerOptions` setting |
| Firestore "quota exceeded" | Old code polled every second. Replaced by live listeners, plus fewer writes |
| Console window flashing in the packaged app | Background commands opened windows. Fixed with `CREATE_NO_WINDOW` |
| Files screen "no response" | The laptop was still running old code. Restart the laptop app after editing |
| Screen did not fit the phone | Frames are now measured and fitted by their real shape, with Fit and Stretch |

## 13. Next steps

1. Test the network tools and the items in section 5.
2. Rebuild the `.exe` so it contains everything.
3. Choose the next feature from section 6.
