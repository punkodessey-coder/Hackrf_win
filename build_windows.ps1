$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

Write-Host "== Install Python build dependencies =="
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller

Write-Host "== Prepare vcpkg dependencies for official HackRF host tools =="
$vcpkg = "C:\vcpkg"
if (-not (Test-Path "$vcpkg\scripts\buildsystems\vcpkg.cmake")) {
    if (Test-Path $vcpkg) { Remove-Item $vcpkg -Recurse -Force }
    git clone https://github.com/microsoft/vcpkg.git $vcpkg
    & "$vcpkg\bootstrap-vcpkg.bat" -disableMetrics
}
& "$vcpkg\vcpkg.exe" install libusb:x64-windows fftw3:x64-windows pthreads:x64-windows pkgconf:x64-windows
if ($LASTEXITCODE -ne 0) { throw "vcpkg dependency installation failed." }

Write-Host "== Fetch and build official Great Scott Gadgets HackRF host software =="
$hackrfSource = Join-Path $PWD ".build\hackrf"
if (Test-Path $hackrfSource) { Remove-Item $hackrfSource -Recurse -Force }
git clone --depth 1 --branch v2026.01.3 https://github.com/greatscottgadgets/hackrf.git $hackrfSource
if ($LASTEXITCODE -ne 0) { throw "Could not clone official HackRF source." }

$env:PKG_CONFIG = "$vcpkg\installed\x64-windows\tools\pkgconf\pkgconf.exe"
$env:PKG_CONFIG_PATH = "$vcpkg\installed\x64-windows\lib\pkgconfig"
$toolchain = "$vcpkg\scripts\buildsystems\vcpkg.cmake"
cmake -S "$hackrfSource\host" -B "$hackrfSource\host\build" -A x64 -DCMAKE_TOOLCHAIN_FILE="$toolchain" -DVCPKG_TARGET_TRIPLET=x64-windows -DCMAKE_BUILD_TYPE=Release
if ($LASTEXITCODE -ne 0) { throw "HackRF CMake configuration failed." }
cmake --build "$hackrfSource\host\build" --config Release --parallel
if ($LASTEXITCODE -ne 0) { throw "Official HackRF host tools build failed." }

$toolsDir = Join-Path $PWD "dist\HackRF-Spectrum-Studio\tools"
New-Item -ItemType Directory -Force -Path $toolsDir | Out-Null
foreach ($toolName in @("hackrf_sweep.exe", "hackrf_transfer.exe")) {
    $found = Get-ChildItem "$hackrfSource\host\build" -Filter $toolName -Recurse -File | Select-Object -First 1
    if (-not $found) { throw "Build output missing $toolName." }
    Copy-Item $found.FullName (Join-Path $toolsDir $toolName) -Force
}

Write-Host "== Bundle all runtime DLL dependencies alongside the HackRF tools =="
$dllRoots = @(
    "$hackrfSource\host\build",
    "$vcpkg\installed\x64-windows\bin"
)
foreach ($root in $dllRoots) {
    if (Test-Path $root) {
        Get-ChildItem $root -Filter "*.dll" -Recurse -File | ForEach-Object {
            Copy-Item $_.FullName (Join-Path $toolsDir $_.Name) -Force
        }
    }
}
$hackrfDll = Get-ChildItem $hackrfSource\host\build -Filter "hackrf.dll" -Recurse -File | Select-Object -First 1
if (-not $hackrfDll) { throw "libhackrf DLL was not produced by the official build." }
Copy-Item $hackrfDll.FullName (Join-Path $toolsDir "hackrf.dll") -Force

Write-Host "== Package the desktop application =="
pyinstaller --noconfirm --clean --windowed --name HackRF-Spectrum-Studio --paths src launcher.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }

# PyInstaller creates the application directory. Copy the native HackRF runtime into it.
$packagedTools = Join-Path $PWD "dist\HackRF-Spectrum-Studio\tools"
New-Item -ItemType Directory -Force -Path $packagedTools | Out-Null
Copy-Item "$toolsDir\*" $packagedTools -Force

if (-not (Get-Command ISCC.exe -ErrorAction SilentlyContinue)) {
    throw "Install Inno Setup 6 first."
}
& ISCC.exe installer/HackRF-Spectrum-Studio.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed." }

Write-Host "== Build complete =="
Get-Item "dist\HackRF-Spectrum-Studio-Setup.exe" | Format-List FullName,Length
