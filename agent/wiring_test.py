import os

os.environ.setdefault("GROQ_API_KEY", "dummy") 

import json

import groq
import httpx
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, ToolMessage

import agent.baseline_backend as b
from agent.run_baseline import partial_state, run_incident
from chaos import injector


class ScriptedLLM:
    """Returns scripted messages; an Exception item is raised (to simulate Groq errors)."""

    def __init__(self, items):
        self.items = list(items)

    async def ainvoke(self, _messages):
        item = self.items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def groq_429(text, retry_after="0.1"):
    req = httpx.Request("POST", "https://api.groq.com/x")
    return groq.RateLimitError(text, response=httpx.Response(429, request=req, headers={"retry-after": retry_after}), body=None)


def scripted_llm(steps):
    return GenericFakeChatModel(messages=iter(steps))


def call(name, **args):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call_{name}_{len(args)}"}])


class FakeReport:
    async def ainvoke(self, _messages):
        return b.IncidentReport(
            root_causes=[b.RootCause(service="payments", category="crash", evidence="port closed")],
            summary="payments was down", actions_taken=["restarted payments"],
            resolved=True, escalate_to_human=False)


def tool_results(state):
    return [(m.name, str(m.content)) for m in state["messages"] if isinstance(m, ToolMessage)]


async def main():
    b.throttle.tpm = 0
    b.report_llm = FakeReport()
    final_text = "Root cause: payments process crashed. I restarted it with approval and verified recovery. " * 2

    # ---- Test 1: human APPROVES ----
    injector.inject("S02")  # payments crash
    b.llm_with_tools = scripted_llm([
        call("list_services"),
        call("get_metrics", service="payments"),
        call("restart_service", service="payments", reason="payments process is not running"),
        AIMessage(content=final_text),
    ])
    asked = []

    def approve(payload):
        asked.append(payload)
        return "yes"

    state = await run_incident("ALERT test", approve)
    results = tool_results(state)
    print("TEST 1 (approve)")
    print("  human was asked exactly once:", len(asked) == 1, "->", asked[0]["instruction"])
    restart_result = json.loads(dict(results)["restart_service"])
    print("  restart executed:", restart_result["executed"] is True)
    print("  payments fault cleared in harness:", injector.active_root_causes() == [])
    print("  report produced:", state["report"]["root_causes"][0]["category"] == "crash")
    print("  tool calls counted:", state["tool_calls_used"] == 3)

    # ---- Test 2: human DECLINES ----
    injector.inject("S02")
    b.llm_with_tools = scripted_llm([
        call("restart_service", service="payments", reason="try restart"),
        AIMessage(content="The human declined, so I recommend escalating this to the on-call engineer. " * 2),
    ])
    state = await run_incident("ALERT test", lambda p: "no")
    declined = json.loads(dict(tool_results(state))["restart_service"])
    print("\nTEST 2 (decline)")
    print("  restart NOT executed:", declined["executed"] is False, "|", declined["result"])
    print("  fault still active:", len(injector.active_root_causes()) == 1)

    # ---- Test 3: bad service name never reaches the human ----
    injector.inject("S02")
    b.llm_with_tools = scripted_llm([
        call("restart_service", service="database", reason="x"),
        AIMessage(content="Nothing more I can do here without a valid service name. " * 3),
    ])
    asked.clear()
    state = await run_incident("ALERT test", approve)
    print("\nTEST 3 (invalid service)")
    print("  human NOT bothered:", asked == [])
    print("  agent told:", dict(tool_results(state))["restart_service"][:70])

    # ---- Test 4: tool budget stops a looping agent ----
    injector.inject("S01")
    b.MAX_TOOL_CALLS = 3
    loop = [call("list_services") for _ in range(3)]
    b.llm_with_tools = scripted_llm(loop)
    b.llm = scripted_llm([AIMessage(content="Budget reached. I could not determine the cause; escalate to a human. " * 2)])
    state = await run_incident("ALERT test", approve)
    print("\nTEST 4 (tool budget = 3)")
    print("  agent was cut off at the budget:", state["tool_calls_used"] == 3)
    print("  still produced a final report:", state["report"] is not None)

    # ---- Test 5: a normal (per-minute) 429 is retried and counted ----
    injector.inject("S02")
    b.reset_llm_stats()
    b.llm_with_tools = ScriptedLLM([groq_429("Rate limit reached on tokens per minute (TPM)"),
                                    AIMessage(content="Could not investigate further; escalate to a human. " * 3)])
    state = await run_incident("ALERT test", approve)
    print("\nTEST 5 (per-minute 429 -> retry)")
    print("  retried once and finished:", b.llm_stats["retries"] == 1 and state["report"] is not None)

    # ---- Test 6: daily 429 stops immediately (no pointless retries) ----
    b.reset_llm_stats()
    b.llm_with_tools = ScriptedLLM([groq_429("Rate limit reached on tokens per day (TPD): Limit 200000")])
    try:
        await run_incident("ALERT test", approve)
        print("\nTEST 6 FAILED: no error raised")
    except b.ProviderUnavailable as exc:
        print("\nTEST 6 (daily 429)")
        print("  ProviderUnavailable raised, fatal, 0 retries:", exc.fatal and b.llm_stats["retries"] == 0)

    # ---- Test 7: partial work is recoverable after a cut-off ----
    b.llm_with_tools = ScriptedLLM([call("list_services"), groq_429("tokens per day (TPD)")])
    try:
        await run_incident("ALERT test", approve, thread_id="t7")
    except b.ProviderUnavailable:
        part = await partial_state("t7")
        print("\nTEST 7 (cut-off mid-investigation)")
        print("  partial trace kept (alert + tool call + result):", len(part["messages"]) >= 3)

    injector.reset_all()


if __name__ == "__main__":
    from agent.baseline_backend import run_async
    run_async(main())
