import os, shutil, subprocess
from pathlib import Path

def tool(name):
    exe = name + (".exe" if os.name == "nt" else "")
    base = os.environ.get("HACKRF_TOOLS_DIR", "")
    path = str(Path(base) / exe) if base else shutil.which(exe)
    if not path or not Path(path).is_file():
        raise FileNotFoundError(f"{exe} not found. Install HackRF host tools and add them to PATH.")
    return path

def device_info():
    p = subprocess.run([tool("hackrf_info")], capture_output=True, text=True, timeout=5,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    text = (p.stdout or "") + (p.stderr or "")
    return p.returncode == 0 and ("Found HackRF" in text or "Serial number" in text), text.strip()

def sweep(low_mhz, high_mhz, bin_hz):
    return subprocess.Popen([tool("hackrf_sweep"), "-f", f"{int(low_mhz)}:{int(high_mhz)}",
                             "-w", str(bin_hz)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, bufsize=1,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

def record(center_hz, rate, seconds, path, lna, vga):
    return subprocess.Popen([tool("hackrf_transfer"), "-r", str(path), "-f", str(center_hz),
                             "-s", str(rate), "-l", str(lna), "-g", str(vga),
                             "-n", str(int(rate * seconds))], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

def transmit(center_hz, rate, path, gain):
    return subprocess.Popen([tool("hackrf_transfer"), "-t", str(path), "-f", str(center_hz),
                             "-s", str(rate), "-x", str(gain)], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
