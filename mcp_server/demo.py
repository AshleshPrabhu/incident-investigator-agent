from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from chaos import injector
from target_app.common.config import ROOT

from . import approvals


def show(title: str, text: str) -> None:
    print(f"\n--- {title}  ({len(text)} chars, ~{len(text) // 4} tokens)\n{text}")


async def call(session: ClientSession, name: str, args: dict | None = None) -> str:
    res = await session.call_tool(name, args or {})
    text = "".join(c.text for c in res.content if getattr(c, "text", None))
    return ("[TOOL ERROR] " if res.isError else "") + text


async def main(sid: str, wait: float, fix: bool) -> None:
    sc = injector.get_scenario(sid)
    injector.reset_all()
    traffic = subprocess.Popen([sys.executable, "traffic.py", "--rps", "3"], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(15)
        injector.inject(sid, reset=False)
        print(f"injected {sid} {sc['name']}; waiting {wait:.0f}s for symptoms...")
        time.sleep(wait)
        params = StdioServerParameters(command=sys.executable, args=["-m", "mcp_server.server"], cwd=str(ROOT))
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            tools = await s.list_tools()
            print("tools:", ", ".join(t.name for t in tools.tools))
            show("list_services", await call(s, "list_services"))
            show("get_metrics payments", await call(s, "get_metrics", {"service": "payments"}))
            show("summarize_logs (all)", await call(s, "summarize_logs", {"service": "all"}))
            show("read_deploy_log", await call(s, "read_deploy_log", {"limit": 8}))
            show("read_config orders", await call(s, "read_config", {"service": "orders"}))
            show("tail_logs orders", await call(s, "tail_logs", {"service": "orders", "lines": 8, "min_level": "warning"}))
            show("bad input (service='../../etc')", await call(s, "tail_logs", {"service": "../../etc"}))
            if fix:
                svc = sc["ground_truth"]["root_causes"][0]["service"]
                act = sc["ground_truth"]["correct_fix"][0]["action"]
                tool = "rollback_change" if act == "rollback" else "restart_service"
                show("WRITE without approval", await call(s, tool, {"service": svc, "approval_id": "appr_fake"}))
                wrong = approvals.grant("restart_service", "api")
                show("WRITE with approval for a different action/service", await call(s, tool, {"service": svc, "approval_id": wrong}))
                good = approvals.grant(tool, svc, approved_by="demo-human")
                show("WRITE with valid approval", await call(s, tool, {"service": svc, "approval_id": good}))
                show("WRITE re-using the same approval", await call(s, tool, {"service": svc, "approval_id": good}))
                time.sleep(25)
                show("get_metrics after fix", await call(s, "get_metrics", {"service": "orders"}))
    finally:
        traffic.terminate()
        injector.reset_all()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario")
    ap.add_argument("--wait", type=float, default=25)
    ap.add_argument("--fix", action="store_true")
    a = ap.parse_args()
    asyncio.run(main(a.scenario, a.wait, a.fix))
