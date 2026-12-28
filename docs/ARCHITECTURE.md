# Architecture

```mermaid
flowchart LR
  B[Browser<br/>React app] -->|"/api/v1"| A[API<br/>FastAPI]
  A --> D[(PostgreSQL)]
  W[Worker] --> D
  W -->|model calls| G{Network gate}
  W -->|tool and MCP calls| G
  G --> M[Model providers]
  G --> T[REST tools and MCP servers]
```

## Parts

- **Frontend** (`frontend/`): React, Redux Toolkit and React Router. It asks the API what the user may do and shows only that. The API
  checks every request again.
- **API** (`backend/src/nexus/api`): validates requests, checks permissions, saves data and queues runs. It never executes a workflow.
- **Worker** (`backend/src/nexus/worker`): takes queued runs from PostgreSQL and executes them with Microsoft Agent Framework. Several
  workers can share the queue: each job has a lease, and a job whose worker dies is picked up again.
- **PostgreSQL**: all data, the job queue, run events and signed checkpoints. There is no separate message broker.

## What happens in a run

1. The API checks permission and limits, stores a snapshot of the workflow and its settings, and queues the run.
2. A worker claims it and executes the steps. After each stage it saves a signed checkpoint.
3. Every step writes events, which the browser shows as progress.
4. If a step needs a person, the run is parked in the database. The answer queues it again and it continues from the checkpoint.
5. The result, token use and any failure code are stored with the run.

A run uses its snapshot, so editing the workflow does not change a run that has already started.

## Code layers in the backend

| Package | Holds | Must not import |
| --- | --- | --- |
| `domain` | Rules, without input or output | Any other layer, or any framework |
| `application` | Use cases | `api`, `maf`, `worker` |
| `infrastructure` | Database, sign-in, encryption, network gate | `api`, `maf`, `worker` |
| `maf` | Everything that touches Microsoft Agent Framework | `worker` |
| `api`, `worker` | Entry points | `api` must not import `maf` or `worker` |

`uv run lint-imports` checks these rules.

## Security controls

- **Sign-in:** Microsoft Entra ID tokens (RS256; issuer, audience, tenant and scope are checked). The local demo user exists only with
  `ENVIRONMENT=local` and `AUTH_MODE=local-dev`, only for callers on the same machine, and is refused in staging and production.
- **Permissions:** roles per project, plus system roles. The application refuses to start if a route has no permission rule.
- **Provider keys:** encrypted with AES-256-GCM in the database, and never returned by the API.
- **Network gate:** model calls reach only allowed hosts. Tool calls reach public HTTPS addresses only, so private and cloud metadata
  addresses are blocked.
- **Limits:** tokens, turns and tool calls have system limits. If a required limit is not set, runs are refused. A cost limit can be
  saved but is not enforced, because NEXORA keeps no model prices.
- **Tool calls:** permission, network and budget are checked again at the moment of each call, and the call is recorded.
- **Checkpoints:** signed, and verified before they are loaded.

Details: `backend/docs/`.
