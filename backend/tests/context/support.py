"""In-memory stand-ins for the context pipeline: the output store, the run's retrieval loader, a model that can only answer
from what it was given, and a workflow runtime. No database, no network."""

from collections.abc import Callable
from dataclasses import dataclass
from types import SimpleNamespace
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from agent_framework import Agent, ChatResponse, ChatResponseUpdate, Content, Message, UsageDetails

from nexus.domain.context_settings import ContextConfig, ContextSettings
from nexus.maf.context import contract
from nexus.maf.context.compaction import OutputCompactor
from nexus.maf.context.engine import Dependency, SourceOutput
from nexus.maf.context.handoff import content_hash, describe
from nexus.maf.context.policy import CompactionPolicy, ConsumerProfile
from nexus.maf.context.provider import RetrievalContextProvider
from nexus.maf.context.retrieval import RetrievalPolicy, RetrievalService
from tests.fakes.chat_client import FakeChatClient, Turn

POLICY = CompactionPolicy(
    overhead_margin=1.0,
    excerpt_chars=120,
    reserve_ratio=0.1,
    shared_block_min_chars=200,
)
SMALL = {
    "compaction_min_tokens": 20,
    "compaction_select_min_tokens": 50,
    "compaction_min_saving_tokens": 10,
    "compaction_min_saving_ratio": 0.05,
}


def config(**changes) -> ContextConfig:
    return ContextConfig(fallback=ContextSettings(**{**SMALL, **changes}))


def filler(topic: str, lines: int = 12) -> str:
    """Prose with no numbers, cue words or task words: the part an excerpt may leave out."""
    return "\n".join(f"The {topic} narrative continues with general background prose and colour." for _ in range(lines))


def report(*sections: tuple[str, str]) -> str:
    return "\n\n".join(f"## {title}\n{body}" for title, body in sections)


FINANCE = report(
    ("Overview", "Annual picture of the shop."),
    ("Results", "Revenue: ₹50 lakh\nExpenses: ₹20 lakh\nNet profit: ₹30 lakh\nCurrent-year growth: 25%"),
    ("Staffing", filler("staffing")),
    ("History", "Previous-year revenue: ₹40 lakh\n" + filler("history")),
    ("Premises", filler("premises")),
    ("Outlook", filler("outlook")),
)


class MemoryStore:
    """The OutputStore + SelectionCache of one run. `omit`: lines deliberately left out of the stored handoff."""

    def __init__(self, omit: tuple[str, ...] = (), run_id: UUID | None = None) -> None:
        self.run_id = run_id or uuid4()
        self.rows: dict[str, SimpleNamespace] = {}
        self.contracts: dict[str, dict] = {}
        self.cache: dict[tuple[str, str], dict] = {}
        self.omit = omit

    async def record(self, step_key: str, agent_id: str, content: str) -> dict:
        output_id = uuid5(self.run_id, f"{step_key}:{agent_id}")
        digest = content_hash(content)
        previous = [r for r in self.rows.values() if r.output_id == output_id]
        if previous and previous[-1].content_hash == digest:
            row = previous[-1]
        else:
            version = len(previous) + 1
            row = SimpleNamespace(
                id=uuid5(NAMESPACE_URL, f"{output_id}:{version}"),
                output_id=output_id,
                version=version,
                step_key=step_key,
                agent_id=agent_id,
                content=content,
                content_hash=digest,
            )
            self.rows[str(row.id)] = row
            built = contract.build(content, source_step_id=step_key, source_output_version=str(row.id))
            for line in self.omit:
                at = content.find(line)
                for category in contract.CATEGORIES:
                    built[category] = [i for i in built[category] if at < 0 or not (i["start"] <= at < i["end"])]
            self.contracts[str(row.id)] = built
        return {
            "output_id": str(output_id),
            "output_version_id": str(row.id),
            "handoff_id": str(row.id),
            "content_hash": digest,
            "source_step_id": step_key,
            "source_agent_id": agent_id,
        }

    async def handoffs(self, ids):
        return [{"handoff_id": i, **describe(self.rows[i].content).as_dict()} for i in ids if i in self.rows]

    async def sources(self, ids):
        if any(i not in self.rows for i in ids):
            return []
        return [SourceOutput(i, self.rows[i].content, self.rows[i].step_key, self.contracts.get(i)) for i in ids]

    async def cached_selection(self, version_id, key):
        return self.cache.get((version_id, key))

    async def keep_selection(self, version_id, key, step_key, status, selection, metrics):
        self.cache.setdefault((version_id, key), {"status": status, "selection": selection})

    async def load(self, ids):
        return [self.rows[str(i)] for i in ids if str(i) in self.rows]


def consumer(agent_id: str = "b", instructions: str = "you are b", *, tools: bool | None = True, calls: int = 4, context=32_000):
    return ConsumerProfile(agent_id, instructions, context, 1000, 0, calls, tools)


def compactor(
    store: MemoryStore, *consumers: ConsumerProfile, settings: ContextConfig | None = None, **kwargs
) -> OutputCompactor:
    profiles = {c.agent_id: c for c in (consumers or (consumer(),))}
    return OutputCompactor(POLICY, profiles, str(store.run_id), config=settings or config(), cache=store, **kwargs)


async def dependency(store: MemoryStore, *contents: str, key: str = "findings") -> Dependency:
    refs = [await store.record(f"src{n}", f"agent{n}", c) for n, c in enumerate(contents)]
    ids = [r["output_version_id"] for r in refs]
    text = contents[0] if len(contents) == 1 else "\n\n".join(f"## AGENT{n}\n{c}" for n, c in enumerate(contents))
    return Dependency(key, text, tuple(refs), sources=tuple(await store.sources(ids)))


def definition(steps, edges, inputs=None):
    return {"entryStepKey": steps[0]["key"], "inputDefinitions": inputs or {}, "steps": steps, "edges": edges}


def service(store: MemoryStore, defn: dict, **policy) -> RetrievalService:
    values = {"chunk_tokens": 60, "max_results": 3, "min_similarity": 0.3, **policy}
    return RetrievalService(None, store.run_id, uuid4(), defn, RetrievalPolicy(**values), loader=store.load)


class ReasoningClient(FakeChatClient):
    """`answer(prompt)` sees exactly what the provider would be sent, so a missing value cannot be guessed past."""

    def __init__(self, answer: Callable[[str], str], tool_call: tuple[str, dict] | None = None) -> None:
        super().__init__([Turn(text="")])
        self.answer, self.tool_call = answer, tool_call
        self.prompts: list[str] = []

    def _inner_get_response(self, *, messages, stream, options, **kwargs):
        if stream:  # MAF's orchestrations run their agents streaming: the same answer, as one update per message
            whole = self._inner_get_response(messages=messages, stream=False, options=options, **kwargs)

            async def updates():
                response = await whole
                for m in response.messages:
                    contents = list(m.contents)
                    if response.usage_details is not None:
                        contents.append(Content.from_usage(response.usage_details, merge_mode="replace"))
                    yield ChatResponseUpdate(contents=contents, role="assistant", model=response.model)

            return self._build_response_stream(updates(), response_format=options.get("response_format"))

        async def go() -> ChatResponse:
            self.calls += 1
            self.seen_messages.append(list(messages))
            self.seen_options.append(dict(options))
            results = [str(c.result) for m in messages for c in m.contents if c.type == "function_result"]
            prompt = "\n".join([*(m.text for m in messages), *results])
            self.prompts.append(prompt)
            if self.tool_call and not results:
                name, args = self.tool_call
                contents = [Content.from_function_call(call_id=f"c{self.calls}", name=name, arguments=args)]
            else:
                contents = [Content.from_text(self.answer(prompt))]
            usage = UsageDetails(input_token_count=len(prompt) // 4, output_token_count=5, total_token_count=len(prompt) // 4 + 5)
            return ChatResponse(messages=[Message("assistant", contents)], usage_details=usage, model="fake")

        return go()


@dataclass
class Runtime:
    clients: dict[str, FakeChatClient]
    retrieval: RetrievalService | None = None

    def __post_init__(self):
        self.step_data: dict[tuple[str, str], dict] = {}
        self.journal: list[tuple[str, dict]] = []

    def agent(self, agent_id, step_key):
        providers = None
        if self.retrieval is not None:

            async def keep(kind, _call, data):
                self.journal.append((kind, data))

            providers = [
                RetrievalContextProvider(self.retrieval, agent_id=agent_id, step_key=step_key, halted=lambda: None, report=keep)
            ]
        return Agent(
            client=self.clients[agent_id], instructions=f"you are {agent_id}", name=agent_id, context_providers=providers
        )

    def agent_name(self, agent_id):
        return agent_id.upper()

    def halted(self):
        return None

    async def step_event(self, kind, step_key, data=None):
        if data is not None:
            self.step_data[(kind, step_key)] = data

    async def run_tool(self, tool_id, step_key, arguments):
        raise AssertionError("no tool steps here")
