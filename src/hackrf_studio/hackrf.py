import os
import shutil
import subprocess
import sys
from pathlib import Path


def _tool_candidates(name):
    exe = name + (".exe" if os.name == "nt" else "")
    candidates = []
    configured = os.environ.get("HACKRF_TOOLS_DIR", "").strip()
    if configured:
        candidates.append(Path(configured) / exe)
    app_dir = Path(sys.executable).resolve().parent
    candidates.extend([
        app_dir / "tools" / exe,
        app_dir / exe,
        app_dir.parent / "tools" / exe,
        Path(r"C:\Program Files\HackRF\bin") / exe,
        Path(r"C:\Program Files\Great Scott Gadgets\HackRF\bin") / exe,
        Path(r"C:\Program Files (x86)\HackRF\bin") / exe,
    ])
    found = shutil.which(exe)
    if found:
        candidates.insert(0, Path(found))
    seen = set()
    for candidate in candidates:
        key = str(candidate).lower()
        if key not in seen and candidate.is_file():
            seen.add(key)
            yield str(candidate)


def tool(name):
    found = next(_tool_candidates(name), None)
    if not found:
        raise FileNotFoundError(
            f"{name}.exe не найден. Установите HackRF Tools или укажите папку "
            "с hackrf_info.exe, hackrf_sweep.exe и hackrf_transfer.exe "
            "в переменной HACKRF_TOOLS_DIR."
        )
    return found


def usb_device_status():
    """Detect HackRF USB identity independently from the host command-line tools."""
    if os.name != "nt":
        return None, "USB PnP detection is available on Windows."
    ps = shutil.which("powershell.exe") or shutil.which("pwsh.exe")
    if not ps:
        return None, "PowerShell not found; USB identity could not be queried."
    command = (
        "Get-PnpDevice -PresentOnly | Where-Object { "
        "$_.InstanceId -match 'VID_1D50&PID_6089|VID_1D50&PID_604B' "
        "} | ForEach-Object { $_.FriendlyName + ' [' + $_.Status + ']' }"
    )
    try:
        p = subprocess.run(
            [ps, "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True, text=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
        lines = [line.strip() for line in (p.stdout or "").splitlines() if line.strip()]
        if lines:
            return True, "; ".join(lines)
        return False, "HackRF USB VID/PID was not found in present Windows devices."
    except Exception as exc:
        return None, f"USB query failed: {exc}"


def device_info():
    usb_found, usb_detail = usb_device_status()
    try:
        info_exe = tool("hackrf_info")
    except FileNotFoundError as exc:
        return bool(usb_found), (
            ("USB: " + usb_detail + ". ") if usb_detail else ""
        ) + str(exc)

    try:
        p = subprocess.run(
            [info_exe], capture_output=True, text=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
        output = ((p.stdout or "") + "\n" + (p.stderr or "")).strip()
        cli_found = p.returncode == 0 and (
            "Found HackRF" in output or "Serial number" in output
        )
        if cli_found:
            return True, "HackRF Tools: connected. " + output
        return bool(usb_found), (
            ("USB: " + usb_detail + ". ") if usb_detail else ""
        ) + "hackrf_info не смог открыть устройство (код "
        + str(p.returncode) + "). " + output
    except Exception as exc:
        return bool(usb_found), (
            ("USB: " + usb_detail + ". ") if usb_detail else ""
        ) + "hackrf_info error: " + str(exc)


def sweep(low_mhz, high_mhz, bin_hz):
    return subprocess.Popen(
        [tool("hackrf_sweep"), "-f", f"{int(low_mhz)}:{int(high_mhz)}",
         "-w", str(int(bin_hz))],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
    )


def record(center_hz, rate, seconds, path, lna, vga):
    return subprocess.Popen(
        [tool("hackrf_transfer"), "-r", str(path), "-f", str(center_hz),
         "-s", str(rate), "-l", str(lna), "-g", str(vga),
         "-n", str(int(rate * seconds))],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
    )


def transmit(center_hz, rate, path, gain):
    return subprocess.Popen(
        [tool("hackrf_transfer"), "-t", str(path), "-f", str(center_hz),
         "-s", str(rate), "-x", str(gain)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
    )
