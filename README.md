# HackRF Spectrum Studio

Windows 11 desktop application for HackRF One with Mayhem firmware in standard USB mode.

## Features
- USB connection is detected directly from the Windows PnP device named **HackRF One** (or USB VID/PID). No hackrf_info dependency.
- Bundled official HackRF sweep/transfer executables and their runtime DLLs; no separate HackRF Tools installation or PATH configuration.
- Spectrum is started only when requested and clipped to the selected start/end frequency range. Frequency axis is in MHz; mouse-wheel zooms the spectrum horizontally with adaptive tick spacing.
- Power is shown in relative dB with the estimated noise floor normalized to 0 dB. The trace is filled, with adaptive vertical scaling; **Ctrl + left-drag** changes the amplitude scale.
- Select a recording band live by holding **Shift** and dragging with the left mouse button; starting a new Shift-drag clears the previous selection. The accumulation window is configurable.
- A built-in test source simulates a live spectrum with pulsed signals near 1900, 2400 and 5800 MHz and a continuous carrier near 3500 MHz. It does not use or transmit RF hardware.
- Record the selected band to interleaved signed 8-bit IQ BIN/PCM or stereo I/Q WAV.
- Analyze a selected band as a continuous stream of fixed-duration IQ buffers (default 10 ms): each buffer appears in a selectable table and opens five time-domain plots for amplitude, pulse duration, pulse repetition interval, instantaneous in-band frequency, and intra-pulse phase. Each plot supports point or stem rendering and independent zoom; sessions can be saved and reopened.
- Separate transmitter window with frequency, sample rate, TX gain and explicit safety confirmation.
- Radar window with a configurable pulse-echo simulator and an experimental single-HackRF sequential TX→RX mode. The radio mode transmits a short IQ burst, waits for the TX process to finish, then starts a finite RX capture; it plots the received envelope and provides a provisional threshold-based range estimate with user-entered TX→RX dead-time compensation. This is not hardware-timestamped radar ranging: OS/USB/process latency and RF front-end recovery must be calibrated externally, and close-range echoes may be missed.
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
HackRF One is half-duplex. The radar's one-device mode is sequential TX then RX, never simultaneous. The current host-tool implementation starts RX only after the TX process exits; it does not provide deterministic pulse timing or a hardware timestamp. Treat radio-mode range values as experimental until calibrated on an attenuated, shielded cable setup. A sweep is a sequence of tuned slices, not a simultaneous 1–6000 MHz capture. Continuous IQ recording is centered on the selected interval and its full width must fit inside the instantaneous sample rate (up to 20 MS/s; practical usable bandwidth is lower). BIN/PCM contain interleaved signed 8-bit I/Q samples. WAV is stereo I/Q, not audible audio. Transmit only where authorized, preferably into a dummy load or shielded test enclosure. This software is not for jamming or interference.
