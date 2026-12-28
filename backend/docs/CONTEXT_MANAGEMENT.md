# Agent handoff and context management

How a later agent is given earlier agents' outputs. Code: `src/nexus/maf/context/`. Known limits are at the end; read those before
expecting savings.

## Execution flow

```
agent step finishes
  └─ _Collect ──► original stored whole (agent_output_versions, immutable, hashed)
                  metadata handoff (agent_handoffs) + structured handoff (agent_context_handoffs)

downstream step starts
  └─ _Prepare
       ContextEngine.resolve      "Reads from" ─► values, originals, stored handoffs
       OutputCompactor            per dependency:
          full mode / small / router / task works on the whole source ────────► full or lossless
          same sources + task + settings + capabilities seen before ──────────► reuse that plan
          validate handoff (version, hash, ranges) ── invalid ────────────────► full
          keep = the items of the handoff relevant to THIS task
          requirements = clauses of request + agent instructions
          missing = parts of the original matching a requirement, not yet kept
          backend retrieval of `missing`, each passage validated
          nothing deterministic says what is needed ─► optional model names parts, else overview (if another
                                                       dependency matches and the model has tools), else full
          still unsatisfied / saving too small ───────────────────────────────► full
          assemble verbatim ranges + announced omissions ─────────────────────► handoff_excerpt
          model supports tools ─► also grant retrieve_agent_output ───────────► handoff_lazy
       completeness report ─► workflow state (checkpointed), step event, log, trace

model call(s)          retrieve_agent_output: permission, version and hash checks; paged; de-duplicated
  └─ _Collect          numbers in the reply are looked up in the inputs ─► "verified" or "unverified"
```

## Handoff generation and storage

A handoff is `handoff_version`, `source_step_id`, `source_output_id`, `source_output_version`, `original_output_ref`,
`content_hash`, `metadata`, `sections` and nine lists (`facts`, `decisions`, `constraints`, `assumptions`, `risks`,
`evidence`, `important_details`, `unresolved_questions`, `citations`). Every item is a character range of the original with its section id. **No text is
rewritten**, so a handoff cannot alter or invent a value.

Items are found structurally (numbers, dates, identifiers, links, code, tables, headings, JSON values) and by English cue
words. A compaction model, if configured, classifies parts only when that finds nothing or the script is not Latin
(`auto`), or always (`model`). It is stored once per output version and shared by all consumers; `task_context` is therefore
null, and what each consumer receives is decided from its own task. That per-consumer decision (character ranges and statuses,
no text) is stored under a key of source versions, hashes, task, settings, policy, capabilities and room, and reused.

## Delivery modes

`context_delivery_mode` (global, project, agent or step; parallel agents get the most careful):

| Mode | What is sent |
|---|---|
| `full` | Every value as written |
| `balanced` (default) | Relevant handoff items, relevant sections whole (up to 2000 characters), what the task still requires |
| `selective` (opt-in) | Relevant handoff items and required statements only; the optional size floor is ignored |

An item is relevant when it matches the task, shares a section with something that does, is of a kind the task asks for
(risks, sources, decisions, ...), is cited by a kept line, or is a binding constraint or decision (`must`, `never`,
`approved`, ... or under a Constraints/Decisions heading). Unrelated numbers, citations, risks and negations are omitted and
stay retrievable. `task_aware_compaction=false` keeps every classified item instead.

**What vouches for an omission** (`relevance_guard`). Shared words and headings select first. Then:
an embedding model adds passages that match by meaning (for every requirement and the task as a whole); a compaction model
names needed parts when there is no embedding model and the receiving model cannot retrieve. Both only add.
`recoverable` (default) omits only with one of those, or when the receiving model is KNOWN to support tools; `semantic`
requires a judge; `lexical` accepts words alone. Otherwise the whole value is sent (`relevance_unverifiable`).

**Parallel agents** each get their own selection of the step's reads, by their own instructions.

**Completeness** is recorded per dependency and per step: `complete_input`, `sufficient`, `partially_sufficient`, `missing`,
`unverified` (including an original that could not be verified) or `incomplete` (no value, a needed passage not delivered, or a
retrieval the agent asked for and did not get). Logs: `context_step_prepared`, `context_step_completed`.

The whole source is sent when the task works on it (`review|translate|edit|summarise ... the report/document/<read key>`,
`verbatim`, `in full`, `the entire ...`). Asking for a complete *answer* ("write the full report") does not.

## Delivery strategies

| Strategy | What is sent |
|---|---|
| `full` | The value as written |
| `lossless` | Repetition and layout removed |
| `handoff_excerpt` | Critical items + what the task requires, fetched by the backend |
| `handoff_lazy` | The same, plus the `retrieve_agent_output` tool |

A validated excerpt is delivered whatever it saves; the net saving (original − delivered − tool definition − expected
re-fetch − compaction call) is reported in `net_savings_tokens` and never gates delivery (`compaction_min_saving_*` are
retained for configuration compatibility and no longer affect delivery). A value from which nothing is omitted is sent as
written (`nothing_omitted`). Code outputs are never cut; JSON is cut only
between top-level members.

## Missing information

Requirements are clauses of the request and the receiving agent's instructions, minus action words. A statement matches when
it holds half of a clause's words, or any identifier, date or amount the clause names; a heading match takes the whole
section. Every match in the original must be delivered. Status per requirement: `sufficient`, `partially_sufficient`,
`missing` (a named term no original holds; the agent is told not to invent it), `unverified` (nothing matched).
A requirement that asks for a figure is not `sufficient` without a number, nor is one answered only by "unknown"/"TBD". When no
statement holds half a clause's words, the best keyword-ranked statements are fetched and reported `unverified`. Words match
exactly (after light stemming); synonyms are found only with an embedding model.

## Retrieval

* **Backend-managed**: runs before the model call, needs no tool support.
* **Model-initiated**: `retrieve_agent_output(source_output_id, query, section_ids, max_results, cursor, around, max_tokens)`.
  Offered only when something was omitted and the model catalogue does not say the model lacks tools. With backend retrieval
  off, omission requires the catalogue to say it **has** tools.
* Exact terms never use embeddings; concept queries use keyword ranking, plus semantic when configured.
* A failed exact lookup with other words in the query returns passages marked `related`; the status is `partial`, never
  `found`, when something asked for is not in the original.
* `section_ids=["all"]` pages through the whole original, bounded by the token budget and call limit (not the page limit).
* Every block carries output id, version, hash, step, section, character range, match type and query.
* Answers that are partial say so and give a cursor. Delivered ranges and query results are kept in the agent's session, so
  they survive a checkpoint and nothing is sent twice.

## Fallback

| Situation | Behaviour |
|---|---|
| Handoff invalid, original unreadable or differs from state | Full value |
| Requirement cannot be satisfied within the retrieval budget | Full value |
| Same, and the full value does not fit the context | Excerpt marked `INCOMPLETE` |
| Compaction model fails or replies badly | Full value (losslessly reduced) |
| An exact lookup fails | Keyword, then semantic, passages marked `related`; status `partial` |
| A named term no upstream value holds | The agent is told it is not mentioned and not to invent it |
| Nothing but shared words would justify the omission | Full value (`relevance_unverifiable`) |
| A requested figure is not located and the model has no tools | Full value (`required_information_not_located`) |
| A read key holds no value | The agent is told it is not available; completeness `incomplete` |
| The stored original is missing or altered | Full value from workflow state; completeness `unverified` |
| Value too large for the agent's context | The run fails explicitly in the budget check; nothing is cut |
| Retrieval of an original fails | The agent is told it is unavailable and not to guess |
| Contradicting values under one label | Both sent, and named |

## Checkpoint and resume

Effective settings are resolved at submission into `runs.config_snapshot.context`. Workflow state holds the output links and
`__context__.<step>` reports; agent session state holds retrieval grants and spending. Re-recording identical content creates
no new version. Runs submitted before this change use the worker's current settings.

## Orchestrations (Magentic)

A Magentic run shares one conversation: MAF broadcasts every participant's reply, whole, to every other participant. It crosses
the same boundary as a graph step's reads (`context/boundary.py`; the compactor is the one call both end in), so the delivery
modes, relevance guard, requirements, retrieval, fallbacks and settings above apply unchanged. Group Chat and Handoff do not
use it yet (`orchestrations.CONTEXT_DELIVERY`).

```
participant finishes a turn   ──► each text reply kept as an original (agent_output_versions + handoff), whether or not
                                  anyone is sent it
participant is about to run   ──► agent middleware (`ContextDeliveryMiddleware`) looks at this turn's new input:
   replies of OTHER participants     selected for the manager's instruction of this turn, like a graph dependency
   everything else                   as MAF built it: the task, the manager's plan and instruction, the participant's own
                                     words, tool calls and results
```

* A reply nothing is omitted from (small, `full` mode, whole-source task, fallback) is the very message MAF built. An excerpt
  replaces it with a delimited `<untrusted-data key="<author>.<digest>">` message; binding constraints and decisions stay.
* The key is the author plus a digest of the reply, so a resumed run names and grants exactly what it did before.
* What was omitted is retrievable with `retrieve_agent_output`. Grants accumulate across the participant's turns
  (`accumulate` on the grant); retrieval is authorised by the grant and by the version having been written in the same step.
* Observable: log `context_step_prepared` and run event `orchestration.context` (agent, replies, selected, original and
  delivered tokens, per reply strategy, omitted sections, completeness) per delivery.
* Checkpoint/resume: nothing is added to MAF's state. The selection is decided again from the stored originals, and a stored
  decision (same sources, task, settings) is reused; the grant is in the agent's checkpointed session.
* No migration: the existing tables hold the originals (`step_key` is the orchestration step).

Limits specific to this path: the manager always sees the full history; tool calls and results of other participants are still
broadcast as written; replies are not checked against the numbers they were given (`answer_check`), and `contextCheck`/
`context_step_completed` are graph-only; a participant's retrieval activity is journalled as tool events but not folded into
the delivery's completeness. Replay with a scripted model shows the same answers in `full`, `balanced` and `selective`; no
live-model accuracy or token saving has been measured.

## Configuration

All are environment variables (`CONTEXT_` + the name below, upper case). Those marked ● can also be set per project, agent or
step through `CONTEXT_OVERRIDES`. Precedence: global < project < agent < step; for parallel agents a switch set off wins.
There is no database column or screen for these (that would need a migration).

| Name | Default | ● | Effect |
|---|---|---|---|
| `delivery_mode` | balanced | ● | `full`, `balanced`, `selective` |
| `task_aware_compaction` | true | ● | Off: keep every classified item |
| `relevance_guard` | recoverable | ● | `semantic`, `recoverable`, `lexical` (see Delivery modes) |
| `compaction_enabled` | true | ● | Off: values sent as written |
| `compaction_strategy` | adaptive | ● | `adaptive`, `lossless`, `full` |
| `compaction_min_tokens` | 1000 | ● | Below: untouched |
| `compaction_select_min_tokens` | 0 | ● | Optional size floor for omission; 0: the net saving decides |
| `compaction_min_saving_ratio` | 0.2 | ● | Minimum net share saved |
| `compaction_min_saving_tokens` | 300 | ● | Minimum net tokens saved |
| `handoff_enabled` | true | ● | Off: lossless only |
| `handoff_generation` | auto | ● | `auto`, `deterministic`, `model` |
| `handoff_preserve_values` | true | ● | Keep numbers, dates and identifiers of relevant sections |
| `handoff_validation` | true | ● | Check the stored handoff against the original |
| `completeness_validation` | true | ● | Record requirements and check replies |
| `backend_retrieval_enabled` | true | ● | System-initiated retrieval |
| `retrieval_enabled` | true | ● | The model's retrieval tool |
| `retrieval_strategy` | hybrid | ● | `hybrid`, `keyword`, `exact` (the tool uses the project value) |
| `retrieval_budget_tokens` | 6000 | ● | Retrieved text per step (backend), and per agent (tool) |
| `retrieval_max_calls` | 6 | ● | Tool calls per step (also bounded by max turns − 2) |
| `retrieval_max_tokens_per_call` | 2000 | ● | Page size |
| `retrieval_max_pages` | 4 | ● | Pages per request |
| `retrieval_expected_ratio` | 0.15 | ● | Assumed share re-fetched, for the saving estimate |
| `full_output_fallback` | true | ● | Off: send an `INCOMPLETE` excerpt instead of the full value |

Global only: `compaction_overhead_margin` 1.5, `compaction_excerpt_chars` 400, `compaction_reserve_ratio` 0.2,
`compaction_shared_block_min_chars` 400, `compaction_dependency_budget_tokens`, `compaction_llm_configuration_id`,
`compaction_model`, `compaction_context_tokens`, `compaction_max_output_tokens` 1024, `retrieval_max_results` 4,
`retrieval_chunk_tokens` 500, `retrieval_embedding_llm_configuration_id`, `retrieval_embedding_model`,
`retrieval_min_similarity` 0.3, `tool_result_dedupe_min_chars` 500.

## Measurement

* `llm_call_usage`: provider-reported tokens for every model, compaction and embedding call.
* Step events `context` / `contextCheck`: strategy, estimated sizes, requirement statuses, retrieved ranges.
* Log and trace `context_run_summary` per run attempt: provider-reported totals, calls, tool calls, attempts, strategies,
  fallbacks, and estimates **in a separate object**.

## Known limits

* The sizes, savings and answer quality of task-aware delivery have not been measured.
* Relevance is lexical (plus embeddings where configured): a needed line that shares no word or section with the task, and is
  not binding, is omitted. It is retrievable, but an agent without tools only gets what the backend matched.
* Cue words and the whole-document test are English. Other scripts are sent whole unless a model classifies them.
* Without an embedding or compaction model, a model with tools is trusted to fetch what shared words missed.
* A resumed process loses the record of retrievals an agent made before the resume only if the agent had already finished;
  the run's `tool.*` events still hold them.
* The reply check looks up numbers only. A calculated figure is reported `unverified`; claims in words are not checked.
* Contradictions are detected only for `label: number` lines.
