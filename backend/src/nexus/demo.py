"""`nexus demo seed`: sample data for trying the application on one machine. Everything in it is made up.

The data is created through the real API (in process, signed in as the demo user), so it passes the same authorization, validation
and audit as anything a person enters. Running it again changes nothing that already exists. With a model
(`--llm-config`, `--model`) it also gives that model to the sample agents and publishes the sample workflows."""

import logging
from typing import Any

import httpx

from nexus.core.config import Settings
from nexus.infrastructure.auth.demo import DEMO_ISSUER, DEMO_NAME, DEMO_SUBJECT, DEMO_TENANT

PROJECT = "Sample: Product Discovery"
PHASES = (("Discover", "Understand the problem and its risks."), ("Define", "Turn the findings into something a team can build."))
# Sample ceilings, set only where the administrator has set nothing. They are examples, not recommendations.
SAMPLE_LIMITS = {
    "maxOutputTokens": 16_000,
    "maxRunTokens": 600_000,
    "maxRunCost": 5,
    "maxTurns": 20,
    "maxToolCalls": 20,
    "maxConcurrentRuns": 5,
    "maxTemperature": 1,
    "maxOrchestrationRounds": 10,
    "maxLoopIterations": 5,
}
SKILL = {
    "Name": "sample-brief-writing",
    "Description": "How to write a one-page feature brief.",
    "Category": "General",
    "Status": "Active",
    "Body": (
        "# Brief writing\n\nWrite for a reader with two minutes.\n\n"
        "1. Start with the problem and who has it.\n2. State the proposal in one paragraph.\n"
        "3. List at most five requirements, each testable.\n4. End with open questions.\n"
    ),
}
AGENTS = {
    "Researcher": "You study a product idea. List the users affected, their problem, and what is still unknown. "
    "Mark every assumption as an assumption. Use at most 200 words.",
    "Risk Analyst": "You look for delivery, security and adoption risks in a product idea. "
    "Give the three most important, each with one way to reduce it. Use at most 150 words.",
    "Brief Writer": "You turn research notes into a one-page feature brief with a problem, a proposal, "
    "requirements and open questions. Use only facts found in the notes.",
}


def _workflows(agent: dict[str, str]) -> list[dict[str, Any]]:
    def step(key: str, who: str, reads: list[str], writes: str) -> dict[str, Any]:
        return {"key": key, "type": "agent", "agentId": agent[who], "reads": reads, "writes": [writes]}

    return [
        {
            "name": "Sample: Idea review",
            "phase": "Discover",
            "description": "Two agents in sequence: research an idea, then list its risks.",
            "entryStepKey": "research",
            "steps": [
                step("research", "Researcher", [], "findings"),
                step("risks", "Risk Analyst", ["findings"], "risk_list"),
                {"key": "end", "type": "terminal", "reads": ["risk_list"]},
            ],
            "edges": [{"from": "research", "to": "risks"}, {"from": "risks", "to": "end"}],
        },
        {
            "name": "Sample: Feature brief",
            "phase": "Define",
            "description": "Research an idea, ask a person who the brief is for, then write it.",
            "entryStepKey": "research",
            "steps": [
                step("research", "Researcher", [], "findings"),
                {"key": "audience", "type": "human_input", "question": "Who will read this brief?", "writes": ["reader"]},
                step("write", "Brief Writer", ["findings", "reader"], "brief"),
                {"key": "end", "type": "terminal", "reads": ["brief"]},
            ],
            "edges": [
                {"from": "research", "to": "audience"},
                {"from": "audience", "to": "write"},
                {"from": "write", "to": "end"},
            ],
        },
    ]


class DemoSeedError(RuntimeError):
    """A sample could not be created; the message says which request was refused and why."""


class _Api:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._c = client

    async def call(self, method: str, path: str, **kw: Any) -> Any:
        r = await self._c.request(method, f"/api/v1{path}", **kw)
        if r.status_code >= 400:
            raise DemoSeedError(f"{method} {path} answered {r.status_code}: {r.text[:500]}")
        return r.json() if r.content else None

    async def by_name(self, path: str) -> dict[str, dict[str, Any]]:
        sep = "&" if "?" in path else "?"
        body = await self.call("GET", f"{path}{sep}limit=200")
        return {i["name"]: i for i in (body["items"] if isinstance(body, dict) else body)}

    async def etag(self, path: str) -> dict[str, str]:
        r = await self._c.get(f"/api/v1{path}")
        r.raise_for_status()
        return {"If-Match": r.headers["ETag"]}


async def _limits(api: _Api) -> bool:
    now = await api.call("GET", "/system-limits")
    if all(now[k] is not None for k in SAMPLE_LIMITS):
        return False
    await api.call("PUT", "/system-limits", json={k: v if now[k] is None else now[k] for k, v in SAMPLE_LIMITS.items()})
    return True


async def _content(api: _Api) -> tuple[str, dict[str, str], list[str]]:
    """The sample project with its phases, skill, agents and workflows. Returns (project id, agent ids, what was created)."""
    made: list[str] = []
    projects = await api.by_name("/projects")
    if PROJECT in projects:
        pid = projects[PROJECT]["id"]
    else:
        body = {"name": PROJECT, "description": "Made-up data for trying NEXORA. Safe to change or delete."}
        pid = (await api.call("POST", "/projects", json=body))["id"]
        made.append("project")
    root = f"/projects/{pid}"

    roles = [r["id"] for r in (await api.call("GET", f"{root}/workflows/role-options"))["items"]]
    phases = {p["name"]: p["id"] for p in (await api.call("GET", f"{root}/phases"))["phases"]}
    for name, description in PHASES:
        if name not in phases:
            await api.call("POST", f"{root}/phases", json={"name": name, "description": description, "roleIds": roles})
            made.append(f"phase {name}")
    phases = {p["name"]: p["id"] for p in (await api.call("GET", f"{root}/phases"))["phases"]}

    skills = await api.by_name("/skills")
    if SKILL["Name"] in skills:
        skill_id = skills[SKILL["Name"]]["id"]
    else:
        form = {k: (None, v) for k, v in SKILL.items()}  # the endpoint takes multipart/form-data
        skill_id = (await api.call("POST", "/skills", files=form))["id"]
        made.append("skill")

    agents = {n: a["id"] for n, a in (await api.by_name(f"{root}/agents")).items()}
    for name, instructions in AGENTS.items():
        if name not in agents:
            agents[name] = (await api.call("POST", f"{root}/agents", json={"name": name, "instructions": instructions}))["id"]
            made.append(f"agent {name}")
            if name == "Brief Writer":
                await api.call("PUT", f"{root}/agents/{agents[name]}/skills", json={"skillId": skill_id, "preload": True})

    existing = await api.by_name(f"{root}/workflows")
    for wf in _workflows(agents):
        if wf["name"] not in existing:
            phase = wf.pop("phase")
            await api.call("POST", f"{root}/workflows", json={**wf, "phaseId": phases[phase]})
            made.append(f"workflow {wf['name']}")
    return pid, agents, made


async def _attach_model(
    api: _Api, pid: str, agents: dict[str, str], llm_config: str, model: str, context_tokens: int | None
) -> list[str]:
    configs = await api.by_name("/admin/llm-configurations")
    if llm_config not in configs:
        raise DemoSeedError(f"no LLM configuration is called '{llm_config}' (add it on the LLM Configuration screen first)")
    root = f"/projects/{pid}"
    for name in AGENTS:
        path = f"{root}/agents/{agents[name]}"
        change: dict[str, Any] = {"llmConfigurationId": configs[llm_config]["id"], "modelId": model}
        if configs[llm_config]["provider"] == "ollama":
            change |= {"contextTokens": 8192, "maxOutputTokens": 2048}  # Ollama needs an explicit context budget
        if context_tokens:
            change["contextTokens"] = context_tokens
        await api.call("PATCH", path, json=change, headers=await api.etag(path))
    ready = []
    names = {w["name"] for w in _workflows(dict.fromkeys(AGENTS, ""))}
    for name, wf in (await api.by_name(f"{root}/workflows")).items():
        if name in names and not wf["hasPublishedVersion"]:
            path = f"{root}/workflows/{wf['id']}"
            await api.call("POST", f"{path}/publish", json={}, headers=await api.etag(path))
            await api.call("POST", f"{path}/activate", headers=await api.etag(path))
            ready.append(name)
    return ready


async def seed(
    settings: Settings,
    *,
    llm_config: str | None = None,
    model: str | None = None,
    context_tokens: int | None = None,
    out: Any = print,
) -> int:
    """Exit codes: 0 done, 1 refused by the API, 2 not allowed or wrong arguments."""
    if not settings.demo_login_enabled:
        out("refused: sample data needs ENVIRONMENT=local and AUTH_MODE=local-dev in backend/.env")
        return 2
    if bool(llm_config) != bool(model):
        out("refused: --llm-config and --model must be given together")
        return 2
    from sqlalchemy.ext.asyncio import create_async_engine

    from nexus.cli import bootstrap_admin
    from nexus.composition import create_app

    engine = create_async_engine(settings.database_url("postgresql+asyncpg"))
    try:
        async with engine.connect() as conn:
            _, granted = await bootstrap_admin(
                conn, issuer=DEMO_ISSUER, subject=DEMO_SUBJECT, tenant=DEMO_TENANT, display_name=DEMO_NAME
            )
    finally:
        await engine.dispose()
    out("demo user: made administrator" if granted else "demo user: already administrator")

    app = create_app(settings)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # the summary below is the output, not each request
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 0))
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost", timeout=120) as client:
            token = (await client.post("/api/v1/auth/demo-login")).json()["accessToken"]
            client.headers["Authorization"] = f"Bearer {token}"
            api = _Api(client)
            try:
                await api.call("GET", "/me")
                out("system limits: sample values saved" if await _limits(api) else "system limits: already set")
                pid, agents, made = await _content(api)
                out(f"created: {', '.join(made)}" if made else "sample project: already complete")
                if llm_config and model:
                    ready = await _attach_model(api, pid, agents, llm_config, model, context_tokens)
                    out(f"sample agents use '{model}'; published: {', '.join(ready) or 'nothing new'}")
            except DemoSeedError as exc:
                out(f"stopped: {exc}")
                return 1
    return 0
