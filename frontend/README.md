# NEXORA — Frontend

React + TypeScript (Vite), React Router, Redux Toolkit, SASS Modules. Read [CODING_STANDARDS.md](CODING_STANDARDS.md) before contributing.

## Getting started

```bash
npm install
cp .env.example .env.local   # VITE_ENABLE_MOCK_API=true serves the in-browser mock API (MSW)
npm run dev
```

| Script           | Purpose                               |
| ---------------- | ------------------------------------- |
| `npm run dev`    | Start the dev server                  |
| `npm run build`  | Type-check and build for production   |
| `npm test`       | Run unit + integration tests (Vitest) |
| `npm run lint`   | ESLint (TS, React Hooks, jsx-a11y)    |
| `npm run format` | Prettier                              |

## Running against the backend

Start the backend in `../backend` first. Both scripts send `/api/v1` through the dev server to `http://127.0.0.1:8000`.

- **`npm run dev:demo`** (settings in `.env.demo`): one button signs in as the backend's demo user. The backend must run with
  `ENVIRONMENT=local` and `AUTH_MODE=local-dev`.
- **`npm run dev:local`** (settings in `.env.python-backend`): Microsoft Entra sign-in in a popup (MSAL, authorization code flow
  with PKCE, tokens in memory only). Fill in your own app registration there; `http://localhost:5173` must be one of its
  **Single-page application** redirect URIs, or sign-in fails with `AADSTS9002326`.
- A production build always uses Microsoft sign-in, whatever these files say.
- **Projects:** agents, skills and workflows belong to a project on the backend, so those
  screens use the project chosen in the top-bar switcher.
- **Gaps:** fields and actions the backend doesn't support yet show "—" or are disabled with
  "Not available yet". See `docs/backend-api-gap-analysis.md`.

`npm run dev` (mock API and mock sign-in) and part of the tests still describe an earlier API.

## Screen status

| Screen                | Status                                                                       |
| --------------------- | ---------------------------------------------------------------------------- |
| LLM Configuration     | Built (list, add/edit, view, delete)                                         |
| Agents                | Built (list + cards, detail tabs, create/edit, view skill)                   |
| Workflows             | Built (list + row actions, create, builder with backend validation, details) |
| Project Configuration | Built (list + pagination, add project, rename and status, project overview)  |
| Skill Library         | Built (list + cards, add skill, detail, editor with validate/publish)        |
| All other nav         | "Under development ⚙️"                                                       |

Every screen calls the real Nexus API (`/api/v1`, see the backend's Swagger). `src/test/mocks/`
mirrors those endpoints and response shapes for `npm run dev` and the tests; keep it in step
with the backend's Swagger when the API changes.
