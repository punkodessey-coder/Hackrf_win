# HackRF Spectrum Studio

Windows 11 desktop application for HackRF One with Mayhem firmware in standard USB mode.

## Features
- USB connection is detected directly from the Windows PnP device named **HackRF One** (or USB VID/PID). No hackrf_info dependency.
- Bundled official HackRF sweep/transfer executables and their runtime DLLs; no separate HackRF Tools installation or PATH configuration.
- Spectrum is started only when requested. Set the start/end frequency in MHz and bin width in Hz before pressing **Получить спектр**; press again to stop.
- Select a recording band directly on the spectrum by holding **Shift** and dragging with the left mouse button.
- Record the selected band to interleaved signed 8-bit IQ BIN/PCM or stereo I/Q WAV.
- Separate transmitter window with frequency, sample rate, TX gain and explicit safety confirmation.
- Windows x64 installer built by GitHub Actions manually or on a v* tag (not on every commit).

## Bundled runtime and USB driver
The Windows installer builds and bundles the official Great Scott Gadgets HackRF host components (`hackrf_sweep.exe`, `hackrf_transfer.exe`, `libhackrf`, and required runtime DLLs) into the application. The app searches this private bundled folder first and launches the tools internally. You do not need to install HackRF Tools separately or add anything to PATH. The only machine-level prerequisite is a compatible USB driver for HackRF.

If HackRF One is visible in Windows USB devices, the app reports it as connected. The application does not call `hackrf_info.exe`. The bundled sweep and transfer programs are launched privately from the application's own `tools` folder. The HackRF must use a compatible WinUSB driver and enumerate as a standard HackRF USB device. Mayhem firmware does not change the standard HackRF host protocol when in normal USB mode.

## Build
Install Python 3.11 x64, Visual Studio C++ Build Tools, CMake, Git, and Inno Setup 6, then run:
```powershell
powershell -ExecutionPolicy Bypass -File .\build_windows.ps1
```
The installer is produced at `dist/HackRF-Spectrum-Studio-Setup.exe`.

## RF limitations and safety
HackRF One is half-duplex. A sweep is a sequence of tuned slices, not a simultaneous 1–6000 MHz capture. Continuous IQ recording is centered on the selected interval and its full width must fit inside the instantaneous sample rate (up to 20 MS/s; practical usable bandwidth is lower). BIN/PCM contain interleaved signed 8-bit I/Q samples. WAV is stereo I/Q, not audible audio. Transmit only where authorized, preferably into a dummy load or shielded test enclosure. This software is not for jamming or interference.
