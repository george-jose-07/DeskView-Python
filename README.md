# DeskView (laptop app)

DeskView lets you watch and control your Windows laptop from your Android phone, from anywhere.
This repository is the **laptop side**: a small Windows app (window + tray icon) that signs in to
your account, lets you grant or revoke remote access, and runs the server your phone connects to.

The phone app is a separate Flutter project (`DeskView-Flutter`).

## How it works

```
Phone (Flutter) ---- login ----> Firebase Authentication
Phone <---- small handshake note (Firestore) ----> Laptop (this app)
Phone <======== direct WebRTC connection ========> Laptop
        channels: stats | screen | control | files | info
```

Firebase only handles login and a tiny handshake note. After that the phone and the laptop talk
directly over an encrypted WebRTC connection. Screen pictures, files and live readings never go
through Firebase, and no VPN is needed.

| Channel | What it carries |
|---|---|
| `stats` | CPU, RAM, GPU, disk and network readings, top programs, battery, uptime |
| `screen` | Screen pictures (JPEG), the list of monitors, quality settings |
| `control` | Mouse, typing, shortcuts, quality and monitor choice |
| `files` | Browse shared folders, download, upload |
| `info` | Read-only questions: PC details, Wi-Fi, network tools |

## Features

- Sign in or create an account; the login is saved in Windows Credential Manager (never the password).
- Access is **granted on the laptop** and can be revoked there at any time.
- Only the owner account can connect, and the laptop checks this itself.
- View-only mode (with a lock so only the laptop can change it).
- Shared folders: the phone can only see folders you add in the **Folders** tab.
- Tray icon, "start with Windows", single instance, dark/light themes, reduced-motion option.
- Live System tab (CPU, memory, storage, network) and an Activity log.

## Requirements

- Windows 10 or 11
- An **NVIDIA GPU** with its driver installed (the server reads GPU stats through NVML at start-up)
- Python 3.11 (a conda environment named `deskview` is what the project uses)
- A Firebase project with Authentication (email/password) and Firestore enabled

Python packages: `aiortc`, `firebase-admin`, `psutil`, `nvidia-ml-py`, `mss`, `pillow`,
`pyautogui`, `pystray`, `sv-ttk`, `keyring`, `pyinstaller`.

```bat
conda create -n deskview python=3.11
conda activate deskview
pip install aiortc firebase-admin psutil nvidia-ml-py mss pillow pyautogui pystray sv-ttk keyring pyinstaller
```

## Setup

You need two Firebase files in the project folder. **Neither is committed to Git.**

### 1. `config.ini` (Firebase Web API key)

Copy the example and put your key in it:

```bat
copy config.ini.example config.ini
```

```ini
[firebase]
web_api_key = YOUR_FIREBASE_WEB_API_KEY
```

Find the key in the Firebase console under **Project settings -> General -> Web API Key**.

### 2. `serviceAccountKey.json` (Firebase admin key)

Firebase console -> **Project settings -> Service accounts -> Generate new private key**.
Save the file as `serviceAccountKey.json` in the project folder.

> This key has admin access to your Firebase project. Never share it, never commit it, and keep
> the folder private. `.gitignore` already ignores it.

## Run from source

```bat
conda activate deskview
python app.py
```

## Build `DeskView.exe`

```bat
conda activate deskview
build.bat
```

The result is a single file: `dist\DeskView.exe`.

**`config.ini` is built into the .exe.** `build.bat` packs it inside, and the app reads it from
there at start-up, so you do **not** have to copy `config.ini` next to the .exe. `build.bat` stops
with a clear message if `config.ini` is missing or has no `web_api_key`.

If you want to change the key without rebuilding, put a `config.ini` next to `DeskView.exe`. A
config file next to the program is read first; the one inside the .exe is the fallback. Delete the
outside copy to go back to the built-in key.

You can also build with the spec file, which does the same thing:

```bat
pyinstaller --noconfirm --clean DeskView.spec
```

Before rebuilding, quit the running DeskView (tray icon -> Quit, or `taskkill /F /IM DeskView.exe`).

> `serviceAccountKey.json` is also added to the .exe by `build.bat`, but `webrtc_server.py`
> currently loads it from the folder that holds `DeskView.exe` (or `app.py`). Until that is
> changed, keep a copy of it next to the .exe.

## Using the app

1. Start DeskView and sign in (or create an account). This laptop is added to your device list.
2. Press **Grant access**. The server starts and the phone can connect.
3. In **Folders**, add the folders your phone may open.
4. Closing the window keeps DeskView running in the tray. Use **Quit** (or the tray menu) to stop it.
5. **Revoke access** switches remote access off; a live connection ends within about a second.

## Files DeskView creates next to the program

| File | Purpose |
|---|---|
| `device_id.txt` | This laptop's permanent ID |
| `shared_folders.json` | The folders your phone may open |
| `prefs.json` | Theme and reduced-motion choice |
| `deskview.log` | Activity log (trimmed when it passes 1 MB) |
| `network_history.json` | Recorded outages and daily data use (30 days) |

These are per-laptop and ignored by Git.

## Project layout

| File | Purpose |
|---|---|
| `app.py` | The window, tray icon, login, device list, grant and revoke |
| `webrtc_server.py` | The server: connection, screen, control, files, readings, information |
| `ui_kit.py` | Shared look and feel (colours, buttons, tabs, charts) |
| `settings_ui.py` | Settings screen |
| `signup_ui.py` | Sign-up form and Firebase sign-up / password reset calls |
| `build.bat` | Builds the single-file `DeskView.exe` |
| `DeskView.spec` | The same build as a PyInstaller spec |
| `config.ini.example` | Template for `config.ini` |
| `deskview.ico`, `assets/` | Icon and the Bebas Neue font |
| `DeskView-plan-and-progress.md` | Plan, progress and notes |

## Troubleshooting

| Problem | What to do |
|---|---|
| "config.ini was not found or has no web_api_key" | Create `config.ini` from the example and rebuild (or run from source after creating it) |
| "Could not load the server module" | Usually a missing `serviceAccountKey.json` or no NVIDIA driver. Check `deskview.log` |
| "DeskView is already running" | It is in the system tray (maybe under the ^ arrow). Quit it from there |
| Build fails at the first step | Run `build.bat` from the Anaconda Prompt with the `deskview` environment active |
| Antivirus warns about the .exe | The .exe is not code-signed yet, which is a common cause |
| Stopped unexpectedly | Details are in `deskview.log` next to the program |

## Known limitations

- Windows only, and an NVIDIA GPU is required.
- The storage readings use drive `D:`, so a PC without a `D:` drive will have problems there.
- No control at the Windows lock screen, and Windows does not allow sending Ctrl+Alt+Del or Win+L.
- Windows run as administrator ignore the mouse and keyboard unless DeskView also runs as administrator.

## Security notes

- Never commit `config.ini` or `serviceAccountKey.json`.
- Anything packed inside an .exe can be extracted by someone who has the file, so only share the
  built `DeskView.exe` with people you trust. The Firebase Web API key is meant to be public-facing,
  but the service account key is not.
- The phone can only ask for things on a fixed list: file access is limited to shared folders, and
  typed keys are limited to a safe set.
