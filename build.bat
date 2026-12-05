@echo off
rem Run this from the Anaconda Prompt with the deskview environment active.
rem
rem config.ini is packed INSIDE DeskView.exe, so the finished .exe needs no extra file.
rem Both files below must be in this folder when you build:
rem   config.ini              (copy config.ini.example and put your Firebase Web API key in it)
rem   serviceAccountKey.json  (Firebase console -> Project settings -> Service accounts)

if not exist "config.ini" (
  echo.
  echo ERROR: config.ini was not found in this folder.
  echo Copy config.ini.example to config.ini and put your Firebase Web API key in it.
  exit /b 1
)
findstr /i /r /c:"^[ ]*web_api_key[ ]*=[ ]*[^ ]" "config.ini" >nul
if errorlevel 1 (
  echo.
  echo ERROR: config.ini has no web_api_key value under [firebase].
  exit /b 1
)
if not exist "serviceAccountKey.json" (
  echo.
  echo ERROR: serviceAccountKey.json was not found in this folder.
  exit /b 1
)

pip install pyinstaller
pyinstaller --noconfirm --clean --onefile --windowed --name DeskView ^
  --icon deskview.ico ^
  --collect-all aiortc --collect-all av --collect-all aioice --collect-all pylibsrtp ^
  --collect-all pystray --collect-all keyring --collect-all google.cloud.firestore_v1 ^
  --collect-all sv_ttk ^
  --hidden-import win32ctypes.core ^
  --add-data "config.ini;." ^
  --add-data "serviceAccountKey.json;." ^
  --add-data "deskview.ico;." ^
  --add-data "assets/BebasNeue-Regular.ttf;assets" ^
  app.py
if errorlevel 1 (
  echo.
  echo Build failed. See the messages above.
  exit /b 1
)
echo.
echo Done. dist\DeskView.exe has config.ini built in. No config file is needed next to it.
