"""Bootstrap the local website and open it in a browser."""
from pathlib import Path
import os
import subprocess
import sys
import threading
import time
import urllib.request
import venv
import webbrowser

ROOT = Path(__file__).resolve().parent
ENV = ROOT / ".venv"
PYTHON = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def open_when_ready(process, url):
    for _ in range(80):
        if process.poll() is not None:
            return
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                if response.status == 200:
                    webbrowser.open(url)
                    return
        except OSError:
            time.sleep(0.25)


if __name__ == "__main__":
    os.chdir(ROOT)
    # Finder-launched terminals may omit Homebrew or nvm from their PATH.
    runtime_paths = ["/opt/homebrew/bin", "/usr/local/bin"]
    nvm_root = Path.home() / ".nvm" / "versions" / "node"
    if nvm_root.is_dir():
        runtime_paths.extend(str(path) for path in sorted(nvm_root.glob("*/bin"), reverse=True))
    os.environ["PATH"] = os.pathsep.join(runtime_paths + [os.environ.get("PATH", "")])
    if sys.version_info < (3, 11):
        raise SystemExit("Install Python 3.11 or newer first.")
    if not PYTHON.exists():
        print("Creating a Python environment in the project folder…", flush=True)
        venv.create(ENV, with_pip=True)
    check = subprocess.run([str(PYTHON), "-c", "import fastapi, uvicorn, yt_dlp, downstream"], capture_output=True)
    if check.returncode:
        subprocess.run([str(PYTHON), "-m", "pip", "install", "-e", "."], check=True)
    url = f"http://127.0.0.1:{os.getenv('PORT', '8765')}"
    print(f"\nDownstream: {url}\nKeep this window open. Press Control-C to stop.\n", flush=True)
    process = subprocess.Popen([str(PYTHON), "-m", "downstream"], cwd=ROOT)
    threading.Thread(target=open_when_ready, args=(process, url), daemon=True).start()
    try:
        raise SystemExit(process.wait())
    except KeyboardInterrupt:
        process.terminate()
        process.wait(timeout=15)

