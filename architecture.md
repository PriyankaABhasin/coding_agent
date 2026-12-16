# Architecture conventions

Every app that this system builds follows these conventions. The result is one architecture for all apps.

Stack: FastAPI and asyncpg on the backend, Celery with Redis for tasks, React with TypeScript on the frontend.

## 1. Backend modules

Each module owns one slice of the application and must not cross into another's.

| Module | Owns | Must not |
|---|---|---|
| `main.py` | App init, startup lifecycle, registering routers with `app.include_router(...)` | Business logic, DB queries, route handler logic |
| `server.py` | Starting uvicorn (the Dockerfile `CMD`): reload in development, `BACKEND_WORKERS` processes in production | Importing the app (the supervising process stays small) |
| `routers/` | Route handlers grouped by domain (for example `routers/users.py`) | Business logic, direct DB queries |
| `config.py` | Prompts, constants, env loading | Network calls, DB access |
| `database.py` | All asyncpg queries | Business logic, LLM calls |
| `schemas.py` | Pydantic models, Enums | Any logic |
| `tasks.py` | Celery task execution and routing | Direct DB writes (delegates to `database.py`); importing modules its tasks do not use (7) |
| `worker.py` | Starting the Celery worker with beat inside, and the pool size from `config.py` (7) | Task definitions |
| `llm.py` | LLM calls (through LiteLLM), retry, JSON parsing | Prompt construction, DB access |
| `utils.py` | Cross-cutting utilities | Domain-specific logic |
| `request_context.py` | Per-request facts shared by middleware and routes: request id, client IP, signed-in user, outcome, security findings | Network or DB calls |
| `request_log.py` | The request-logging middleware and its Redis buffer (9.3) | DB writes (the Celery flush delegates to `database.py`) |
| `rate_limit.py` | The rate-limit middleware, tier dependencies and the login throttle (9.5) | Business logic |
| `validation.py` | Text normalization and suspicious-content detection used by `schemas.py` (9.4); upload content sniffing and filename cleaning (8.5) | Rejecting text on keyword matches |
| `storage.py` | All object-storage (S3/RustFS) calls (8.5) | Metadata, permissions, DB access |
| `file_service.py` | Upload validation, keeping RustFS objects and the `files` table in step (8.5) | Direct S3 calls or SQL (delegates to `storage.py` and `database.py`) |
| `file_cleanup.py` | Removing deleted files and abandoned uploads, for the worker (8.5) | Importing the web stack (FastAPI, `validation.py`) |
| `sessions.py` | Session rules on top of the JWT cookie: issuing, renewal, absolute limit, sign-out revocation in Redis (9.2) | Password checks, DB access |
| `file_archive.py` | Export and import of every stored object as a tar stream, for `./start.sh export` (10.4) | Database dumps (done by `pg_dump` in `start.sh`) |
| `routers/health.py` | `GET /health` (liveness) and `GET /ready` (readiness) (10.5) | Business logic |
| `tests/` | pytest suites; `test_storage_integration.py` runs against real Redis, Postgres and RustFS when the `TEST_*` variables in 12.2 are set | Pointing at a store that holds real data |

The numbers in brackets point to sections of the full architecture document, such as 9.3 for request logging.

## 2. Background tasks: Celery with Redis

- All background work (work that must not block a request, work on a schedule, retries) runs as a Celery task. Do not use `BackgroundTasks`, `asyncio.create_task` for durable work, threads, or cron.
- Redis is the broker and the result backend.
- A task is defined in `tasks.py` only. It does its database work by calling `database.py`, and its other work by calling the module that owns it. It does not hold SQL, S3 calls, or LLM calls.
- `worker.py` starts the Celery worker with beat inside, and takes the pool size from `config.py`. Scheduled jobs are entries in the beat schedule in `config.py`.
- A route that starts a task puts only IDs and small values in the task arguments, and returns at once. It does not wait for the result.
- A task must be safe to run twice (idempotent), because Celery can deliver a message again. Set `acks_late` and a retry policy with a back-off for each task that calls an outside service.
- `tasks.py` imports only the modules that its tasks use. `file_cleanup.py` does not import the web stack.

## 3. Frontend

| Concern | Tool |
|---|---|
| Language / UI | React + TypeScript |
| Dev server and builds | Vite |
| Navigation and routes | React Router |
| API fetching and caching | TanStack Query |
| Design system and UI | Tailwind CSS + shadcn/ui |
| Forms and validation | React Hook Form + Zod |
| API types and client | openapi-typescript + openapi-fetch, generated from FastAPI's OpenAPI schema |
| Unit and component tests | Vitest + Testing Library |
| End-to-end tests | Playwright |
| Linting and formatting | ESLint + Prettier |

Rules:

- **Server state:** all server state goes through TanStack Query. Do not fetch in `useEffect`, and do not add a second store (Redux, Zustand, and so on) for API data.
- **API types are generated, never hand-written.** `bun run gen:api` reads the backend's OpenAPI schema from `$OPENAPI_URL` (no default) and writes `src/lib/api/schema.d.ts`; never edit that file. With a development stack up: `OPENAPI_URL=http://localhost:7000/api/openapi.json bun run gen:api` (production serves no schema, 1.6). `lib/api.ts` creates the single openapi-fetch client with `baseUrl: API_BASE`, and TanStack Query hooks call it. After changing a backend route or Pydantic schema, regenerate and fix type errors before committing.
- **Forms** use React Hook Form with a Zod schema through `zodResolver`. The Zod schema is the form's only type (`z.infer<typeof schema>`); do not declare a parallel interface.
- **UI primitives** come from shadcn/ui (generated into `src/components/ui/`). No second component library (MUI, Chakra, Ant, and so on).
- **Styling** is Tailwind utility classes; no CSS-in-JS. The theme is generated from `DESIGN.md` into `src/styles/design-tokens.css` (`bun run design:tokens`): use its tokens, never raw color or spacing values, and never edit that file (14).
- **Tests:** Vitest + Testing Library in `*.test.ts(x)` files next to the code they test; Playwright end-to-end flows in `frontend/e2e/`. Run `bun run test` and `bun run test:e2e`, never `bun test` (bun's own runner, not Vitest).
- **Lint and format:** ESLint flat config (`eslint.config.js`) with typescript-eslint and eslint-plugin-react-hooks; Prettier with prettier-plugin-tailwindcss; eslint-config-prettier so the two never disagree. `bun run lint` must pass before committing.
