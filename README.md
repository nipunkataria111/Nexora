# NEXORA

NEXORA is a workspace for building and running AI agent workflows with controls around them. A team describes its agents,
connects them into a workflow, runs it on the model provider of its choice, and can see and limit what every run did.

![The AI Workspace after a run](docs/images/workspace.png)

## What it does

- **Agents and skills:** instructions, model, limits and reusable skill documents, per project.
- **Workflows:** a visual builder for sequential, concurrent, group chat, handoff and Magentic workflows, with routing and bounded loops.
- **People in the loop:** a run can stop to ask a question or wait for approval of a tool call, then resume where it stopped.
- **Four kinds of model provider:** Anthropic, OpenAI-compatible, Azure OpenAI and Ollama.
- **Tools and integrations:** REST tools and MCP servers, called through one permission and network gate.
- **Control:** roles and permissions per project, system limits on tokens, turns and tool calls, encrypted credentials, an audit log.

## Try it on Windows

You need [PostgreSQL](https://www.postgresql.org/download/) 16 or later on port 5432, [uv](https://docs.astral.sh/uv/) and
[Node.js](https://nodejs.org/) 22. No Microsoft account and no Docker.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup-local.ps1    # once; asks for your PostgreSQL password
powershell -ExecutionPolicy Bypass -File scripts\start-local.ps1    # then open http://localhost:5173
```

Choose **Sign in as demo user**. [docs/REVIEWER_GUIDE.md](docs/REVIEWER_GUIDE.md) has the full walkthrough, including how to add a
model so that workflows can run. To work on the code, see [docs/SETUP.md](docs/SETUP.md).

## Where things are

| Folder          | What it is                                                                                                         |
| --------------- | ------------------------------------------------------------------------------------------------------------------ |
| `backend/`      | FastAPI API and worker (Python 3.12, PostgreSQL, Microsoft Agent Framework). The Python package is called `nexus`. |
| `frontend/`     | React and TypeScript (Vite) user interface                                                                         |
| `scripts/`      | Local setup and start scripts                                                                                      |
| `docs/`         | [Reviewer guide](docs/REVIEWER_GUIDE.md), [architecture](docs/ARCHITECTURE.md), presentation                       |
| `backend/docs/` | Runbook, sign-in, credential encryption, context management                                                        |

## Checks

```powershell
cd backend;  uv run pytest; uv run ruff check src tests; uv run lint-imports
cd frontend; npm run lint; npm run build; npm test
```
