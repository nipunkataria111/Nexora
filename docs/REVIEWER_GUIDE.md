# Reviewer guide

This guide takes you from a clean computer to a finished workflow run. You use your own local database; nothing is shared with the
author. You need Windows 10 or 11 for the setup script (for a Mac, see [below](#macos)).

## 1. Install the prerequisites

| Program | Version | Note |
| --- | --- | --- |
| [PostgreSQL](https://www.postgresql.org/download/) | 16 or later | Keep port 5432. Remember the password you choose for the `postgres` user. |
| [uv](https://docs.astral.sh/uv/) | current | It installs the right Python version itself. |
| [Node.js](https://nodejs.org/) | 22 | Includes npm. |

To run workflows you also need a language model: an Anthropic API key, or [Ollama](https://ollama.com/) on your computer (free, no
key). You can look at everything else without one.

## 2. Set up once

In PowerShell, in the project folder:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup-local.ps1
```

It asks for your `postgres` password (used once, not stored) and whether to add sample data. Answer **Y**.

The script creates `backend\.env` with a new database password and encryption key, a database called `nexora` with its own user, the
tables, and a sample project. The first start can take several minutes without any output. You can safely run the script again.

## 3. Start

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-local.ps1
```

Three windows open: API, worker and frontend. When the frontend window says it is ready, open <http://localhost:5173> and choose
**Sign in as demo user**. To stop NEXORA, close the three windows.

The demo user is an administrator. This sign-in works only on your own computer and only in this local mode.

## 4. Connect a model

1. Open **LLM Configuration** and choose **Add LLM Configuration**.
2. Fill in the form and save it.

   | | Anthropic | Ollama |
   | --- | --- | --- |
   | Name | `my-model` | `my-model` |
   | Provider | Anthropic | Ollama |
   | API Endpoint | `https://api.anthropic.com` | `http://localhost:11434` |
   | API key | your key | leave empty |

3. Give the model to the sample agents. This also publishes the two sample workflows:

   ```powershell
   cd backend
   uv run nexus demo seed --llm-config my-model --model <model id>
   ```

   For Ollama, the model id is a name from `ollama list`. For Anthropic, it is the API model id. To change the model later, run the
   command again; the next run uses the new one. If it says `contextTokens is required`, add `--context-tokens <size>` with the
   context size of your model.

For another provider, first add its host name to `EGRESS_ALLOWED_HOSTS` in `backend\.env` (comma-separated) and restart NEXORA. Model
calls to hosts that are not listed are blocked.

## 5. Walkthrough

1. **AI Workspace:** select the workflow **Sample: Feature brief**, type an idea such as "A shared calendar for small teams" and send
   it. The Researcher runs first. Then the run stops and asks who will read the brief.

   ![A run waiting for an answer](images/question.png)

2. Answer the question. The run continues from where it stopped, and the Brief Writer writes the result. Choose **Open** to read it.
3. **History:** select the workflow to see its runs, then **View details** for the steps of one run.
4. **Workflows:** open a sample to see its steps in the builder. Choose **Edit mode** to change it.

   ![The workflow builder](images/builder.png)

5. **Agents** and **Skill Library:** see the instructions of each agent and the skill the Brief Writer uses.
6. **Run Limits:** lower "Maximum model turns per run" to 1, save, and send another idea. The run is refused, because the agents are
   allowed 20 turns and that is now above the system limit. Set it back to 20 afterwards.
7. **Users & Roles:** see which permissions each role has.

The API documentation is at <http://localhost:8000/api/v1/docs>.

## If something goes wrong

| Problem | What to do |
| --- | --- |
| Setup says the password is wrong | Use the password chosen when PostgreSQL was installed, then run setup again. |
| "Port 8000 (or 5173) is used by another program" | Stop the program named in the message, then start again. |
| A run stays queued | Check that the worker window is open and shows no error. |
| A model call is refused | Check the endpoint and key in **LLM Configuration**, and that the host is in `EGRESS_ALLOWED_HOSTS`. |
| Ollama does not answer | Start Ollama, and check that `ollama list` shows the model. |
| The sample workflows cannot be selected | They are published in step 4.3. |

To remove everything, delete the project folder, the database `nexora` and the database user `nexora_app`.

## macOS

There is no setup script for macOS, and these steps have not been tested.

1. Create a PostgreSQL user `nexora_app` and a database `nexora` owned by it.
2. Copy `backend/.env.example` to `backend/.env`. Set `DATABASE_PASSWORD`, `AUTH_MODE=local-dev`, `EGRESS_ALLOW_LOCAL_HTTP=true` and
   `CREDENTIAL_ENCRYPTION_KEYS=local-1:<output of: openssl rand -base64 32>`.
3. In `backend`, run `uv sync --frozen`, `uv run alembic upgrade head`, `uv run nexus keys init-checkpoint`,
   `uv run nexus keys init-api-pepper` and `uv run nexus demo seed`.
4. In `frontend`, run `npm ci`. Then run `scripts/start-local.sh` from the project folder.

## Microsoft sign-in (optional)

NEXORA can use Microsoft Entra ID instead of the demo user. It needs an app registration in your own tenant:
[backend/docs/MICROSOFT_AUTHENTICATION.md](../backend/docs/MICROSOFT_AUTHENTICATION.md).
