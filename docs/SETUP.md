# Developer setup

How to get NEXORA running on your computer for development. If you only want to try the product, follow the
[reviewer guide](REVIEWER_GUIDE.md), which also has a walkthrough of the screens.

NEXORA runs as three processes and a database:

| Part | Address | What it does |
| --- | --- | --- |
| Frontend | <http://localhost:5173> | React app. Its dev server forwards `/api/v1` to the API. |
| API | <http://localhost:8000> | Saves data and queues runs |
| Worker | no port | Executes the queued runs. Without it, runs stay queued. |
| PostgreSQL | port 5432 | All data and the job queue |

## 1. Prerequisites

| Program | Version | Note |
| --- | --- | --- |
| [PostgreSQL](https://www.postgresql.org/download/) | 16 or later | Remember the password of the `postgres` user. |
| [uv](https://docs.astral.sh/uv/) | current | Installs Python 3.12 for you. |
| [Node.js](https://nodejs.org/) | 22.12 or later in version 22 | Includes npm. |

To run workflows you also need a model: an API key for a provider such as Anthropic, or [Ollama](https://ollama.com/) on your computer.

## 2. Set up

### Windows

Run this once from the project folder:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup-local.ps1
```

It asks for your `postgres` password (not stored) and whether to add sample data. Answer **Y** unless you want an empty system. The
script:

1. creates `backend\.env` with a generated database password and encryption key, and demo sign-in turned on;
2. creates the database `nexora` and its user `nexora_app`;
3. installs the backend packages, creates the tables and creates the local keys;
4. makes the demo user an administrator and adds a sample project and run limits, if you chose sample data.

It can take several minutes without any output. It is safe to run again.

### macOS and Linux (manual)

These steps have not been tested on either system.

1. Create the database, as a PostgreSQL superuser:

   ```sql
   create role nexora_app login password '<password>';
   create database nexora owner nexora_app;
   ```

2. Install the backend and generate an encryption key:

   ```bash
   cd backend
   cp .env.example .env
   uv sync --frozen
   uv run python -c "from nexus.core.keyring import generate_key; print(generate_key())"
   ```

3. Set these values in `backend/.env`. The key needs an id in front of it, here `local-1`:

   ```ini
   DATABASE_PASSWORD=<password>
   AUTH_MODE=local-dev
   CREDENTIAL_ENCRYPTION_KEYS=local-1:<generated key>
   EGRESS_ALLOW_LOCAL_HTTP=true
   ```

4. Create the tables, the API key secret and the sample data, still in `backend`:

   ```bash
   uv run alembic upgrade head
   uv run nexus keys init-api-pepper
   uv run nexus demo seed
   ```

5. Install the frontend:

   ```bash
   cd ../frontend
   npm ci
   ```

## 3. Start

On Windows:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-local.ps1
```

On macOS, run `bash scripts/start-local.sh`. Both open one window per process and install the frontend packages if they are missing.
Close a window to stop that process.

To start the processes yourself (needed on Linux), use three terminals:

```bash
# Terminal 1, in backend
uv run uvicorn --factory nexus.composition:create_app --host 127.0.0.1 --port 8000

# Terminal 2, in backend
uv run python -m nexus.worker

# Terminal 3, in frontend
npm run dev:demo
```

Add `--reload` to the first command to restart the API when code changes. The worker has no such option: restart it after a change.

Do not use plain `npm run dev`. It starts a mock mode that no longer matches the API.

## 4. Check that it works

1. <http://localhost:8000/health/ready> answers successfully. This means that the API can reach the database.
2. <http://localhost:8000/api/v1/docs> shows the API documentation.
3. <http://localhost:5173> opens, and **Sign in as demo user** takes you into the app.

The sample workflows need a model before they can run. Follow [step 4 of the reviewer guide](REVIEWER_GUIDE.md#4-connect-a-model).

## 5. Configuration

Backend settings are in `backend/.env`, which git ignores. [backend/.env.example](../backend/.env.example) explains each one. Restart
the API and the worker after a change. These are the ones you are most likely to need:

| Setting | Purpose |
| --- | --- |
| `DATABASE_*` | Database connection. A hosted database also needs `DATABASE_SSL_MODE` and `DATABASE_REMOTE_HOST`. |
| `AUTH_MODE` | `local-dev` for the demo user, `entra` for Microsoft sign-in |
| `CREDENTIAL_ENCRYPTION_KEYS` | Encrypts stored provider keys. If you lose it, the stored keys cannot be read. |
| `EGRESS_ALLOWED_HOSTS` | Hosts that model calls may reach. Only `api.anthropic.com` at first. |
| `EGRESS_ALLOW_LOCAL_HTTP` | `true` allows a model on this computer, such as Ollama |
| `RAG_API_KEY` | Key of the separate document search service, which is not in this repository |

Never put provider API keys in `.env`; they are not read from there. Enter them on the **LLM Configuration** screen.

Frontend settings are in `frontend/.env.demo` (demo sign-in) and `frontend/.env.python-backend` (Microsoft sign-in). Both are in git,
so put your own values in a copy with `.local` at the end of its name, for example `.env.demo.local`. Git ignores those files.

### Microsoft sign-in (optional)

1. Create an app registration as described in [MICROSOFT_AUTHENTICATION.md](../backend/docs/MICROSOFT_AUTHENTICATION.md), section 2.
2. In `backend/.env`, set `AUTH_MODE=entra` and the `ENTRA_*` values from section 3 of that document.
3. Create `frontend/.env.python-backend.local` with `VITE_ENTRA_CLIENT_ID`, `VITE_ENTRA_TENANT_ID` and `VITE_ENTRA_API_SCOPE`.
4. Restart all three processes. The start scripts choose the right frontend mode; by hand, use `npm run dev:local`.
5. Sign in once. The app says that your account is waiting for approval.
6. Make yourself administrator with `scripts\make-admin.ps1` (Windows), or with `nexus admin bootstrap` as shown in section 5 of that
   document.
7. If you did not add the sample data, set every value on the **Run Limits** screen. Runs are refused until the limits are set.

## 6. Daily work

**After pulling changes**, update the packages and the tables:

```bash
cd backend
uv sync --frozen
uv run alembic upgrade head
cd ../frontend
npm ci
```

**Before you push**, run the checks:

```bash
cd backend
uv run ruff check src tests
uv run ruff format --check src
uv run lint-imports
uv run pytest

cd ../frontend
npm run lint
npm run format:check
npm run build
npm test
```

- Some tests already fail, so a failing test does not always mean that your setup is wrong.
- **The backend tests use the database in `backend/.env`.** They add temporary rows and delete them afterwards, so an interrupted run can
  leave some behind. Stop the worker first, and don't run them against data you care about. They refuse a hosted database.
- To run only part of the backend tests, name a folder: `uv run pytest tests/unit`.
- `lint-imports` checks the layer rules in [ARCHITECTURE.md](ARCHITECTURE.md#code-layers-in-the-backend).
- Read the frontend [coding standards](../frontend/CODING_STANDARDS.md) before changing the user interface.

## 7. Problems

| Problem | What to do |
| --- | --- |
| Setup says the password is wrong | Use the `postgres` password chosen when PostgreSQL was installed, then run setup again. |
| `Migration target not approved` | `DATABASE_HOST` must be local, or equal `DATABASE_REMOTE_HOST` with `DATABASE_SSL_MODE` set. |
| Port 8000 or 5173 is in use | Stop the program that uses it. The frontend cannot use another port. |
| The worker stops at once | Read the message in its window. `CREDENTIAL_ENCRYPTION_KEYS` is often missing. |
| A run stays queued | Check that the worker is running. |
| A model call is refused | Add the provider's host to `EGRESS_ALLOWED_HOSTS`, then restart. |
| `AADSTS9002326` at Microsoft sign-in | Register `http://localhost:5173` as a **Single-page application** address, not as Web. |

**To start again from nothing**, stop NEXORA. Then drop the database `nexora` and the user `nexora_app`, delete `backend/.env` and
`backend/.local`, and run the setup again. This deletes all your local data and stored provider keys.

## More

- [Architecture](ARCHITECTURE.md)
- [Operations runbook](../backend/docs/RUNBOOK.md)
- [Credential encryption and key rotation](../backend/docs/CREDENTIAL_ENCRYPTION.md)
