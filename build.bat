@echo off
rem Run this from the Anaconda Prompt with the deskview environment active.
rem config.ini and serviceAccountKey.json must be in this folder when you build.
pip install pyinstaller
pyinstaller --noconfirm --clean --onefile --windowed --name DeskView ^
  --collect-all aiortc --collect-all av --collect-all aioice --collect-all pylibsrtp ^
  --collect-all pystray --collect-all keyring --collect-all google.cloud.firestore_v1 ^
  --collect-all sv_ttk ^
  --hidden-import win32ctypes.core ^
  --add-data "config.ini;." ^
  --add-data "serviceAccountKey.json;." ^
  app.py
echo.
echo Done. dist\DeskView.exe is the only file you need. Copy it anywhere and run it.