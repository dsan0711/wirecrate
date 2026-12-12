@echo off
setlocal
cd /d "%~dp0"
echo === Wirecrate build ===
py -m pip install --upgrade pyinstaller || goto :error
py -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name Wirecrate ^
  --icon wirecrate.ico ^
  --version-file version_info.txt ^
  wirecrate.py || goto :error
echo.
echo Fertig: %~dp0dist\Wirecrate.exe
echo (Die Einstellungen landen als wirecrate.json neben der EXE.)
pause
exit /b 0
:error
echo Build fehlgeschlagen.
pause
exit /b 1
