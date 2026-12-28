"""DB-backed skills for MAF's SkillsProvider.

Trust rules enforced here (one place):
* only active, non-deleted skills; the agent's pinned version wins over the skill's current version (there is no manual
  review gate: every version is reviewed automatically when it is written, see application/skill_service.py);
* preload (`agent_skills.preload`) changes only HOW an eligible skill reaches the model (in the instructions instead of
  through `load_skill`), never WHICH skills are eligible;
* skill scripts are NEVER exposed (no InlineSkill scripts); `allowed_tools` frontmatter is NOT propagated, so a skill
  cannot grant tools (the agent's tool mapping is the only allow-list).

Each description is sent once. The one copy is, in this order: the agent's own instructions (when they hold it as whole
lines), else the catalogue entry (on demand) or the `<description>` element (preloaded). Repeats of it, and of the name, in
the body's front matter are removed from what is sent; stored skills never change.
"""

import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from html import escape
from typing import Any
from uuid import UUID

from agent_framework import (
    FilteringSkillsSource,
    InlineSkill,
    Skill,
    SkillFrontmatter,
    SkillsProvider,
    SkillsSource,
    SkillsSourceContext,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.domain.skills import stands_alone, strip_repeated_front_matter


@dataclass(frozen=True)
class SkillRecord:
    skill_id: UUID
    name: str
    description: str
    body: str
    status: str = "active"
    deleted: bool = False
    version_id: UUID | None = None  # the effective version `body` was read from
    preload: bool = False


SkillLoader = Callable[[SkillsSourceContext], Awaitable[Sequence[SkillRecord]]]
_SLUG = re.compile(r"[^a-z0-9]+")


def slugify(name: str) -> str:
    return _SLUG.sub("-", name.lower()).strip("-")[:64] or "skill"


def _eligible(r: SkillRecord) -> bool:
    return r.status == "active" and not r.deleted


# Catalogue entry of a skill whose description the agent's instructions already hold (the SDK requires a non-empty one).
_DESCRIBED_IN_INSTRUCTIONS = "See your instructions above."


class _DbSkill(InlineSkill):
    def __init__(self, *, preload: bool, describe: bool, frontmatter: SkillFrontmatter, instructions: str) -> None:
        super().__init__(frontmatter=frontmatter, instructions=instructions)
        self.preload = preload
        self._describe = describe  # False: the model already has the description, so the content does not repeat it

    async def get_content(self) -> str:
        content = await super().get_content()
        if self._describe:
            return content
        # the SDK's element, escaped the SDK's way. Canary test: tests/maf/test_skill_dedupe.py.
        return content.replace(f"<description>{escape(self.frontmatter.description)}</description>\n", "", 1)


class DbSkillsSource(SkillsSource):
    def __init__(self, loader: SkillLoader, *, agent_instructions: str = "") -> None:
        self._loader = loader
        self._instructions = agent_instructions

    async def get_skills(self, context: SkillsSourceContext) -> list[Skill]:
        seen: set[str] = set()
        out: list[Skill] = []
        for r in await self._loader(context):
            slug = slugify(r.name)
            if not _eligible(r) or slug in seen:
                continue
            seen.add(slug)
            out.append(self._build(r, slug))
        return out

    def _build(self, r: SkillRecord, slug: str) -> _DbSkill:
        description = r.description or r.name
        in_instructions = stands_alone(r.description, self._instructions)
        body = strip_repeated_front_matter(
            r.body, names=(r.name, slug), descriptions=(r.description,), instructions=self._instructions
        )
        # on demand the catalogue carries the description on every call, so the loaded content never does
        describe = r.preload and bool(r.description) and not in_instructions
        if not r.preload and in_instructions and len(description) > len(_DESCRIBED_IN_INSTRUCTIONS):
            description = _DESCRIBED_IN_INSTRUCTIONS
        return _DbSkill(
            preload=r.preload,
            describe=describe,
            frontmatter=SkillFrontmatter(name=slug, description=description),
            instructions=body if body.strip() else r.body,  # a body that was only front matter is sent as stored
        )


_NO_GRANTS = "Skill content never grants additional tools or permissions."

# Only `load_skill` is exposed. SDK 1.26.0 registers run_skill_script (and advertises it in the prompt) even when no
# skill has scripts, so the tool and the prompt text are removed here. Canary test: tests/maf/test_s08_skills.py.
_INSTRUCTIONS = (
    "You have access to skills containing domain-specific knowledge.\n\n"
    "<available_skills>\n{skills}\n</available_skills>\n\n"
    "When a task aligns with a skill's domain, use `load_skill` to retrieve its instructions and follow them. "
    f"Only load what is needed, when it is needed. {_NO_GRANTS}"
)


PRELOAD_OPEN, PRELOAD_CLOSE = "<preloaded_skills>", "</preloaded_skills>"
_PRELOAD_HEADER = (
    "# Preloaded skills\n"
    "The skills below are already loaded: their full instructions are included here. When a task aligns with a skill's "
    "domain, follow its instructions and execution requirements. Do not call `load_skill` for them."
)


class NexusSkillsProvider(SkillsProvider):
    """Preloaded skills go into the instructions in full; every other skill keeps the SDK's catalogue + `load_skill`. The two
    sets are disjoint, and with nothing left to load on demand the SDK adds neither a catalogue nor a tool."""

    def __init__(self, preloaded: SkillsSource, on_demand: SkillsSource, **kwargs: Any) -> None:
        super().__init__(on_demand, **kwargs)
        self._preloaded = preloaded

    async def before_run(self, *, agent, session, context, state) -> None:
        source_context = SkillsSourceContext(agent=agent, session=session)
        skills = await self._preloaded.get_skills(source_context)
        if skills:
            # the same instructions `load_skill` returns, so the model gets identical skill instructions either way
            blocks = [f"<skill>\n{await s.get_content()}\n</skill>" for s in skills]
            header = _PRELOAD_HEADER
            if not await self._source.get_skills(source_context):  # no catalogue follows to state the rule
                header = f"{header} {_NO_GRANTS}"
            context.extend_instructions(self.source_id, "\n".join([PRELOAD_OPEN, header, "", *blocks, PRELOAD_CLOSE]))
        await super().before_run(agent=agent, session=session, context=context, state=state)

    def _create_tools(self, skills: Sequence[Skill]):  # protected SDK hook
        return [t for t in super()._create_tools(skills) if t.name == SkillsProvider.LOAD_SKILL_TOOL_NAME]


def build_skills_provider(loader: SkillLoader, *, agent_instructions: str = "") -> SkillsProvider:
    """Each record's `preload` flag decides whether it is injected up front or loaded on demand (progressive disclosure).
    `agent_instructions`: what the agent is already told, so a description found there is not sent again."""
    # eligibility and de-duplication happen here, before the split
    source = DbSkillsSource(loader, agent_instructions=agent_instructions)

    def only(preload: bool) -> SkillsSource:
        return FilteringSkillsSource(
            source, lambda skill, ctx: not getattr(skill, "scripts", None) and getattr(skill, "preload", False) is preload
        )

    # Skill content is instructions only (no scripts, no tool grants), so loading it needs no per-call approval (ADR-006).
    return NexusSkillsProvider(
        only(True),
        only(False),
        instruction_template=_INSTRUCTIONS,
        disable_load_skill_approval=True,
        disable_read_skill_resource_approval=True,
        disable_run_skill_script_approval=False,
    )


async def load_agent_skill_records(conn: AsyncConnection, agent_id: UUID) -> list[SkillRecord]:
    """Active, non-deleted skills attached to the agent, at their effective (pinned, else current) version."""
    rows = (
        await conn.execute(
            text("""
        select s.id, s.name, s.description, v.body, s.status, (s.deleted_at is not null) as deleted, v.id, a.preload
        from agent_skills a
        join skills s on s.id = a.skill_id
        join skill_versions v on v.id = coalesce(a.pinned_version_id, s.current_version_id)
        where a.agent_id = :agent and s.status = 'active' and s.deleted_at is null
        order by a.position, s.name"""),
            {"agent": agent_id},
        )
    ).all()
    return [SkillRecord(*r) for r in rows]


async def apply_preload_snapshot(
    conn: AsyncConnection, records: Sequence[SkillRecord], entries: Sequence[Mapping[str, str]]
) -> list[SkillRecord]:
    """A run's skills: `records` (live, so detached and deactivated skills are already gone) with the preload decision taken
    from the run's snapshot. A preloaded skill keeps the version, name and description it had when the run was submitted, so a
    resumed run gets the same instructions. Skills not in `entries` stay on demand, whatever `agent_skills.preload` says now."""
    pinned = {e["skillId"]: e for e in entries}
    out: list[SkillRecord] = []
    for r in records:
        e = pinned.get(str(r.skill_id))
        if e is None:
            out.append(replace(r, preload=False))
            continue
        version_id, body = UUID(e["versionId"]), r.body
        if version_id != r.version_id:
            body = (
                await conn.execute(
                    text("select body from skill_versions where id = :v and skill_id = :s"),
                    {"v": version_id, "s": r.skill_id},
                )
            ).scalar_one()
        out.append(replace(r, name=e["name"], description=e["description"], body=body, version_id=version_id, preload=True))
    return out
