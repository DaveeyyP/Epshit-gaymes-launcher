@echo off
rem Builds the Windows program and its installer. Double-click this file.
rem  - the program:   dist\Epshit Gaymes Launcher\Epshit Gaymes Launcher.exe
rem  - the installer: dist-installer\EpshitGaymesLauncher-Windows-Setup.exe  (needs Inno Setup 6: https://jrsoftware.org/isdl.php)
cd /d "%~dp0..\.."
set PY=python
where python >nul 2>nul || set PY=py
echo Installing / updating the build tools...
%PY% -m pip install --upgrade pyinstaller pywebview psutil pillow legendary-gl winrt-runtime winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Media.Control winrt-Windows.Storage.Streams pystray || goto failed
echo.
echo Building the program... (a minute or two)
rem the built-in Spotify player: included if minilauncher\bin\librespot.exe is there
rem (cargo install librespot --no-default-features --features "rustls-tls-webpki-roots,rodio-backend" --root build-librespot)
set PLAYER=
if exist "minilauncher\bin\librespot.exe" set PLAYER=--add-binary "minilauncher\bin\librespot.exe;minilauncher\bin"
%PY% -m PyInstaller --noconfirm --clean --windowed --name "Epshit Gaymes Launcher" --icon "minilauncher\web\icon.ico" --add-data "minilauncher\web;minilauncher\web" %PLAYER% --collect-submodules legendary --collect-data webview --collect-data pythonnet --hidden-import clr --collect-all winrt --hidden-import pystray._win32 --exclude-module numpy --exclude-module setuptools launcher.py || goto failed
set ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe
if not exist "%ISCC%" set ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe
if not exist "%ISCC%" (
  echo.
  echo The program is ready in dist\Epshit Gaymes Launcher. To also make the installer, install Inno Setup 6
  echo from https://jrsoftware.org/isdl.php and run this again.
  pause
  exit /b 0
)
echo.
echo Building the installer...
"%ISCC%" /Q "installer\windows\EpshitGaymesLauncher.iss" || goto failed
echo.
echo Done! Installer: dist-installer\EpshitGaymesLauncher-Windows-Setup.exe
explorer dist-installer
pause
exit /b 0
:failed
echo.
echo The build failed. Send the text above to Claude.
pause
exit /b 1
