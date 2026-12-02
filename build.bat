@echo off
rem Run this from the Anaconda Prompt with the deskview environment active.
pip install pyinstaller
pyinstaller --noconfirm --clean --windowed --name DeskView ^
  --collect-all aiortc --collect-all av --collect-all aioice --collect-all pylibsrtp ^
  --collect-all pystray --collect-all keyring --collect-all google.cloud.firestore_v1 ^
  --collect-all sv_ttk ^
  --hidden-import win32ctypes.core ^
  app.py
copy /Y serviceAccountKey.json dist\DeskView\
copy /Y device_id.txt dist\DeskView\
echo.
echo Done. Copy the dist\DeskView folder to C:\DeskView and run DeskView.exe from there.