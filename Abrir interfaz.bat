@echo off
cd /d "%~dp0"
net session >nul 2>&1 || (powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs" & exit /b)
where python >nul 2>&1 || (echo No encuentro Python. Instala Python 3.11 o 3.12 desde https://www.python.org/downloads/ y marca "Add python.exe to PATH". & pause & exit /b)
python -c "import customtkinter, PIL, qrcode, mss, cv2, numpy, pydirectinput, keyboard, rapidocr_onnxruntime" 2>nul || python -m pip install -r requirements.txt
python gui.py
if errorlevel 1 pause
