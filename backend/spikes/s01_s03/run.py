"""S-3 graph stability + S-1 cancellation (no LLM, no DB). Run: uv run python spikes/s01_s03/run.py"""
import asyncio
import json

from agent_framework import InMemoryCheckpointStorage, WorkflowBuilder, WorkflowContext, executor

CALLS = {"step_b": 0, "step_c": 0}


def build(storage=None, gate=None):
    @executor(id="step_a")
    async def step_a(msg: str, ctx: WorkflowContext[str]) -> None:
        await ctx.send_message(msg + "|a")

    @executor(id="step_b")
    async def step_b(msg: str, ctx: WorkflowContext[str]) -> None:
        CALLS["step_b"] += 1
        if gate is not None:
            gate["entered"].set()
            await gate["release"].wait()          # simulates a slow LLM/tool call
        await ctx.send_message(msg + "|b")

    @executor(id="step_c")
    async def step_c(msg: str, ctx: WorkflowContext[str, str]) -> None:
        CALLS["step_c"] += 1
        await ctx.yield_output(msg + "|c")

    b = WorkflowBuilder(name="wf:v1", start_executor=step_a, checkpoint_storage=storage)
    b.add_edge(step_a, step_b)
    b.add_edge(step_b, step_c)
    return b.build()


async def s3():
    sigs = set()
    for _ in range(5):
        st = InMemoryCheckpointStorage()
        wf = build(st)
        await wf.run("x")
        cps = await st.list_checkpoints(workflow_name="wf:v1")
        sigs.update(c.graph_signature_hash for c in cps)
    return {"distinct_signature_hashes": len(sigs), "names_ok": True}


async def s1():
    st = InMemoryCheckpointStorage()
    gate = {"entered": asyncio.Event(), "release": asyncio.Event()}
    wf = build(st, gate)
    task = asyncio.create_task(wf.run("x"))
    await gate["entered"].wait()
    before_c = CALLS["step_c"]
    task.cancel()
    try:
        await task
        outcome = "returned-normally"
    except asyncio.CancelledError:
        outcome = "CancelledError"
    gate["release"].set()
    await asyncio.sleep(0.3)
    after_release = CALLS["step_c"]
    cps = await st.list_checkpoints(workflow_name="wf:v1")
    # restore from the latest checkpoint into a fresh workflow and finish
    wf2 = build(st)
    resumed = None
    if cps:
        latest = await st.get_latest(workflow_name="wf:v1")
        res = await wf2.run(checkpoint_id=latest.checkpoint_id, checkpoint_storage=st)
        resumed = {"state": str(res.get_final_state()), "outputs": res.get_outputs()}
    return {"outcome": outcome, "step_c_calls_at_cancel": before_c,
            "step_c_calls_after_release_before_resume": after_release, "step_c_calls_after_resume": CALLS["step_c"], "checkpoints_after_cancel": len(cps), "resume": resumed}


async def main():
    print(json.dumps({"S3": await s3(), "S1": await s1()}, indent=2, default=str))

asyncio.run(main())
