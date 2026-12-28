# AI Workspace: workflow execution and document ingestion

> **Superseded for documents (2026-11-06, updated 2026-11-10).** Attached documents are now
> uploaded straight to the hosted RAG API under the active project, with a key the backend hands
> to signed-in users, and the run starts afterwards with no files.
> The instruction lists the document ids, and agents read the documents through their
> `rag_search` tool (RAG `/v1/chat`) when the task needs it. The frontend no longer retrieves or
> sends passages. Contract and asks: `docs/backend-api-gap-analysis.md`, update 2026-11-10. The
> analysis below is kept for history.

Status as of 2026-11-02. Sources: the hosted backend's `swagger/v1/swagger.json`, the local Document
Ingestion API's `/openapi.json` (served at `http://localhost:8080/docs`), and the backend's
`ExecutionController` / `Workflow.cs` on `origin/main`. Nothing below was exercised against an
authenticated backend; see "What was verified".

## What Send does today

```
Send
 ├─ composer validates: prompt, active project, selected workflow; documents only if the document services exist
 ├─ (with documents) ingest -> wait until indexed -> retrieve for the instruction -> one text/plain context file
 └─ POST /api/v1/projects/{projectId}/runs           multipart: WorkflowId, Instruction, Files (the context file, if any)
     └─ 202 RunResponse { id, status, currentStep, ... }          the run id is kept from here on
        GET  /api/v1/projects/{projectId}/runs/{runId}            until status is terminal (2 s apart, no deadline)
        GET  /api/v1/projects/{projectId}/runs/{runId}/journal    (after/limit, paged until empty) -> result, or why it stopped
        GET  /api/v1/projects/{projectId}/runs/{runId}/artifacts                 -> generated files
        GET  .../artifacts/{artifactId}/content                                  -> "Download <file>" button (on click)
        POST /api/v1/projects/{projectId}/runs/{runId}/resume                    -> "Resume" button on an Interrupted run
     └─ the result (or the reason there is none) is posted as an assistant message
```

- `projectId` is the active project's id; `WorkflowId` is the id of the workflow chosen from the
  suggestions under the chat box (a project with exactly one enabled workflow needs no choosing).
- The wait is for the outcome, not progress tracking: nothing is shown while the run is
  `Pending`/`Running`/`Cancelling` except "Running your workflow…". There is **no deadline**: the wait
  ends on a terminal status, a non-transient error, or "New chat". Requests never overlap (each poll is
  awaited before the next delay starts). While the server cannot be reached (network error, 5xx) the poll
  backs off from 2 s up to 30 s and keeps going; a 202 with no body means "nothing new yet".
- Statuses (case-insensitive, from the backend's `RunStatus`): `Pending`, `Running`, `Cancelling` keep
  the wait going. `Completed`/`Succeeded`, `Failed`, `Cancelled`, `Interrupted` and `AwaitingApproval` end it.
  Anything else is reported as an unknown status rather than guessed at.
- Result = the workflow variables (`state`) of the last `StepCompleted` journal entry (a single
  variable is shown as is, several are shown under their names). An agent's reply lands in the step's
  **output variable** (the step's `writes`, set in the workflow builder); a blank output variable relies
  on the backend's default output key, and without one the reply is dropped and the run shows the
  "returned no output" message. Generated files are the run's artifacts
  except those under `uploads/` (inputs); each gets a download button, labelled "(partial)" when the
  artifact's `partial` flag is set. Artifact bytes are fetched with the person's credentials and saved
  under the last segment of the artifact `key`.
- **Failed**: the journal is read for `RunFailed.data.code`, the run's `currentStep`, and any output
  produced before the stop; partial files are offered. "Try again" starts a new run (on the click).
- **Interrupted**: same report, plus **Resume**. Resume `POST`s to the same run and then polls that run
  to a terminal status; no new run is created. A refused resume (e.g. 409) is shown and Resume stays
  available. While a resume is in flight, Send and Resume are disabled and the message stops offering it.
- `AwaitingApproval` stops the wait with an explanation: the backend declares the status but has no
  approval endpoint.
- Creating a run is never retried automatically, and neither is the resume request. A run that is
  known to exist but whose polling failed for a non-transient reason ends with "…was not cancelled and may
  still be running" and no retry, so a second run is not started on top of it.
- "New chat" stops waiting (aborts the in-flight request). It does not cancel the run on the server.

## Documents: pipeline built, services not connected

The workspace follows `attach -> ingest -> (indexed) -> retrieve -> context -> run -> output`, in
`features/aiWorkspace/documents/`:

- `documentPipeline.ts` defines the two **ports** (`DocumentIngestionService`,
  `DocumentRetrievalService`) and `prepareDocumentContext`, which runs ingestion to completion, then
  retrieval for the person's instruction, and turns the passages into one `text/plain`
  `retrieved-document-context.txt`. That file is what the run request carries in `Files`, the run API's
  only supported way to give a workflow context. The raw documents are never sent to the run.
- Unavailable services, ingestion failure, fewer documents ingested than attached, retrieval failure and
  **empty retrieval** each stop the send with a message in the chat; no run is started. Nothing is skipped
  silently.
- `documentServices.ts` is the registry (`registerDocumentServices`). **Nothing registers services yet**,
  so `getDocumentServices()` is `null`, and Send refuses attachments with the existing explanation.
  Prompt-only runs are unaffected.

**Awaiting hosted APIs.** There are no ingestion/retrieval endpoints in the backend swagger, and the
local ingestion API's documented contract cannot be called from a browser as it stands (below). To
connect them: write one adapter per port (using `apiRequest` conventions and a base URL from the
environment, e.g. new `VITE_` variables), call `registerDocumentServices` at startup. The thunk, validation
and run request already follow the registry. Not done here because endpoint URLs, payloads, job statuses
and authentication would have to be invented.

## Why the local Ingestion API is not wired directly

The two APIs cannot be chained from the browser with their current contracts.

### Ingestion API (as documented)

| Fact                                                                                                         | Source                                                         |
| ------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------- |
| Auth is `HTTPBearer` described as "The API key from `INGEST_API_KEY`": one shared server key                 | `components.securitySchemes`                                   |
| Accepts **PDF and DOCX only**                                                                                | `POST /v1/documents` (`file`: "PDF or DOCX file")              |
| Asynchronous: `202 SubmitResponse { document_id, version_id, version_no, job_id, status, status_url }`       | `POST /v1/documents`; `?wait=` (0–3600 s) can hold the request |
| Processing state is read from `GET /v1/jobs/{job_id}`                                                        | `JobResponse.stages[]`                                         |
| Retrieval is `POST /retrieval/search { query, top_k, generate }` → `results[]` with `text`, `document_id`... | `RetrievalRequest`                                             |
| No project, tenant or user concept; **retrieval cannot be limited to given documents**                       | `RetrievalRequest` has no filter                               |
| No CORS: a browser preflight gets `405 method not allowed`                                                   | observed on `http://localhost:8080`                            |
| Unauthenticated calls get `401`                                                                              | observed                                                       |

### Execution API (as hosted)

| Fact                                                                                                                      | Source                                               |
| ------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------- |
| `POST /projects/{projectId}/runs` is multipart: `WorkflowId`, `Instruction`, optional `Files[]`                           | swagger, `StartRunFormRequest`                       |
| `Files` must be non-empty `text/plain`, `application/json` or `text/csv`, 10 MiB combined; anything else is a 400         | `ExecutionController.Start`                          |
| Uploaded files are read as UTF-8 text and put in the agents' prompt as `Document: <name>\n<text>`                         | `Workflow.cs`                                        |
| No field for retrieved chunks, document ids or citations; `RunResponse` has only `id, projectId, workflowId, status, ...` | swagger                                              |
| No single "answer" field; output is only in journal `StepCompleted.data.state` (JSON map of workflow variables)           | `Workflow.cs` (`StateEvent`), `JournalResponse.data` |

### The gaps

1. **Secret in the browser.** Calling ingestion from the frontend needs `INGEST_API_KEY`, a shared
   service key. A `VITE_` variable is public, so it cannot live in the frontend. The platform's Entra
   token is not accepted by ingestion.
2. **No CORS** on ingestion, so the browser cannot call it at all.
3. **Retrieval is not scoped.** `POST /retrieval/search` searches everything ingested by anyone. Filtering
   the response by `document_id` in the browser would not stop other people's text from being returned
   to it, and `top_k` could be filled entirely by other documents so the upload's own chunks never appear.
4. **File types do not overlap.** The chat box allows `.pdf .doc .docx .txt .md .csv .xlsx .png .jpg .jpeg`;
   ingestion takes only PDF/DOCX; runs take only txt/json/csv. `.doc`, `.xlsx` and images have nowhere to go.
5. **No result field** on a run (the workspace reads it from the journal, which is workflow-defined).

### Minimum change (recommended): let the backend do ingestion

Keep the browser talking to one API. The C# backend already holds service credentials and project
authorization, and ingestion was built to sit behind it.

`POST /api/v1/projects/{projectId}/runs`: same multipart request, `Files` may also contain PDF/DOCX.
For those files the backend calls ingestion with its own key, waits for the job (`?wait=`), retrieves
the document's own content, and gives it to the agents the way it already gives them uploaded text.

Ingestion needs one addition so that retrieval can be limited to what was just uploaded:

```http
POST /retrieval/search
{
  "query": "<the run's Instruction>",
  "top_k": 8,
  "document_ids": ["3f2b1c7e-0d54-4a53-9a55-6c1d9f1f6a10"],
  "version_ids":  ["9a0e6d2b-6f0e-4d6c-8b0b-0f7a2a54c5aa"]
}
```

Response stays `RetrievalResponse` (`results[].text`, `page_start`, `section_path`, `original_filename`...).
The frontend then needs no change besides lifting the attachment block: it already has the files, and the
run endpoint is the same.

Runs also need a result the UI does not have to guess:

```http
GET /api/v1/projects/{projectId}/runs/{runId}/result
200 { "status": "Completed", "output": "Final answer text", "outputs": { "answer": "Final answer text" } }
```

### Alternative: the frontend orchestrates (not recommended)

Possible only if all of these change on the ingestion side: accept the platform's Entra bearer token (or
short-lived scoped tokens) instead of `INGEST_API_KEY`; allow the frontend origin in CORS; add the
document/version filter above plus per-user or per-project ownership. Then the flow would be
`POST /v1/documents?wait=…` → `GET /v1/jobs/{id}` until finished → `POST /retrieval/search` with the
filter → send the assembled chunks as a `text/plain` file in the run's existing `Files` field (a
supported context mechanism; no run API change). The ingestion base URL would be a new
`VITE_INGESTION_API_BASE_URL`. None of this is built, because none of it could be run or tested.

## What was verified

- Both specs were read in full for the endpoints above; the hosted backend's controller code was read on
  `origin/main` to confirm what `Files` accepts and where results land.
- Unauthenticated requests to the hosted run endpoint and to local retrieval return `401`; local ingestion
  answers a CORS preflight with `405`.
- **No authenticated call to the hosted backend was made** (no Entra token available), so the run flow is
  verified against MSW handlers that follow the spec, not against the live service. The first real run
  should confirm: the `WorkflowId` form value is the workflow's GUID, `status` strings are PascalCase, and
  `StepCompleted.data.state` is the JSON map described above.
- 2026-11-02 swagger re-read: `JournalResponse.type` is a free string and `data` a string map, so the
  event names the workspace relies on (`StepCompleted` with `data.state`, `RunFailed` with `data.code`)
  come from the backend source, not the spec. `POST .../resume` is documented only as returning
  `RunResponse`; `GET .../artifacts/{artifactId}/content` has no documented response body or media type
  (the workspace saves the bytes and labels them with `ArtifactResponse.contentType`); the swagger lists
  `200` for the run endpoints while the controller answers `202`, and both are handled. The exact
  semantics of `Interrupted` (what causes it, whether a resumed run's first response is already
  `Running`) are not documented; a resume response that still says `Interrupted` is taken at its word.
  None of this was exercised against the live backend.
- No document was sent to the local ingestion API.
