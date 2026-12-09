"""python -m chaos.cli list | inject S01 | status | reset | clear | remediate restart|rollback <service>"""
import json
import sys

from . import injector, remediation


def main() -> None:
    a = sys.argv[1:] or ["list"]
    cmd = a[0]
    if cmd == "list":
        for s in injector.load_scenarios():
            print(f"{s['id']}  {s['difficulty']:6}  {s['name']:32} {s['summary']}")
    elif cmd == "inject":
        sc = injector.inject(a[1])
        print(f"injected {sc['id']} {sc['name']}  ({sc['difficulty']})")
    elif cmd == "status":
        for r in injector.load_active():
            print(f"{r['role']:10} {r['type']:13} {str(r['service']):9} clears_on={r['clears_on']}")
        if not injector.load_active():
            print("no active faults")
    elif cmd in ("reset", "clear"):
        injector.reset_all()
        print("clean baseline restored")
    elif cmd == "remediate":
        fn = {"restart": remediation.restart_service, "rollback": remediation.rollback}[a[1]]
        print(json.dumps(fn(a[2], actor="engineer"), indent=2))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
