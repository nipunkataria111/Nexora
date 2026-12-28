# AI Workspace

A chat-style assistant. The user picks one of the project's workflows, describes a task, and the
workspace runs it and posts the result in the conversation.

## The execution view (Figma 316:5, 316:1275, 316:2545, 316:3844)

The screen is a conversation column beside the **Agent Workflow** panel. It renders any run: the
steps, agents, statuses and times come from the workflow definition, the run and its journal, so a
3-step and a 15-step workflow use the same components.

| Layer      | Where                                                                                                                |
| ---------- | -------------------------------------------------------------------------------------------------------------------- |
| Landing    | `components/WorkspaceLanding`: the centred greeting, chat box and the project's workflows, before anything is sent   |
| Screen     | `components/WorkspaceScreen` (presentational: `ChatThread`, composer dock, panel)                                    |
| Container  | `components/AiWorkspaceView` + `hooks/useAiWorkspace` (real data) and `fixtures/` (development only, see below)      |
| View model | `runView/deriveRunView.ts` turns `TrackedRun` (Redux: run snapshot, journal, workflow definition) into `RunView`     |
| Thread     | `thread/buildThread.ts` turns messages + `RunView`s into typed `ThreadItem`s (run card, summary, questions, results) |
| Progress   | SignalR events update both the activity timeline and run journal state; status reads detect waiting/terminal phases  |
| Boundaries | `services/requirementsService.ts`: a pending-backend adapter that refuses honestly                                   |

`AiWorkspaceView` shows the landing until a message is sent, then switches to `WorkspaceScreen` (the top bar gains the
search box and the chat box moves under the conversation). The chat box (`ChatComposer`) is the same in both; the project
is chosen in the top bar only.

There is no page header in the workflow view, and **New chat** sits in the Agent Workflow panel's header. A run is a
collapsible card in the conversation (`components/ExecutionCard`), right under the message that started it, followed by
a recap (`thread/executionSummary.ts`, only once the run is over) and its documents and footer
(`components/GeneratedDocuments`, `components/ExecutionFooter`). Between Send and the backend accepting the run (`pendingRun` in the store), the card and the
panel already show the workflow's steps, queued, with their agents (`derivePendingRunView`, phase `starting`); the same
steps carry on with the run's progress.

Rules that keep it generic: no workflow, step, agent or status name is written in a component;
display wording lives in `runView/runViewDisplay.ts` and `thread/workspaceCopy.ts`; sizes, colours
and spacing are tokens in `styles/_tokens.scss`.

**What is real and what waits for the backend** is listed in
[`docs/backend-integration-gaps.md`](../../../docs/backend-integration-gaps.md). In short: progress,
cancel, logs (the run journal), results, downloads, approving tool calls and answering agents work;
saving an edited requirement and the top-bar search say they are unavailable instead of pretending.

**Simulated development scenarios.** In development builds only, `/ai-workspace?fixture=<name>`
renders one Figma frame from `fixtures/figmaReferenceScenarios.ts` (`awaiting-input`,
`awaiting-input-with-search`, `running`, `completed`) through the real `WorkspaceScreen`. They are
labelled on screen, never reach the platform, and are not part of production builds.

## Sending a message (the real flow)

Send runs the message through the **selected workflow of the active project** on the backend and posts the
result. It is implemented by `submitRequest` / `resumeInterruptedRun` (`store/aiWorkspaceThunks.ts`),
`services/workflowRunExecutor.ts` and `api/runsApi.ts`:

1. `submitValidation.ts` checks, in the composer and again in the thunk: a project is active, a workflow is
   chosen (a project with one enabled workflow needs no choosing), and a document is attached only if the
   document services exist (`documents/documentServices.ts`).
2. With documents (PDF or DOCX): `documents/documentPipeline.ts` uploads them to the RAG API under the active
   project (`documents/ragDocumentIngestion.ts`, key from `src/api/ragApiKey.ts`) and waits until every one is
   indexed. Meanwhile the chat shows a "Preparing your documents" card (`components/DocumentProgressCard`):
   for each file, its size, a phase badge (Uploading, Queued, Processing, Ready, Failed), a progress bar, what
   it is doing now, and its steps (Upload, then every stage the RAG job lists with its state, then Ready), with
   an "N of M ready" count. The run's instruction then lists the documents'
   names and `document_id`s under "Attached documents:", after the request as typed, and nothing else: how the
   agents use them is up to their skills and the tools mapped to them (a RAG search tool, if mapped): the app
   never adds a tool to an agent or tells it which tool to use. **The browser never
   queries the documents**; only agents do. Every later
   message in the same conversation (and project) runs the workflow again with those documents listed (new
   attachments are uploaded first and added). "New chat" forgets them. The documents are not sent with the run.
3. `POST /projects/{projectId}/runs` (multipart `WorkflowId`, `Instruction`), then `GET .../runs/{runId}`
   until the run is terminal (a run in `AwaitingApproval` or `AwaitingInput` is followed through the wait; see HITL below) (no deadline; transient errors back off and continue), then `GET .../journal` and
   `GET .../artifacts` for the result.
4. The result, or why there is none, is one assistant message. Generated files get download buttons
   (`services/artifactDownload.ts`).
   **Resume.** Whether a stopped run (`Failed` or `Interrupted`) can be continued is the backend's answer, never the
   frontend's guess: `RunResponse.canResume` (with `resumeReason` and `failureCode`; the same fields come with every row of
   `GET .../workflows/{id}/runs`). The run is then offered **Resume** (`POST .../resume`, the same run, polled to the end:
   the backend continues from the step it stopped at with the state completed steps left, so they are not run again;
   no separate permission: whoever holds `run.start` in the project may resume). A failed run offers **Resume next to Try again**; Try again starts a new run, by the person's
   choice, and never resumes. A run the backend says cannot be resumed shows why in words (`services/runResume.ts` words the
   `resumeReason` codes, and a code it does not know is shown as a general sentence, never raw) and offers Try again only. A
   backend that does not send `canResume` is read as "cannot resume". A failure code such as `provider.http.504` only
   changes the wording of the message ("The model provider timed out during Challenger. Your completed work is saved.").
   A 202 without a body shows the run as pending; the failed step shows **Retrying** until it completes.
   **Resume is refused** in words, never with the backend's text: no `run.start` permission (the button is disabled with a
   reason, and a 403 is explained) keeps Resume; `run.not_resumable` (409) re-reads the run, explains its `resumeReason` and
   stops offering Resume; `run.already_running` (409) follows the run that someone else resumed; a lost connection keeps
   Resume. A second click while the request is in flight is ignored. A new run is never started for a resume. Coming back
   to the workspace re-reads each run offered for resuming (`checkResumeOffers`, one `GET` per offer) and follows one that
   has moved on instead of offering Resume again. The History page offers the same **Resume** on its run list
   (`features/history`), for the listed run, with the same permission, wording and refusals. A run
   resumed there then runs here (`followResumedRun`): the conversation gains what it was asked and the run, with the
   steps already done shown as done (their live activity comes from the journal), and follow-ups go to its workflow
   with its documents. History does not resume while the workspace is busy with another request, as one run is
   followed at a time.
   While waiting the chat shows "Running your workflow…" with the run's **live activity** (below).

**Presenting the result.** Every assistant message goes through `components/WorkflowOutput`, which asks
`outputFormat.ts` how to show the text from its content alone (no workflow-specific rules): Markdown
(GFM: headings, lists, tables, quotes, links, code) is rendered by `MarkdownContent`, a JSON response is laid
out as a code block, and anything else is shown exactly as written. Output is rendered as React elements
(`react-markdown`), never injected as HTML: raw HTML stays text, links open in a new tab and only with safe
protocols, and images are not fetched. A message flagged `isWorkflowOutput` (a run's result, not a notice or
error) is shown in a card with **Copy** and a **Download** menu (PDF, or the output's own format: .md, .json or
.txt); code blocks have their own Copy. The source download and Copy use the original text, with JSON laid out
readably. A result taller than the folded height (`$ai-output-collapsed-height`) is folded with a fade and a
**Show more** button; the body is always capped while folded, and `useIsClipped` checks whether that cap cut
anything off. **PDF** (`services/outputPdf.ts`) saves in one click: the full output, folded or not, is laid out
at paper width off-screen, drawn with `html2canvas` and paged with `jspdf`, breaking between blocks rather than
through lines. Both libraries load only when a PDF is asked for. The pages are images, so the PDF text cannot be
selected or searched.

**Live activity** (`liveActivity/`, `components/RunActivity/`): once the run exists, its events are followed
through a `RunEventSource` (`liveActivity/runEventSource.ts`, registered in `main.tsx`) and shown per agent:
status, skills (the agent's configured skills from the agents store, plus any the events name), tool calls, output,
and a timeline of every event. After the run the same activity stays under the reply ("Show workflow activity").

- **Authenticated hub** (`liveActivity/signalRRunEventSource.ts`): one SignalR connection per run, to
  `/hubs/workflows`, using the identity provider's current API token. The server authorizes
  `SubscribeRun(projectId, runId)`; the browser never creates group names. Events are filtered by
  project and run, deduplicated by `eventId` and applied by `sequence`. On reconnect, the client
  subscribes again and merges `GET /api/v1/projects/{projectId}/runs/{runId}/journal?after={lastSequence}`.
  Connections and handlers are removed when following ends. `VITE_WORKFLOW_HUB_URL` overrides the
  hub URL; otherwise it is derived from the API origin.
- Live progress is not journal-polled. The run endpoint is still read while following so the UI can
  recognize terminal status and load the durable result and artifacts; the full journal is read for
  reconnect recovery and final result construction.
- **Filled in from the journal at the end:** the journal the executor reads for the run's result (`onJournal`, no extra
  request) is added to the activity, so events the stream missed (taken off the shared queue by another reader, or sent
  after following stopped) still show in the record under the reply; a step that never "completed" in the stream no
  longer stays Running.
- Each agent is shown as labelled rows: **Input**, **Skills**, one **Tool Call:** line per call, and **Output**.
  - **Output** is only what the agent's step wrote: a step's `state` holds every earlier step's variables too, so the
    output is the variables its completion added or changed (or its own `output` field, when it sends one).
  - **Input**: the first agent's is the message the person sent; an agent that started after the previous one
    finished (sequential) gets only that agent's output; agents running alongside each other share an input. Outputs
    only reach the next agent through the workflow steps' `reads`/`writes`, which the workflow builder fills in on
    save (`buildStepDtos`).
- **The reply** is the last agent's output only, worked out the same way from the journal (`readLastStepOutput` in
  the executor); several variables written by that step are shown under their names.
- While the panel is empty it says why: messages read from the stream that belonged to other runs, the stream's
  error, or that the journal is being shown instead.
- Only `StepCompleted` is a known event type, so `liveActivity/runActivity.ts` classifies `eventType` by meaning
  (run/step/agent/tool/skill × started/completed/failed); anything else is still listed in the timeline.
- **Tool calls**: besides tool events, any event may list calls in `data.toolCalls` (an array or a JSON string, or
  inside the step's `state`). Each entry's name (`name`/`toolName`/`function.name`), status (`status`, `success`,
  `error`), `arguments`, `result`, `error` and `durationMs` are shown; arguments and result expand under the call.
- An agent that completes without reporting a tool call says "No tool calls reported." If agents never show
  `rag_search`, the backend runtime isn't calling it (check the agent's `tools` and `maxToolCalls`).
- **Tokens and time taken** are read from any event (or its step's `state`): a `usage` / `tokenUsage` object (or JSON
  string) or flat counts (`inputTokens`/`promptTokens`, `outputTokens`/`completionTokens`, `totalTokens`, also
  snake_case); time as `durationMs`/`elapsedMs`/`latencyMs`, `durationSeconds`, or `duration` as ms, a .NET TimeSpan
  (`00:00:04.2`) or ISO 8601 (`PT4.2S`); and `model`. An agent shows what its completion reports, else the sum of
  its other events, and its time from its first event to its completion; the workflow shows its total and its time
  from first to last event. Journal entries keep numbers and objects (as text) and their `timestamp` for this.
- A step whose events name no agent is matched to its agent by `stepId`, else shown as "Workflow step <id>". Skills
  the agent response lists only by id are named from the skill library (`GET /skills`, once).
- An agent's output is markdown; `components/OutputMarkdown` renders headings, lists, tables, code and bold as
  React elements (never as HTML).
- Following never fails the request: a failing stream is reported once and the run's result is shown as usual.

**Approvals and questions for a person (HITL)** (`approvals/`, `humanInput/`,
`components/ApprovalRequestCard/`, `components/InputRequestCard/`).

- **Waiting for a person.** A run in `AwaitingApproval` or `AwaitingInput` is still followed:
  polling continues through the wait.
- **What is open.** Open requests are read from the run's journal:
  - **approvals:** an `ApprovalRequested` (`data.approvalId`) without an `ApprovalDecided`;
  - **questions** asked through the agents' `ask_human`: a `HumanInputRequested` (`data.inputId`)
    without a `HumanInputProvided`.
  - Agents running in parallel may each ask, so there can be several cards. Only the run on screen
    offers them.
- **Only the current attempt asks.** A question or approval from an attempt that ended (its step failed, or the run
  stopped or was resumed) is no longer shown or answered: the journal never closes it, and the resumed run asks again
  (`humanInput/endedAttemptRequests.ts`).
- **Where requests show.** Right under the agent that asked, in the live activity
  (`components/RunActivity/HumanRequests.tsx`), matched by `agentId`. A request without one goes to
  the agent at work, and one matching no listed agent goes under the agent list. Only when no live
  activity is shown do they appear as cards in the conversation instead.
- **Approvals.**
  - Each request shows the tool, its arguments (indented when JSON) and an optional comment.
  - **Approve** or **Reject** posts `{ approved, approveAllForRun: false, comment }` to
    `POST …/runs/{runId}/approvals/{approvalId}` (`decideToolCall`).
  - **Approve all for this run** posts `approveAllForRun: true`. The backend approves the other
    waiting requests and every later tool call of the run itself (`ApprovalAutoApproved`, counted as
    decided). Its reply lists what it approved (`approvedRequestIds`), so those close at once.
    Destructive tools and questions still wait for a person, and the choice ends with the run.
- **Questions.**
  - The question is shown in bold, with its context, above its own answer box.
  - `HumanInputRequested` may carry `options` (a JSON-encoded list), `allowMultiple` ("true"/"false")
    and `maxSelections` (a number), from the agent's `ask_human` call. Options show as radio buttons
    ("Choose an answer"), or as checkboxes ("Choose up to N") when `allowMultiple` is "true"; at the
    limit the other boxes are disabled. An event without `allowMultiple` falls back to its question's
    wording ("choose up to 2"). Without options, only the text box shows.
  - The text box ("Add details or write your own answer") takes a custom answer or more context. A
    choice, some text or an attached document is needed; none of them is required on its own.
  - **Documents.** The form's attach button (and the message box's, when it replies) takes PDF and
    DOCX files, several at once, with the same limits as a run (5 files, 10 MB each). On submit they
    are ingested into RAG under the run's project (the same pipeline as a run's attachments) and the
    answer is posted only once all are indexed. Its `response` is the text followed by
    "Attached documents:" and a `- <name> (document_id: <id>)` line per file, for the agent's
    `rag_search`; documents alone send just that list. They also join the conversation's documents.
    If ingestion fails nothing is sent and the form keeps everything; a retry after a refused answer
    reuses the documents already indexed. The record shows "Attached: …" after the person's text.
  - The answer posts `{ selectedOptions, response }` to `POST …/runs/{runId}/inputs/{inputId}`
    (`submitRunInput`): the picks in the order offered, and the text or null. A text-only answer
    (also a reply from the message box) sends `selectedOptions: []`. On success the form closes and
    the picks and text show with the agent.
  - Refused as not found or invalid: the run and its journal are read again. If the question is no
    longer waiting, its form is removed with a note, and the run is followed on. Otherwise (and on a
    network error) the form keeps the answer and shows the error, to try again.
  - While a question is open, the message box replies to the oldest one.
- **While the run waits** for an approval or an answer, the agent that asked stays "running" in the
  activity; only a run that has ended marks agents still at work as completed or failed.
- **After a response.**
  - It is recorded locally, so its request closes before the journal catches up.
  - The decision or answer is shown with its agent as **Approval:** or **Your answer:**
    (`liveActivity.responses`), and kept with the run's activity under the result
    (`humanResponses`). It's only a chat message when there is no activity to show it in.
  - "…is continuing" shows until the backend moves on.
- **Refusals.** A refusal shows on the card, which stays open. A 403 means the user lacks the
  project's `run.approve` or `run.input` permission.
- **Before a request arrives.** A waiting run with no open request yet says it is waiting for a
  person.
- **"Respond in chat"** in the panel jumps to the first open approval or question, else the message
  box.
- **Setting up approval.** Approval is a tool setting (`requiresApproval` on `UpdateToolRequest`).
  The agent form's **Requires approval** checkbox saves it on the agent's mapped tools (only those
  whose setting changes), so it applies to every agent that uses those tools. Skills no longer
  carry approval: `UpdateSkillRequest` rejects `requiresApproval` and `requiredTools`.
- **Limit.** A backend restart during a wait leaves the run waiting for good; it can only be
  cancelled.

See [`docs/backend-api-gap-analysis.md`](../../../docs/backend-api-gap-analysis.md), update 2026-11-12.

**Documents** go to RAG in one request: `POST /v1/documents` for one file, `POST /v1/documents/batch` (one `file` part
per file, per-file `accepted`/`rejected` items; any rejected file stops the run, naming each and why) for several, both
multipart with `project_id`. Each job is then followed with `GET /v1/jobs/{job_id}` (RAG has no batch job status), with
the key from `GET /auth/rag-api-key` (fetched on the first upload, kept in memory only). The mock API
(`src/test/mocks/ragHandlers.ts`) implements both. See
[`docs/backend-api-gap-analysis.md`](../../../docs/backend-api-gap-analysis.md), update 2026-11-10.

Everything below this point describes the earlier simulated prototype (`mock/`, `services/aiWorkspaceService.ts`,
the mock execution engine, approval decisions). Its UI components were removed when the execution view
replaced them; the store, thunks, mock service and their unit tests are kept, but **nothing on screen
calls them**: `retryRun` and `submitApprovalDecision` are unused and can be deleted together with `mock/`,
the intent classifier and the workflow resolver once the team agrees.

## Layout

| Path                              | Responsibility                                                                                                                                                                                                                                                                                                                                                                                 |
| --------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `types.ts`                        | Domain types and the service contract's input/output shapes                                                                                                                                                                                                                                                                                                                                    |
| `services/aiWorkspaceService.ts`  | **The API boundary.** `AiWorkspaceService` interface plus the mock implementation                                                                                                                                                                                                                                                                                                              |
| `services/intentClassifier.ts`    | Replaceable request → tasks classifier (rule-based stand-in)                                                                                                                                                                                                                                                                                                                                   |
| `services/workflowResolver.ts`    | Picks or chains catalog workflows for a set of tasks                                                                                                                                                                                                                                                                                                                                           |
| `services/mockExecutionEngine.ts` | Deterministic run simulation; the only place a real timer is created                                                                                                                                                                                                                                                                                                                           |
| `mock/`                           | Mock agents and workflow catalog (steps, agents, approval gates, outputs)                                                                                                                                                                                                                                                                                                                      |
| `store/`                          | Redux slice (conversation + runs) and thunks (the only code that calls the service)                                                                                                                                                                                                                                                                                                            |
| `hooks/`                          | `useAiWorkspace`, `useChatComposer`, `useStickToLatest`                                                                                                                                                                                                                                                                                                                                        |
| `components/`                     | Chat: `ChatComposer`, `ChatMessage`, `FileAttachment`, `ChatThread`, `WorkflowSelector`, `WorkflowAvailability`. Execution: `WorkflowExecutionCard`, `WorkflowTimeline`, `WorkflowStep`, `AgentStatus`, `StatusIcon`. Review: `HITLApprovalCard`. Result: `AnalysisResult`, `MetricCard`, `AttentionPanel`, `GeneratedDeliverables`. Output: `WorkflowOutput`, `MarkdownContent`, `CopyButton` |

## How a turn flows

1. `submitRequest` records the user's message and calls `service.interpretRequest`.
2. A matched workflow starts with `service.startRun`; progress arrives as `RunEvent`s that the slice
   reduces into the run shown by `WorkflowProgress`.
3. A step with an `approval` config emits `approval_requested` and the run stops. The step gets a
   _review round_; `HITLApprovalCard` (nested in the run's execution card) shows why a person is needed,
   a preview of the output and the actions. Nothing further happens until the user decides.
4. `submitApprovalDecision` calls `service.resolveApproval` and records the decision on that round.
   Approve completes the step and carries on, Request changes redoes the step and asks again (a new
   round, revision +1), Reject fails the step (retry keeps the earlier rounds). A step's rounds are its
   **review history**, shown on one card, not as separate conversation messages.
5. `run_completed` adds a result message that points at the run; `AnalysisResult` renders the workflow's
   structured `outputs` (summary, key figures, attention items, deliverables, next actions).

Workflows are data: any number of steps and agents, with any step able to carry an approval gate
(`WorkflowStepDefinition.approval`, including which decisions are offered). Nothing in the UI assumes a
particular workflow.

## Replacing the mock with a backend

Only `aiWorkspaceService` needs a real implementation; `store/`, `hooks/` and `components/` do not
change. Swap the export at the bottom of `services/aiWorkspaceService.ts`.

| Method                            | Backend responsibility                                                                                                |
| --------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| `interpretRequest(input)`         | Classify the request (and attachments) and return a `WorkflowDefinition` with its agents and steps, or ask to clarify |
| `startRun(input, onEvent)`        | Start or resume (`fromStepIndex`) a run and stream `RunEvent`s (SSE/WebSocket); report failures as events             |
| `resolveApproval(input, onEvent)` | Record the decision and stream the events that follow; throw `AppError("NOT_FOUND")` for an unknown run               |

Result sections are data-driven: an empty `attention` or `deliverables` list simply hides that section,
and a deliverable only appears if it carries `preview` content, so the UI never lists files that do not
exist. Durations are shown only when every step reported one.

Run every response through the guard helpers in `utils/guards.ts` at that boundary (see Coding
Standards §5.3). Attachments are currently metadata only (`AttachmentSummary`); a real upload endpoint
would be added to the service and called from `submitRequest`.

## Assumptions

- One run is active at a time; sending is blocked while a request is interpreting, running, or paused
  for approval. "New chat" cancels and clears everything.
- Earlier runs stay in the conversation with their final state; only the latest result offers next steps.
- Attachments: up to 5 files, 10 MB each; `.pdf .doc .docx .txt .md .csv .xlsx .png .jpg .jpeg`. A file's
  name takes part in workflow selection (so `PRD_v2.pdf` alone selects Analyze PRD). Images, PDFs and
  text files get a preview link via an object URL, released on removal, "New chat" or unmount.
- The mock fails the middle step once when a request contains "simulate failure", so recovery can be tried.
- Conversation state is held in Redux for the session only and is cleared when the session ends.

## Choosing the workflow

The selector beside the project in the chat box offers **Auto** (the default) and the active
project's runnable workflows, as the backend lists them for the signed-in person.

- **A workflow chosen:** that workflow runs (`POST /projects/{projectId}/runs`).
- **Auto:** `POST /projects/{projectId}/workflow-routing` first says which workflow fits the
  request; the run is then started exactly as above. When none fits, nothing runs and the
  conversation says why; Try again sends the same message with whatever is selected then.

The code is in `routing/`, `hooks/useWorkflowSelection.ts` and `components/WorkflowSelector/`.
