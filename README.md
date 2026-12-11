# HackRF Spectrum Studio

Windows 11 desktop app for HackRF One / Mayhem USB mode.

## Features
- Live USB device status using hackrf_info.
- Spectrum sweep from 1 MHz to 6 GHz using hackrf_sweep and a stitched display.
- Drag-select a band and right-click **Record selected band**.
- IQ recording to BIN, PCM or stereo I/Q WAV.
- Separate Signal Transmitter window with frequency, sample rate, TX gain and explicit safety confirmation.
- Windows x64 installer built by GitHub Actions manually or on a v* tag (not on every commit).

## Requirements
Install Great Scott Gadgets HackRF host tools (hackrf_info, hackrf_sweep, hackrf_transfer) and WinUSB driver. Add tools to PATH or set HACKRF_TOOLS_DIR. Mayhem firmware is supported when the device enumerates through the standard HackRF USB interface.

## Build
Install Python 3.11 x64 and Inno Setup 6, then run:
powershell -ExecutionPolicy Bypass -File .\build_windows.ps1

The installer is produced at dist/HackRF-Spectrum-Studio-Setup.exe.

## RF limitations and safety
HackRF One is half-duplex. A sweep is a sequence of tuned slices, not a simultaneous 6 GHz capture. Continuous IQ recording is centered on the selected interval and its full width must fit inside the instantaneous sample rate (up to 20 MS/s; practical usable bandwidth is lower). BIN/PCM contain interleaved signed 8-bit I/Q samples. WAV is stereo I/Q, not audible audio. Transmit only where authorized, preferably into a dummy load or shielded test enclosure. This software is not for jamming or interference.
