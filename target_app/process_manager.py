from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time

import psutil

from .common.config import LOG_DIR, ROOT, RUNTIME_DIR, SERVICES
from .common.deploylog import append_event

PID_FILE = RUNTIME_DIR / "pids.json"


def _load() -> dict:
    try:
        return json.loads(PID_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save(pids: dict) -> None:
    PID_FILE.write_text(json.dumps(pids, indent=2))


def pid_of(name: str) -> int | None:
    pid = _load().get(name)
    if pid and psutil.pid_exists(pid):
        try:
            cmd = " ".join(psutil.Process(pid).cmdline())
            if f"target_app.services.{name}" in cmd:
                return pid
        except psutil.Error:
            pass
    return None


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def start(name: str, actor: str = "system", wait: bool = True) -> int:
    if (pid := pid_of(name)) is not None:
        return pid
    out = open(LOG_DIR / f"{name}.stdout.log", "ab")
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    p = subprocess.Popen([sys.executable, "-m", f"target_app.services.{name}"], cwd=ROOT,
                         stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kwargs)
    pids = _load()
    pids[name] = p.pid
    _save(pids)
    if actor != "harness":
        append_event("service_started", name, f"{name} started (pid {p.pid})", actor=actor)
    if wait:
        deadline = time.time() + 20
        while time.time() < deadline and not port_open(SERVICES[name]):
            if p.poll() is not None:
                raise RuntimeError(f"{name} exited immediately; see logs/{name}.stdout.log")
            time.sleep(0.3)
    return p.pid


def stop(name: str, actor: str = "system") -> bool:
    pid = pid_of(name)
    if pid is None:
        return False
    proc = psutil.Process(pid)
    family = proc.children(recursive=True) + [proc]
    for p in family:
        try:
            p.terminate()
        except psutil.Error:
            pass
    _, alive = psutil.wait_procs(family, timeout=5)
    for p in alive:
        try:
            p.kill()
        except psutil.Error:
            pass
    pids = _load()
    pids.pop(name, None)
    _save(pids)
    if actor != "harness":
        append_event("service_stopped", name, f"{name} stopped (pid {pid})", actor=actor)
    return True


def restart(name: str, actor: str = "system") -> int:
    stop(name, actor)
    return start(name, actor)


def status() -> dict:
    out = {}
    for name, port in SERVICES.items():
        pid = pid_of(name)
        out[name] = {"running": pid is not None, "pid": pid, "port": port, "port_open": port_open(port)}
    return out
