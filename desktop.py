"""Native Windows desktop launcher for Poker Advisor (FastAPI + uvicorn + pywebview).

Designed to run windowless via `.venv\\Scripts\\pythonw.exe desktop.py` with zero
console windows, automatic free-port selection (preferring 8000), and clean exit.
"""

from __future__ import annotations

import os
from pathlib import Path
import socket
import sys
import threading
import time
import urllib.error
import urllib.request

# Ensure project root is on sys.path and active regardless of launch directory.
PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)

# Under pythonw.exe on Windows, sys.stdout and sys.stderr are None.
# Redirecting them to os.devnull prevents crashes in uvicorn/logging/pywebview.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

import uvicorn  # noqa: E402
import webview  # noqa: E402

from app import (  # noqa: E402
    app as fastapi_app,
    register_desktop_window_controller,
    unregister_desktop_window_controller,
)

HOST = "127.0.0.1"
PREFERRED_PORT = 8000
WINDOW_TITLE = "Poker Advisor — TAG NLHE"
WINDOW_WIDTH = 1150
WINDOW_HEIGHT = 820
SERVER_START_TIMEOUT_S = 10.0


def find_free_port(host: str = HOST, preferred_port: int = PREFERRED_PORT) -> int:
    """Return `preferred_port` if free on `host`, otherwise an OS-assigned free port."""
    if _is_port_available(host, preferred_port):
        return preferred_port

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def _is_port_available(host: str, port: int) -> bool:
    """Check that nothing is listening on (host, port) and that binding succeeds."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.15)
        if probe.connect_ex((host, port)) == 0:
            return False

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


def start_backend_server(host: str, port: int) -> tuple[uvicorn.Server, threading.Thread]:
    """Run FastAPI (`app:app`) with uvicorn inside a daemon background thread."""
    config = uvicorn.Config(
        app=fastapi_app,
        host=host,
        port=port,
        log_config=None,
        access_log=False,
        lifespan="on",
    )
    server = uvicorn.Server(config)
    # Signal handlers cannot be installed from non-main threads.
    server.install_signal_handlers = lambda: None  # type: ignore[method-assign]

    thread = threading.Thread(
        target=server.run,
        name="poker-advisor-uvicorn",
        daemon=True,
    )
    thread.start()
    return server, thread


def wait_for_server(
    host: str,
    port: int,
    server_thread: threading.Thread,
    timeout: float = SERVER_START_TIMEOUT_S,
) -> bool:
    """Poll the local /api/health endpoint until the server responds HTTP 200."""
    health_url = f"http://{host}:{port}/api/health"
    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:
        if not server_thread.is_alive():
            return False
        try:
            with urllib.request.urlopen(health_url, timeout=0.5) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        time.sleep(0.05)
    return False


def shutdown_server(server: uvicorn.Server, server_thread: threading.Thread) -> None:
    """Signal uvicorn to stop and wait briefly for clean socket release."""
    server.should_exit = True
    if server_thread.is_alive():
        server_thread.join(timeout=2.5)


def _apply_window_on_top(window: webview.Window, on_top: bool) -> bool:
    """Thread-safe Always-on-Top toggle for Windows pywebview (WinForms/Edge WebView2)."""
    desired = bool(on_top)
    if sys.platform == "win32":
        try:
            from System import Action  # type: ignore[import-untyped]
            from webview.platforms import winforms as wf  # type: ignore[import-untyped]

            inst = wf.BrowserView.instances.get(window.uid)
            if inst is not None:
                def _toggle() -> None:
                    inst.TopMost = desired

                if getattr(inst, "InvokeRequired", False):
                    inst.Invoke(Action(_toggle))
                else:
                    _toggle()
                setattr(window, "_Window__on_top", desired)
                return desired
        except Exception:
            pass
    window.on_top = desired
    return bool(window.on_top)


def main() -> None:
    port = find_free_port(HOST, PREFERRED_PORT)
    server, server_thread = start_backend_server(HOST, port)

    if not wait_for_server(HOST, port, server_thread):
        shutdown_server(server, server_thread)
        raise RuntimeError(f"El servidor FastAPI no respondió a tiempo en http://{HOST}:{port}.")

    url = f"http://{HOST}:{port}"
    window = webview.create_window(
        title=WINDOW_TITLE,
        url=url,
        width=WINDOW_WIDTH,
        height=WINDOW_HEIGHT,
        min_size=(860, 620),
        resizable=True,
        background_color="#0b111b",
    )

    on_top_state = {"value": False}
    on_top_lock = threading.Lock()

    def _get_on_top() -> bool:
        with on_top_lock:
            return on_top_state["value"]

    def _set_on_top(val: bool) -> bool:
        with on_top_lock:
            applied = _apply_window_on_top(window, val)
            on_top_state["value"] = applied
            return applied

    register_desktop_window_controller(_get_on_top, _set_on_top)

    def _on_closed() -> None:
        unregister_desktop_window_controller()
        server.should_exit = True

    window.events.closed += _on_closed

    try:
        webview.start(debug=False)
    finally:
        unregister_desktop_window_controller()
        shutdown_server(server, server_thread)
        # Ensure clean full termination with zero lingering pythonw/WebView2 threads.
        os._exit(0)


if __name__ == "__main__":
    main()
