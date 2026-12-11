$ErrorActionPreference = "Stop"
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller
pyinstaller --noconfirm --clean --windowed --name HackRF-Spectrum-Studio --paths src launcher.py
if (-not (Get-Command ISCC.exe -ErrorAction SilentlyContinue)) { throw "Install Inno Setup 6 first." }
& ISCC.exe installer/HackRF-Spectrum-Studio.iss
