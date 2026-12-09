"""python manage.py start|stop|restart|status [service]  |  reset-faults"""
import sys

from target_app import process_manager as pm
from target_app.common.config import SERVICES

ORDER = ["payments", "orders", "worker", "api"]  

def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "reset-faults":
        from target_app.common.config import DEFAULT_FAULTS, _faults
        _faults.write(DEFAULT_FAULTS)
        print("faults cleared")
        return
    names = [sys.argv[2]] if len(sys.argv) > 2 else ORDER
    for n in names:
        if n not in SERVICES:
            sys.exit(f"unknown service {n!r}; choose from {list(SERVICES)}")
    if cmd == "start":
        for n in names:
            print(f"{n}: started pid {pm.start(n, actor='engineer')}")
    elif cmd == "stop":
        for n in reversed(names):
            print(f"{n}: {'stopped' if pm.stop(n, actor='engineer') else 'was not running'}")
    elif cmd == "restart":
        for n in names:
            print(f"{n}: restarted pid {pm.restart(n, actor='engineer')}")
    else:
        for n, s in pm.status().items():
            print(f"{n:9} running={s['running']!s:5} pid={s['pid']} port={s['port']} listening={s['port_open']}")


if __name__ == "__main__":
    main()
