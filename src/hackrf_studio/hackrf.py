import os
import shutil
import subprocess
import sys
from pathlib import Path


def _tool_candidates(name):
    exe = name + (".exe" if os.name == "nt" else "")
    app_dir = Path(sys.executable).resolve().parent
    project_dir = Path(__file__).resolve().parents[2]
    candidates = [
        app_dir / "tools" / exe,       # bundled with the installed application
        project_dir / "tools" / exe,   # local development build
    ]
    configured = os.environ.get("HACKRF_TOOLS_DIR", "").strip()
    if configured:
        candidates.append(Path(configured) / exe)
    candidates.extend([
        app_dir / exe,
        app_dir.parent / "tools" / exe,
        Path(r"C:\\Program Files\\HackRF\\bin") / exe,
        Path(r"C:\\Program Files\\Great Scott Gadgets\\HackRF\\bin") / exe,
        Path(r"C:\\Program Files (x86)\\HackRF\\bin") / exe,
    ])
    found = shutil.which(exe)
    if found:
        candidates.append(Path(found))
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
            f"{name}.exe не найден. Для спектра и записи нужны HackRF host tools "
            "(hackrf_sweep.exe и hackrf_transfer.exe). Укажите их папку в HACKRF_TOOLS_DIR."
        )
    return found


def usb_device_status():
    """Find the present Windows PnP device named HackRF One. No hackrf_info call."""
    if os.name != "nt":
        return None, "USB PnP detection is available on Windows only."
    ps = shutil.which("powershell.exe") or shutil.which("pwsh.exe")
    if not ps:
        return None, "PowerShell не найден — невозможно запросить USB PnP."
    command = (
        "Get-PnpDevice -PresentOnly | Where-Object { "
        "$_.FriendlyName -like '*HackRF One*' -or $_.Name -like '*HackRF One*' "
        "-or $_.InstanceId -match 'VID_1D50&PID_6089' "
        "} | ForEach-Object { "
        "$n = if ($_.FriendlyName) {$_.FriendlyName} else {$_.Name}; "
        "$n + ' [' + $_.Status + ']' }"
    )
    try:
        p = subprocess.run(
            [ps, "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True, text=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
        lines = [s.strip() for s in (p.stdout or "").splitlines() if s.strip()]
        if lines:
            return True, "; ".join(lines)
        return False, "HackRF One не найден среди подключённых USB/PnP-устройств."
    except Exception as exc:
        return None, f"Ошибка запроса USB PnP: {exc}"


def device_info():
    """Connection state is Windows USB enumeration only, independent of host tools."""
    found, detail = usb_device_status()
    missing = [n for n in ("hackrf_sweep", "hackrf_transfer")
               if next(_tool_candidates(n), None) is None]
    if found:
        tools_state = ("Не найдены: " + ", ".join(n + ".exe" for n in missing)
                       if missing else "HackRF host tools найдены.")
        return True, f"USB: {detail}. {tools_state}"
    return False, detail


def sweep(low_mhz, high_mhz, bin_hz):
    return subprocess.Popen(
        [tool("hackrf_sweep"), "-f", f"{int(low_mhz)}:{int(high_mhz)}", "-w", str(int(bin_hz))],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
    )


def record(center_hz, rate, seconds, path, lna, vga):
    return subprocess.Popen(
        [tool("hackrf_transfer"), "-r", str(path), "-f", str(center_hz), "-s", str(rate),
         "-l", str(lna), "-g", str(vga), "-n", str(int(rate * seconds))],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
    )


def transmit(center_hz, rate, path, gain):
    return subprocess.Popen(
        [tool("hackrf_transfer"), "-t", str(path), "-f", str(center_hz), "-s", str(rate),
         "-x", str(gain)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
    )


def record_stream(center_hz, rate, path, lna, vga):
    """Start an unbounded HackRF IQ capture; caller terminates the process."""
    return subprocess.Popen(
        [tool("hackrf_transfer"), "-r", str(path), "-f", str(center_hz), "-s", str(rate),
         "-l", str(lna), "-g", str(vga)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
    )
