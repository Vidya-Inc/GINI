"""One-click launcher for GINI (Path A: Ollama Modelfile + Memory + Local Docs).

Starts:
  1. Ollama (if installed and not already running on 127.0.0.1:11434)
  2. server/app.py     (http://127.0.0.1:8000, or next free port)
  3. frontend/serve.py (http://127.0.0.1:3000, or next free port)

If Ollama is running with qwen2.5:1.5b installed and gini-1.5b is not yet created,
automatically creates gini-1.5b from llm/Modelfile.instant.
"""
import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent
SERVER_SCRIPT = ROOT / "server" / "app.py"
FRONTEND_SCRIPT = ROOT / "frontend" / "serve.py"
MODELFILE_INSTANT = ROOT / "llm" / "Modelfile.instant"
ENV_FILE = ROOT / "server" / ".env"

OLLAMA_URL = os.environ.get("GINI_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
TARGET_MODEL = os.environ.get("GINI_MODEL", "gini-1.5b").strip()


def load_env_file() -> None:
    if not ENV_FILE.is_file():
        return
    for line in ENV_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def stop_stale_gini_processes() -> None:
    """Stop lingering GINI server/frontend processes from this repo so ports stay fresh."""
    if os.name != "nt":
        return
    root_escaped = str(ROOT).replace("'", "''")
    ps_cmd = (
        f"$r = '{root_escaped}'; "
        "Get-CimInstance Win32_Process -Filter \"Name LIKE 'python%'\" | "
        "Where-Object { $_.ProcessId -ne " + str(os.getpid()) + " -and "
        "$_.CommandLine -and ($_.CommandLine -like \"*$r*server*app.py*\" -or $_.CommandLine -like \"*$r*frontend*serve.py*\") } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_cmd],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    time.sleep(0.3)


def pick_port(host: str, preferred: int) -> int:
    for candidate in [preferred, *range(preferred + 1, preferred + 20)]:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, candidate))
                return candidate
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return s.getsockname()[1]


def find_ollama_exe() -> Optional[str]:
    found = shutil.which("ollama")
    if found:
        return found
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe",
        Path(os.environ.get("ProgramFiles", "")) / "Ollama" / "ollama.exe",
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    return None


def is_ollama_running() -> bool:
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=1.5) as resp:
            return resp.status == 200
    except Exception:
        return False


def ensure_ollama_running(ollama_exe: Optional[str]) -> Optional[subprocess.Popen]:
    if is_ollama_running() or not ollama_exe:
        return None
    print("[launcher] Starting Ollama runtime...")
    proc = subprocess.Popen(
        [ollama_exe, "serve"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.time() + 10.0
    while time.time() < deadline:
        if is_ollama_running():
            break
        time.sleep(0.3)
    return proc


def ensure_instant_modelfile(ollama_exe: Optional[str]) -> None:
    """Create gini-1.5b from llm/Modelfile.instant if Ollama + base model exist."""
    if not MODELFILE_INSTANT.is_file() or not ollama_exe:
        return
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=2.0) as resp:
            models = [m.get("name", "") for m in json.loads(resp.read()).get("models", [])]
    except Exception:
        return

    has_target = any(m == TARGET_MODEL or m.startswith(f"{TARGET_MODEL}:") for m in models)
    has_base = any(m.startswith("qwen2.5:1.5b") for m in models)
    if not has_target and has_base:
        print(f"[launcher] Creating custom Ollama model '{TARGET_MODEL}' from llm/Modelfile.instant...")
        subprocess.run(
            [ollama_exe, "create", TARGET_MODEL, "-f", str(MODELFILE_INSTANT)],
            check=False,
        )


def wait_for_http(url: str, procs: tuple, timeout_s: float = 10.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        for proc in procs:
            if proc.poll() is not None:
                return False
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                if resp.status < 500:
                    return True
        except Exception:
            time.sleep(0.25)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Launch GINI locally.")
    parser.add_argument("--no-browser", action="store_true", help="Do not open the web browser automatically")
    args = parser.parse_args()

    load_env_file()
    stop_stale_gini_processes()

    backend_host = os.environ.get("GINI_HOST", "127.0.0.1")
    preferred_backend_port = int(os.environ.get("GINI_PORT", "8000"))
    backend_port = pick_port(backend_host, preferred_backend_port)

    frontend_host = os.environ.get("GINI_FRONTEND_HOST", "127.0.0.1")
    preferred_frontend_port = int(os.environ.get("GINI_FRONTEND_PORT", "3000"))
    frontend_port = pick_port(frontend_host, preferred_frontend_port)
    frontend_url = f"http://{frontend_host}:{frontend_port}"

    child_env = os.environ.copy()
    child_env["GINI_HOST"] = backend_host
    child_env["GINI_PORT"] = str(backend_port)
    child_env["GINI_FRONTEND_HOST"] = frontend_host
    child_env["GINI_FRONTEND_PORT"] = str(frontend_port)
    child_env["GINI_LLM_URL"] = f"http://{backend_host}:{backend_port}"
    if "GINI_CORS_ORIGINS" not in child_env:
        child_env["GINI_CORS_ORIGINS"] = f"http://127.0.0.1:{frontend_port},http://localhost:{frontend_port}"

    ollama_exe = find_ollama_exe()
    ollama_proc = ensure_ollama_running(ollama_exe)
    ensure_instant_modelfile(ollama_exe)

    server_proc = subprocess.Popen(
        [sys.executable, str(SERVER_SCRIPT)],
        cwd=str(ROOT / "server"),
        env=child_env,
    )
    frontend_proc = subprocess.Popen(
        [sys.executable, str(FRONTEND_SCRIPT)],
        cwd=str(ROOT / "frontend"),
        env=child_env,
    )

    if wait_for_http(frontend_url, (server_proc, frontend_proc)):
        print(f"[launcher] Ready at {frontend_url}")
        if not args.no_browser:
            webbrowser.open(frontend_url)
    else:
        print("[launcher] Failed to start GINI server or frontend.")
        for proc in (frontend_proc, server_proc, ollama_proc):
            if proc is not None and proc.poll() is None:
                proc.terminate()
        return 1

    print("[launcher] Press Ctrl+C to stop GINI.")
    try:
        while server_proc.poll() is None and frontend_proc.poll() is None:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n[launcher] Shutting down...")
    finally:
        for proc in (frontend_proc, server_proc, ollama_proc):
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
