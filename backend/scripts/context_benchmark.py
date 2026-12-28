"""Baseline (whole upstream outputs) against adaptive context, through the compiled workflow, on a local Ollama model.

Upstream outputs are FROZEN (replayed), so both arms read identical text; only the last agent step is live. Token counts are
the ones Ollama reports; context sizes marked `est` are characters / 4. No database. Run from `backend/`:

    PYTHONPATH=. .venv/bin/python scripts/context_benchmark.py --model qwen2.5:7b --out .local/context_benchmark.json
"""

import argparse
import asyncio
import json
import logging
import pathlib
import random
import re
import statistics
import sys
import time

import structlog
from agent_framework import Agent, ChatMiddleware
from agent_framework_ollama import OllamaChatClient
from tests.context.support import MemoryStore, Runtime, definition, service
from tests.fakes.chat_client import FakeChatClient, Turn

from nexus.domain.context_settings import ContextConfig, ContextSettings
from nexus.maf.context.compaction import OutputCompactor
from nexus.maf.context.policy import CompactionPolicy, ConsumerProfile
from nexus.maf.context.provider import RetrievalContextProvider
from nexus.maf.workflow import RunInput, compile_workflow

structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(logging.CRITICAL))
CTX, MAX_OUT = 24_000, 1500


def synthetic() -> dict:
    """A long report in which the task needs a few scattered facts. Answers are known."""
    rng = random.Random(7)  # noqa: S311 - a fixed fixture, not security
    words = "market team customer store design brand season supply staff visit local online partner plan idea".split()

    def prose() -> str:
        return "\n".join(" ".join(rng.choice(words) for _ in range(14)).capitalize() + "." for _ in range(18))

    facts = {
        3: "Revenue this year: ₹50 lakh",
        7: "Previous-year revenue: ₹40 lakh",
        5: "The launch date is 2027-01-15.",
        9: "The product does not support single sign-on.",
    }
    body = "\n\n".join(
        f"## Chapter {chr(65 + n)}\n{facts[n] + chr(10) if n in facts else ''}{prose()}" for n in range(12)
    )
    return {
        "name": "synthetic-scattered-facts",
        "upstream": [("research", "findings", body)],
        "instruction": "Calculate year-over-year revenue growth. State the launch date. Is single sign-on supported?",
        "instructions": "You are an analyst. Answer briefly using only the earlier output.",
        "checks": {
            "growth_25_percent": r"\b25(?:\.0+)?\s?%",
            "launch_date": r"2027-01-15|January 15,? 2027|15(?:th)? January,? 2027",
            "sso_not_supported": r"(?i)(not support|no(t)? .{0,30}single sign|unsupported|sso is not|^\W*no\b|supported\W{0,4}no)",
        },
    }


def product_strategist(path: pathlib.Path) -> dict:
    """Product Strategist - Mini: the reviewer step of a recorded run, reading the three recorded outputs before it."""
    case = json.loads(path.read_text())
    steps = {s["key"]: s for s in case["definition"]["steps"]}
    upstream = []
    for key in ("researcher", "analyst", "writer"):
        turns = case["turns"][f"{key}/{steps[key]['agentId']}"]
        upstream.append((key, key, "\n".join(t["text"] for t in turns if t.get("text"))))
    return {
        "name": "product-strategist-mini-reviewer",
        "upstream": upstream,
        "instruction": case["instruction"],
        "instructions": case["agents"][steps["reviewer"]["agentId"]]["instructions"],
        "checks": {f"mentions_{f}": re.escape(f) for f in case["quality"]["requiredFacts"]},
    }


class Usage(ChatMiddleware):
    def __init__(self) -> None:
        self.calls: list[tuple[int | None, int | None]] = []

    async def process(self, context, call_next) -> None:
        await call_next()
        u = getattr(context.result, "usage_details", None) or {}
        self.calls.append((u.get("input_token_count"), u.get("output_token_count")))


class Live(Runtime):
    def __init__(self, clients, retrieval, model: str, instructions: str, usage: Usage) -> None:
        super().__init__(clients, retrieval)
        self.model, self.instructions, self.usage = model, instructions, usage

    def agent(self, agent_id, step_key):
        if agent_id != "live":
            return Agent(client=self.clients[agent_id], instructions="replay", name=agent_id)
        provider = RetrievalContextProvider(self.retrieval, agent_id=agent_id, step_key=step_key, halted=lambda: None)
        return Agent(
            client=OllamaChatClient(model=self.model),
            instructions=self.instructions,
            name="live",
            default_options={"temperature": 0.2, "max_tokens": MAX_OUT, "num_ctx": CTX},
            context_providers=[provider],
            middleware=[self.usage],
        )


async def once(scenario: dict, model: str, optimised: bool) -> dict:
    steps, keys = [], []
    for n, (key, writes, _) in enumerate(scenario["upstream"]):
        steps.append({"key": key, "type": "agent", "agentId": f"up{n}", "reads": [], "writes": [writes]})
        keys.append(writes)
    steps.append({"key": "live_step", "type": "agent", "agentId": "live", "reads": keys, "writes": ["answer"]})
    steps.append({"key": "end", "type": "terminal", "reads": ["answer"], "writes": []})
    defn = definition(steps, [{"from": a["key"], "to": b["key"]} for a, b in zip(steps, steps[1:], strict=False)])
    store, usage = MemoryStore(), Usage()
    clients = {f"up{n}": FakeChatClient([Turn(text=text)]) for n, (_, _, text) in enumerate(scenario["upstream"])}
    runtime = Live(clients, service(store, defn, chunk_tokens=500), model, scenario["instructions"], usage)
    compactor = None
    if optimised:
        policy = CompactionPolicy(1.5, 400, 0.2, 400)
        profile = ConsumerProfile("live", scenario["instructions"], CTX, MAX_OUT, 0, 4, True)
        config = ContextConfig(fallback=ContextSettings(compaction_select_min_tokens=1000))
        compactor = OutputCompactor(policy, {"live": profile}, str(store.run_id), config=config, cache=store)
    started = time.monotonic()
    wf = compile_workflow(defn, name="bench:v1", runtime=runtime, outputs=store, compactor=compactor)
    result = await wf.run(RunInput(scenario["instruction"], {}))
    answer = result.get_outputs()[0]["answer"]
    context = runtime.step_data[("started", "live_step")].get("context")
    return {
        "input_tokens": sum(i or 0 for i, _ in usage.calls),
        "output_tokens": sum(o or 0 for _, o in usage.calls),
        "model_calls": len(usage.calls),
        "retrieval_calls": sum(1 for kind, _ in runtime.journal if kind == "started"),
        "unreported_calls": sum(1 for i, _ in usage.calls if i is None),
        "seconds": round(time.monotonic() - started, 1),
        "strategies": [d["strategy"] for d in json.loads(context)["dependencies"]] if context else ["baseline"],
        "checks": {name: bool(re.search(p, answer, re.MULTILINE)) for name, p in scenario["checks"].items()},
        "answer": answer,
    }


def summary(runs: list[dict]) -> dict:
    mean = lambda k: round(statistics.mean(r[k] for r in runs), 1)  # noqa: E731
    return {
        "runs": len(runs),
        **{k: mean(k) for k in ("input_tokens", "output_tokens", "model_calls", "retrieval_calls", "seconds")},
        "checks_passed": f"{sum(sum(r['checks'].values()) for r in runs)}/{sum(len(r['checks']) for r in runs)}",
        "strategies": sorted({",".join(r["strategies"]) for r in runs}),
    }


async def main() -> None:
    args = argparse.ArgumentParser()
    args.add_argument("--model", default="qwen2.5:7b")
    args.add_argument("--runs", type=int, default=5)
    args.add_argument("--case", default=".local/benchmark/cases/run-63d30c87-79aa-4743-b9f6-7ec3a6f58b6e.json")
    args.add_argument("--out", default=".local/context_benchmark.json")
    a = args.parse_args()
    scenarios = [synthetic()]
    if pathlib.Path(a.case).exists():
        scenarios.append(product_strategist(pathlib.Path(a.case)))
    results: dict = {"model": a.model, "scenarios": {}}
    for scenario in scenarios:
        arms: dict[str, list[dict]] = {"baseline": [], "optimised": []}
        for n in range(a.runs):
            for arm in arms:  # alternating, so load falls on both
                run = await once(scenario, a.model, arm == "optimised")
                arms[arm].append(run)
                sys.stderr.write(f"{scenario['name']} {arm} {n + 1}: in={run['input_tokens']} out={run['output_tokens']} "
                                 f"{run['seconds']}s checks={sum(run['checks'].values())}/{len(run['checks'])}\n")  # fmt: skip
                results["scenarios"][scenario["name"]] = {k: {"summary": summary(v), "runs": v} for k, v in arms.items() if v}
                pathlib.Path(a.out).write_text(json.dumps(results, indent=1, ensure_ascii=False))
    for name, arms in results["scenarios"].items():
        sys.stdout.write(f"{name}\n" + "".join(f"  {k}: {v['summary']}\n" for k, v in arms.items()))


if __name__ == "__main__":
    asyncio.run(main())
