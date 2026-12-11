# HackRF Spectrum Studio

Windows 11 desktop application for HackRF One with Mayhem firmware in standard USB mode.

## Features
- Independent USB PnP detection for HackRF (Windows VID 1D50, supported product IDs) and separate HackRF Tools readiness status.
- Automatic search for HackRF host tools in PATH, HACKRF_TOOLS_DIR, application tools folder, and common installation folders.
- Spectrum is started only when requested. Set the start/end frequency in MHz and bin width in Hz before pressing **Получить спектр**; press again to stop.
- Select a recording band directly on the spectrum by holding **Shift** and dragging with the left mouse button.
- Record the selected band to interleaved signed 8-bit IQ BIN/PCM or stereo I/Q WAV.
- Separate transmitter window with frequency, sample rate, TX gain and explicit safety confirmation.
- Windows x64 installer built by GitHub Actions manually or on a v* tag (not on every commit).

## HackRF Tools and USB driver
Install the official Great Scott Gadgets HackRF host tools (the package must contain `hackrf_info.exe`, `hackrf_sweep.exe`, and `hackrf_transfer.exe`). The application searches PATH, `HACKRF_TOOLS_DIR`, its own `tools` subfolder, and common Program Files locations.

If the USB device is detected but HackRF Tools are missing, the status now says so explicitly. Set the Windows environment variable `HACKRF_TOOLS_DIR` to the directory containing the three EXE files, then restart the application. The HackRF must use a compatible WinUSB driver and enumerate as a standard HackRF USB device. Mayhem firmware does not change the standard HackRF host protocol when in normal USB mode.

## Build
Install Python 3.11 x64 and Inno Setup 6, then run:
```powershell
powershell -ExecutionPolicy Bypass -File .\build_windows.ps1
```
The installer is produced at `dist/HackRF-Spectrum-Studio-Setup.exe`.

## RF limitations and safety
HackRF One is half-duplex. A sweep is a sequence of tuned slices, not a simultaneous 1–6000 MHz capture. Continuous IQ recording is centered on the selected interval and its full width must fit inside the instantaneous sample rate (up to 20 MS/s; practical usable bandwidth is lower). BIN/PCM contain interleaved signed 8-bit I/Q samples. WAV is stereo I/Q, not audible audio. Transmit only where authorized, preferably into a dummy load or shielded test enclosure. This software is not for jamming or interference.
