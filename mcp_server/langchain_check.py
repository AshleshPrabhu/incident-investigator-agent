import asyncio
import sys

from langchain_mcp_adapters.client import MultiServerMCPClient

from target_app.common.config import ROOT


async def main() -> None:
    client = MultiServerMCPClient({
        "incident": {"transport": "stdio", "command": sys.executable, "args": ["-m", "mcp_server.server"], "cwd": str(ROOT)}
    })
    tools = await client.get_tools()
    print(f"loaded {len(tools)} LangChain tools:")
    for t in tools:
        print(f"  {t.name:16} args={list(t.args)}")
    by_name = {t.name: t for t in tools}
    print("\nlist_services ->", str(await by_name["list_services"].ainvoke({}))[:160], "...")
    print("\nrestart_service without approval ->", await by_name["restart_service"].ainvoke({"service": "payments", "approval_id": "none"}))


if __name__ == "__main__":
    asyncio.run(main())
