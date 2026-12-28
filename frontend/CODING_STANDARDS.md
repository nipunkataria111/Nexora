# Frontend Coding Standards & Architecture Guide

This document is the single source of truth for how we write, structure, and organize frontend code in this repository. Every contributor (human or AI) should read this before opening a PR. If a change contradicts this doc, either the code or this doc needs to be fixed — open a discussion, don't silently diverge.

**Stack for this project:** React + TypeScript, built with **Vite** (no Next.js — no App Router, no server components, no file-based routing). Routing is handled client-side with **React Router**. Styling is **SASS** (variables/tokens + mixins) — no Tailwind, no inline styles. Global client state is managed with **Redux** (Redux Toolkit). The app talks to **our own authenticated backend API** — there is no CMS involved. Users authenticate (email/password and/or OAuth providers) and the app is permission-gated behind that session.

Any example names below (`ClientsPage`, `fetchClients`, etc.) are illustrative, drawn from this project's own domain — don't treat them as a fixed vocabulary to copy verbatim into unrelated features. Name things after what they actually do.

---

## 1. Project Architecture Guidelines

### 1.1 Vite + React Router is the application runtime

There is no `app/` directory and no file-based routing. Routing is explicit and centralized.

```
src/
├── main.tsx                 # Vite entrypoint — mounts <App />
├── App.tsx                  # Root component: providers + router
├── router/
│   ├── routes.tsx            # Route definitions (React Router)
│   └── ProtectedRoute.tsx    # Auth-gated route wrapper (see Section 6)
│
├── layouts/                 # App shell composition (sidebar + topbar + content)
│   └── AppShell/
│       ├── AppShell.tsx
│       ├── Sidebar/
│       ├── TopBar/
│       └── AppShell.module.scss
│
├── pages/                   # Route-level components (thin, compose features)
│   ├── ClientsPage/
│   │   ├── ClientsPage.tsx
│   │   ├── ClientsPage.module.scss
│   │   └── index.ts
│   ├── ProjectsPage/
│   └── DashboardPage/
│
├── features/                 # Feature modules (business logic + local UI)
│   └── clients/
│       ├── components/        # ClientTable, EditClientModal, ClientForm
│       ├── hooks/              # useClientForm, useClientSearch
│       ├── api/                # Typed API calls for this feature
│       ├── store/              # Redux slice for this feature
│       ├── types.ts
│       └── index.ts
│
├── components/                # Reusable, presentational design-system primitives
│   ├── Button/
│   ├── Modal/
│   ├── DataTable/               # Generic sortable/searchable table
│   ├── ConfirmDialog/           # Generic "are you sure" dialog (e.g. delete)
│   └── FormField/
│
├── auth/                       # Authentication logic (see Section 6)
│   ├── AuthProvider.tsx
│   ├── useAuth.ts
│   ├── authApi.ts
│   └── tokenStorage.ts
│
├── api/                        # Base API client, interceptors, shared typed calls
│   ├── apiClient.ts
│   └── apiConfig.ts             # Centralized env/origin resolution
│
├── store/                      # Redux store setup
│   ├── store.ts                 # configureStore, root reducer
│   └── rootReducer.ts
│
├── hooks/                       # Shared, cross-feature hooks
├── utils/                       # Shared pure utility functions
│
├── styles/                      # SASS foundation (see Section 4)
│   ├── _tokens.scss
│   ├── _mixins.scss
│   ├── _resets.scss
│   └── global.scss
│
├── assets/                      # Images, fonts, static media
│
└── test/                        # Test setup, mock server (MSW), test utils
```

**Rules:**

- `pages/` stays thin: a page composes a `layouts/` shell, `features/`, and `components/`. It should not contain business logic or raw API calls.
- A component only moves from a feature's local `components/` into the shared `components/` directory once a **second** feature genuinely needs it (e.g. `DataTable` and `Modal` are shared because Clients, Projects, Rooms, Items, etc. all need them).
- Do not place the same type of concern in multiple places. Shared table logic lives in `components/DataTable/`, never re-implemented per page.
- No circular imports between features. If feature A needs feature B's logic, that logic likely belongs in `shared`/`components`/`utils` instead.
- Remove old scaffolding rather than letting two systems coexist (e.g. leftover boilerplate from a starter template). Architectural ambiguity costs more than the cleanup.

### 1.2 Define clear folder responsibilities

| Folder              | Owns                                                                       |
| ------------------- | -------------------------------------------------------------------------- |
| `layouts/`          | App shell: sidebar, top bar, breadcrumb, page frame                        |
| `pages/`            | Route-level entrypoints, thin composition only                             |
| `features/`         | Business logic, feature-local state, feature-local API calls               |
| `components/`       | Reusable, presentational design-system primitives — no business logic      |
| `auth/`             | Authentication/session logic, protected route logic                        |
| `api/`              | Base HTTP client, request/response interceptors, shared env config         |
| `store/`            | Redux store configuration; slices otherwise live with their feature        |
| `styles/`           | Design tokens, mixins, resets, global styles                               |
| `hooks/` / `utils/` | Cross-feature helpers only — feature-local helpers stay inside the feature |

### 1.3 UI composition pattern (sidebar + table + modal)

Most screens in this app follow the same shape: a persistent sidebar/top-bar shell, a searchable/sortable list of records, and modal-based create/edit/delete forms. Build this once as shared primitives and reuse it per resource, rather than re-implementing per page:

- `layouts/AppShell` — sidebar navigation (grouped sections), top bar with breadcrumb and the current-user menu. Rendered once, wraps every authenticated route.
- `components/DataTable` — generic table: columns config, search box, row count, empty state. Feature pages pass in typed columns/rows; they don't reimplement table markup.
- `components/Modal` + a feature-specific form component (e.g. `EditClientModal` composing a `ClientForm`) — Cancel / Save / Delete actions with consistent placement and behavior (Save disabled while submitting, Delete requires confirmation via `ConfirmDialog`).
- `components/ConfirmDialog` — reused for any destructive action (delete client, remove item), not a one-off `window.confirm`.

New resource screens (Rooms, Items, Workstreams, etc.) should be assembled from these primitives, not built from scratch each time.

---

## 2. Coding Standards

### 2.1 TypeScript must stay strict

`strict: true` in `tsconfig.json` is non-negotiable.

- Always type public function inputs and outputs.
- Prefer precise domain types over `any` or broad `unknown` leakage.
- Use runtime guards when parsing API responses — never trust an API response's shape directly, even from our own backend (versions drift, backend bugs happen).
- Keep normalization close to the API layer (see Section 5), not scattered in components.

**Pattern to reuse everywhere** — small typed guard/coercion helpers at the API boundary:

```ts
function isObject(value: unknown): value is Record<string, unknown> {
  /* ... */
}
function asString(value: unknown, fallback = ""): string {
  /* ... */
}
function asNullableString(value: unknown): string | null {
  /* ... */
}
function asBoolean(value: unknown, fallback = false): boolean {
  /* ... */
}
function asNumber(value: unknown, fallback = 0): number {
  /* ... */
}
```

Use these (or a schema library like `zod`) in every API module — this is the default for every resource (clients, projects, rooms, items, workstreams, labor records), not just the "important" ones.

### 2.2 Naming must be meaningful — always

This applies to everything: variables, function arguments, map/filter/reduce callbacks, loop variables.

- **Never use single-letter or throwaway names** like `u`, `e`, `s`, `x`, `temp`, `data`, `item` — even in short callbacks.
- Prefer names that reflect **domain intent**:
  - ✅ `fetchClients`, `normalizeClientRecord`, `buildClientPayload`, `fetchProjectRooms`
  - ❌ `data`, `item`, `temp`, `u`
- Applies inside array methods too:

```ts
// Avoid
items.map((e) => e.id);
records.filter((x) => x.active);

// Prefer
clients.map((client) => client.id);
projects.filter((project) => project.isActive);
```

- Event handler parameters are named for what they are, not abbreviated: `(event: React.ChangeEvent<HTMLInputElement>)`, not `(e)`.
- This applies uniformly, including one-line arrow functions — a short function body is not a reason to abbreviate the name.

---

## 3. React and Component Best Practices

### 3.1 Keep shared components presentational and reusable

`components/` is the home for reusable UI primitives (`Button`, `Modal`, `DataTable`, `ConfirmDialog`, `FormField`).

- Shared components avoid page-specific business logic.
- Accept typed props with sensible defaults.
- Expose variants (`variant="primary" | "secondary" | "danger"`) instead of duplicating near-identical components.
- Avoid hardcoding copy/text inside shared UI primitives — pass it in as props/children.

### 3.2 Use hooks to isolate interaction logic

When a component needs multiple `useEffect`s, timers, or non-trivial state (a form with validation, a modal's open/close + submit state), extract a custom hook rather than letting the component absorb all of it. Typical candidates in this app:

- Table search/sort/filter state (`useClientSearch`)
- Edit/create form state and validation (`useClientForm`)
- Modal open/close + submit/loading state
- Session/auth state (`useAuth` — see Section 6)

### 3.3 Minimize direct DOM mutation

Some direct DOM control (e.g. locking body scroll while a modal is open) is acceptable, but:

- Always clean up effects (`return () => { ... }`).
- Keep the logic isolated in a dedicated hook, e.g. `useBodyScrollLock`.
- Handle nested modal scenarios safely (don't unlock scroll if another modal above it is still open).

### 3.4 Use stable, meaningful keys — never the array index

Avoid array index keys whenever the data has a real identifier.

```tsx
// Avoid
{
  clients.map((client, index) => <TableRow key={index} {...client} />);
}

// Prefer
{
  clients.map((client) => <TableRow key={client.id} {...client} />);
}
```

Index keys are only acceptable for genuinely static content that never reorders, filters, or has items inserted/removed.

---

## 4. Styling Guidelines (SASS — no Tailwind, no inline styles)

### 4.1 No inline styles

Do not use the `style={{ ... }}` prop for layout, spacing, color, or typography. Every visual concern is expressed through SASS classes. The only narrow exception is a truly computed, runtime-only value (e.g. a dynamic `transform` driven by drag position) — and even then, keep the static parts of the style in a class and inject only the computed value.

### 4.2 Tokens first — always

All colors, spacing, typography, breakpoints, and radii are defined as SASS variables in `styles/_tokens.scss`. Never hardcode raw values in component styles.

```scss
// styles/_tokens.scss
$color-primary: #1f5fa8;
$color-sidebar-bg: #2c4a6e;
$color-text-primary: #1e1e1e;
$font-family-primary: "Inter", sans-serif;
$breakpoint-desktop: 1440px;
$spacing-xl: 80px;

// Button.module.scss
@use "../../styles/tokens" as *;

.button {
  background-color: $color-primary;
  font-family: $font-family-primary;
  padding: $spacing-sm $spacing-md;
}
```

If a value isn't tokenized yet, add it to `_tokens.scss` rather than hardcoding it inline — don't let untokenized literals spread further.

### 4.3 Use mixins for repeated patterns

Repeated layout/typography/responsive patterns belong in `styles/_mixins.scss`, not copy-pasted across files.

```scss
// styles/_mixins.scss
@mixin heading-lg {
  font-family: $font-family-primary;
  font-size: 1.75rem;
  line-height: 1.2;
  font-weight: 600;
}

@mixin card-surface {
  background: $color-surface;
  border-radius: $radius-md;
  box-shadow: $shadow-sm;
}

@mixin respond-below($breakpoint) {
  @media (max-width: $breakpoint) {
    @content;
  }
}
```

### 4.4 One styling strategy: SASS Modules

- Every component gets a colocated `ComponentName.module.scss` — scoped, no global leakage.
- `styles/global.scss` is reserved for resets and base typography only.
- Do not introduce Tailwind, styled-components, or other CSS-in-JS libraries alongside SASS Modules — one styling system, applied consistently.

### 4.5 Centralize repeated typography and layout patterns

If the same `font-size`/`line-height`/spacing block shows up in more than one or two files, that's the signal to promote it to a mixin (Section 4.3) or a shared layout component, rather than repeating the block.

## Code Formatting

- Use **Prettier** as the mandatory code formatter for the project.
- All code must comply with the project's Prettier configuration.
- Do not introduce custom formatting styles that conflict with Prettier.

---

## 5. API & Data Layer Best Practices

There is no CMS in this project — the frontend talks directly to our own backend API, which is authenticated (Section 6). The same discipline still applies: never let raw, unvalidated backend responses reach the UI.

### 5.1 Keep API access inside `api/` and feature `api/` folders

- Page/feature components call typed functions (`fetchClients()`, `updateClient()`), never raw `fetch()` directly.
- API URL construction is centralized in `api/apiConfig.ts`.
- Response normalization happens before data reaches UI — components should never need to defensively check for backend inconsistencies.

### 5.2 Standardize the fetch wrapper

Use one shared HTTP client (`api/apiClient.ts`) for every request, handling:

- Attaching the current auth token/session header
- Timeouts
- Default headers
- Consistent error parsing (a shared `getApiErrorMessage`-style helper)
- Automatic handling of `401 Unauthorized` (see Section 6.4)
- Retry behavior, where appropriate (idempotent `GET`s only)

Avoid ad hoc raw `fetch()` calls scattered across UI files.

### 5.3 Normalize every API response at the boundary

Never trust the backend's shape directly in the UI:

1. Parse the unknown payload.
2. Validate its shape (via guards from 2.1, or a schema library like `zod`).
3. Normalize field names/types into the app's domain model.
4. Return typed data objects to callers.

This applies to every resource — clients, projects, rooms, items, key dates, workstreams, labor records — with no exceptions for "simple" endpoints.

### 5.4 Resolve environment values once, centrally

Environment/origin resolution (API base URL, per-environment flags) lives in one config module (`api/apiConfig.ts`):

- Resolve and trim env values once, at startup.
- Fail fast for required production env vars rather than failing silently deep in a component.
- Avoid repeating `import.meta.env.VITE_...` reads across many modules — read once, export a typed config object.

---

## 6. Authentication & Session Security

The app is authenticated: users sign in (email/password and/or an OAuth provider such as Google) and everything behind the shell is permission-gated. This is a security-sensitive area — treat it accordingly.

### 6.1 Token/session storage

- **Prefer httpOnly, `Secure`, `SameSite=Strict` (or `Lax`) cookies** set by the backend for the session/refresh token. This keeps the token out of reach of JavaScript entirely, which is the strongest defense against theft via XSS.
- If the backend/API is on a different origin and cookies aren't viable, keep the **access token in memory only** (e.g. in the Redux auth slice or a React context, not persisted) and use a **short expiry + refresh flow** rather than storing long-lived tokens.
- **Never store auth tokens in `localStorage` or `sessionStorage`.** Both are readable by any JavaScript running on the page, including anything injected via a dependency-supply-chain issue or an XSS bug — a token there is a standing liability, not just a "best practice nitpick."
- Never put tokens, session IDs, or PII in the URL (query params get logged, cached, and shared in referrer headers).

### 6.2 Protected routes and permission checks

- Gate authenticated routes with a `ProtectedRoute` wrapper that checks auth state before rendering — unauthenticated users are redirected to sign-in, not shown a flash of protected content.
- If different users see different sidebar sections or can/can't perform certain actions (e.g. Delete), gate that **in the UI for UX only** — the real enforcement must happen on the backend. Never treat client-side role checks as a security boundary; assume a motivated user can bypass any frontend gate.
- Re-check permissions on every mutating action's response — if the backend returns `403`, surface that clearly rather than assuming the UI's earlier check was sufficient.

### 6.3 OAuth / social login ("Continue with Google", etc.)

- Use the standard Authorization Code flow with **PKCE** for SPA OAuth — never the implicit flow.
- Validate the `state` parameter on return to prevent CSRF against the OAuth callback.
- The OAuth **client secret never lives in frontend code** — token exchange happens on the backend.
- Validate the redirect URI is on the backend's allow-list; don't construct it dynamically from user-controllable input.

### 6.4 Session lifecycle

- On `401 Unauthorized` from the API client (Section 5.2), automatically clear the session and redirect to sign-in — don't let the app sit in a half-authenticated state.
- On logout, clear **all** client-side state that could contain user data: auth token, Redux store (reset to initial state), any cached query data — not just the token.
- If using refresh tokens, rotate them on use and invalidate the old one server-side.
- Don't silently auto-extend sessions indefinitely; respect the backend's expiry.

### 6.5 General frontend security hygiene

- **No `dangerouslySetInnerHTML`** unless the content is sanitized server-side or through a vetted sanitizer (e.g. DOMPurify) immediately before rendering — this is the main XSS vector in React apps.
- **Validate and sanitize all user input** — client-side validation is for UX; the backend must validate independently. Never assume client-side validation is a security control.
- **Escape/encode dynamic content** rendered into the DOM; rely on React's default escaping and avoid bypassing it.
- **Dependency hygiene:** run `npm audit` (or equivalent) in CI, keep dependencies patched, avoid pulling in packages for trivial one-off needs — every dependency is attack surface.
- **Secrets never committed:** no API keys, OAuth secrets, or credentials in the repo, ever — including in `.env` files that get committed by accident. Use `.env.local` (gitignored) + `.env.example` (committed, no real values).
- **Security headers / CSP:** configure Content-Security-Policy, `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN` together with CSP `frame-ancestors 'self'`, and `Referrer-Policy` at the hosting layer. Do not use `DENY`: MSAL's silent sign-in (`ssoSilent`) loads the app's own redirect URI in a hidden same-origin iframe, and `DENY` blocks it (sign-in then stalls until the iframe times out). Framing by other origins stays blocked. `public/staticwebapp.config.json` is covered by a test that guards this. Review CSP whenever a new third-party script (analytics, embeds, OAuth SDK) is added.
- **HTTPS everywhere**, in every environment including staging — no plaintext HTTP for anything that touches auth.
- **Don't leak internals in errors:** show users a friendly error message; don't render raw stack traces, backend error payloads, or SQL/API error details in the UI.
- **Don't log sensitive data:** no tokens, passwords, or full PII in `console.log`, and strip/guard verbose logging in production builds.
- **Rate limiting and lockout** for login attempts is a backend concern, but the frontend should handle "too many attempts" / lockout responses gracefully rather than retrying automatically.

---

## 7. Centralized Error Handling

Errors are never handled ad hoc inside individual components. There is one system for catching, classifying, logging, and surfacing errors, and every feature plugs into it the same way.

### 7.1 Typed error model

Define a small set of typed application errors instead of throwing/catching raw strings or generic `Error` objects everywhere:

```ts
// errors/AppError.ts
export type ErrorCode =
  | "NETWORK_ERROR"
  | "UNAUTHORIZED"
  | "FORBIDDEN"
  | "NOT_FOUND"
  | "VALIDATION_ERROR"
  | "SERVER_ERROR"
  | "UNKNOWN_ERROR";

export class AppError extends Error {
  constructor(
    public readonly code: ErrorCode,
    message: string,
    public readonly cause?: unknown,
    public readonly fieldErrors?: Record<string, string>, // for VALIDATION_ERROR
  ) {
    super(message);
    this.name = "AppError";
  }
}
```

API modules (Section 5) throw `AppError`, not raw `Error` or the raw Axios/fetch error — that translation happens in exactly one place (Section 7.2), not in every call site.

### 7.2 One place that turns API/network failures into `AppError`

The shared HTTP client (`api/apiClient.ts`) is the single place that inspects a failed response/network exception and converts it into an `AppError` with the right `code`:

- Network failure / timeout → `NETWORK_ERROR`
- `401` → `UNAUTHORIZED` (triggers the session-clear flow from Section 6.4)
- `403` → `FORBIDDEN`
- `404` → `NOT_FOUND`
- `422` / validation payload → `VALIDATION_ERROR`, with `fieldErrors` populated from the backend's field-level messages
- `5xx` → `SERVER_ERROR`
- anything unrecognized → `UNKNOWN_ERROR`

Feature code never re-implements this classification — it consumes an already-typed `AppError`.

### 7.3 Central error reporting/logging

A single `errors/reportError.ts` module is the only place that sends errors to the logging/monitoring service (e.g. Sentry) and/or `console.error` in development:

```ts
// errors/reportError.ts
export function reportError(
  error: AppError,
  context?: Record<string, unknown>,
): void {
  // send to monitoring service with code, message, context — never the raw request/response body
  // in dev, console.error for visibility
}
```

Nothing calls a monitoring SDK directly from a component or feature — everything routes through `reportError` so the logging destination, redaction rules, and formatting can change in one place.

- **Never log or report tokens, passwords, or full PII** — pass only what's needed to debug (error code, route, a redacted payload).

### 7.4 React error boundaries for render-time failures

A top-level `<ErrorBoundary>` wraps the router/app shell to catch unexpected render-time exceptions and show a generic fallback UI instead of a blank white screen. Feature-level boundaries are added around risky, isolated sections (e.g. a chart or a third-party embed) so one failing widget doesn't take down the whole page.

- Every boundary's `componentDidCatch`/equivalent routes through `reportError` (Section 7.3).
- Fallback UI is generic and friendly ("Something went wrong. Try refreshing.") — never a raw stack trace (see Section 6.5).

### 7.5 Handling errors in data fetching and mutations

- Every component/hook that fetches or mutates data handles all three states explicitly: loading, error, success. No silent failures where a failed fetch just leaves stale or empty UI with no explanation.
- Catch `AppError` at the feature boundary (e.g. inside `useClientForm`, not inside the `ClientForm` component's JSX) and translate it into user-facing state:
  - `VALIDATION_ERROR` → map `fieldErrors` onto the relevant form fields.
  - `UNAUTHORIZED` → handled globally (Section 6.4), feature code doesn't need its own logic for this.
  - `NETWORK_ERROR` / `SERVER_ERROR` → show a toast/inline message with a retry action where it makes sense.
  - `NOT_FOUND` → redirect to a not-found state or show an empty state, as appropriate for that screen.
- Use one shared toast/notification component for transient error messages so every feature shows errors the same way, rather than each screen inventing its own alert pattern.

### 7.6 What this buys us

- One place to change how errors are classified, logged, or displayed.
- Consistent user-facing error messages across every screen (Clients, Projects, Rooms, etc.) instead of each feature inventing its own.
- New features get correct error handling for free by using the shared `apiClient`, `AppError`, `reportError`, and toast components — not by re-deriving the pattern.

---

## 8. State Management

- **Global client state:** Redux (Redux Toolkit). Use `createSlice` per feature; a feature's slice lives inside that feature's folder (`features/clients/store/`) and is registered in the root reducer — don't centralize all slices in one giant file. Auth state lives in its own slice under `auth/`.
- **Server/API data:** fetched through the `api/`/feature `api/` layer (Section 5); cache it in Redux rather than duplicating it into disconnected local component state.
- **Local UI state** (toggles, input values, modal open/close): `useState`/`useReducer`, kept as close to where it's used as possible — not everything needs to go into Redux.
- **URL state** (filters, pagination, active tab): keep it in the URL via React Router search params so it's shareable/bookmarkable.
- Never store derived data in state — compute it on render or with `useMemo`.
- Never put auth tokens or other sensitive data in Redux DevTools-visible state without being aware it's inspectable in dev builds — keep DevTools disabled in production builds.

---

## 9. Testing

- **Unit tests** for utils, hooks, and business logic — colocated next to the file (`formatCurrency.ts` + `formatCurrency.test.ts`).
- **Component tests** with React Testing Library — test behavior/output (what the user sees/does), not internal implementation details.
- **E2E tests** for critical flows only (login, creating/editing/deleting a client) — expensive to maintain, use sparingly.
- Mock network calls with MSW rather than mocking `fetch` directly.
- Include at least one test per feature verifying that a protected route/action correctly rejects an unauthenticated or under-permissioned user.
- Include at least one test per feature verifying the error path (e.g. a failed fetch renders the error state, a validation error maps to the right field) — not just the happy path.

---

## 10. Linting, Formatting & Git Hygiene

- ESLint (`@typescript-eslint/recommended` + `eslint-plugin-react-hooks` + `eslint-plugin-jsx-a11y`) and Prettier, enforced via pre-commit hooks (Husky + lint-staged).
- Flag single-letter variable/parameter names in review even where ESLint doesn't catch it (Section 2.2).
- **Commit messages** follow Conventional Commits: `feat:`, `fix:`, `chore:`, `refactor:`, `docs:`, `test:`.
- **Branch naming:** `feature/short-description`, `fix/short-description`.
- PRs should be small and focused — one logical change per PR, with a description of _why_, not just _what_.
- **Remove unused code before considering any task done.** After implementing or changing a feature — whether done by a person or by an AI coding assistant — delete any code the change made obsolete: unused imports, variables, functions, components, types, feature flags, and now-dead files. Don't leave old implementations "just in case" or comment them out; that's what git history is for. A task isn't finished until the diff contains no leftover dead code, and this applies to every prompt/PR, not just large refactors.

---

## 11. Accessibility (a11y)

- Semantic HTML first — don't reach for a `<div onClick>` when a `<button>` will do.
- All interactive elements (sidebar links, table rows if clickable, modal controls) must be keyboard-navigable with visible focus states.
- Modals trap focus while open and restore focus to the trigger element on close.
- Images require `alt` text; icon-only buttons require `aria-label`.
- Run `eslint-plugin-jsx-a11y` in CI, not just locally.

---

## 12. Performance

- Code-split routes with `React.lazy` + `Suspense` via React Router.
- Avoid premature optimization — profile with React DevTools before reaching for `useMemo`/`useCallback`/`React.memo`.
- Virtualize long tables (`react-window` / TanStack Virtual) once row counts grow large, instead of rendering hundreds of DOM nodes.
- Debounce search input in the table search box.

---

## 13. Standard for New Work in This Repo

For any new feature/screen added to this codebase, the default standard is:

- [ ] Route added via `router/routes.tsx`, wrapped in `ProtectedRoute`, page kept thin.
- [ ] Business logic lives in `features/`, not in the page component.
- [ ] List/detail screens reuse `AppShell`, `DataTable`, `Modal`, `ConfirmDialog` rather than rebuilding them.
- [ ] All API access goes through typed `api/` (or feature `api/`) modules — no raw `fetch()` in components.
- [ ] API responses normalized at the boundary before reaching UI.
- [ ] Errors are thrown/caught as `AppError` and routed through `reportError` — no ad hoc `try/catch` with a local `console.log` and nothing else (Section 7).
- [ ] Loading, error, and success states are all handled explicitly for any new data fetching or mutation.
- [ ] Styling done in a colocated `.module.scss` file using tokens and mixins — no inline styles, no hardcoded values.
- [ ] Global state additions go through a Redux slice, colocated with the owning feature.
- [ ] Any permission-sensitive UI has a matching backend check — client-side gating alone is never sufficient.
- [ ] No tokens/secrets/PII in `localStorage`, URLs, or logs.
- [ ] All variables/parameters meaningfully named — no `e`, `u`, `x`, `temp`, `data`.
- [ ] No array-index keys on dynamic/reorderable lists.
- [ ] TypeScript compiles with no errors, no new `any`.
- [ ] Tests added/updated and passing, including at least one error-path test.
- [ ] Accessible (keyboard nav, alt text, aria labels, focus trapping in modals).
- [ ] No secrets or hardcoded environment values.
- [ ] **No unused code left behind** — no dead imports, variables, functions, components, or files introduced or orphaned by this change.

---
