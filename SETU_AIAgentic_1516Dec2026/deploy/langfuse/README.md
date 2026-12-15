# Self-hosted Langfuse for Chapter 6

The reviewer always writes its traces to `work/spans.jsonl`. Langfuse is
optional: it adds a UI to browse traces and a place to record feedback
(`demos/ch6/d01_feedback.py`). This folder runs it locally with Docker.

`docker-compose.yml` is adapted from Langfuse's official compose file (v4
line); its header lists what changed. Langfuse needs six services: the web
app, a worker, Postgres, ClickHouse, Redis and MinIO (S3-compatible storage).

## First run

1. Create `deploy/langfuse/.env` with fresh secrets (git ignores it). Run
   this from `deploy/langfuse/`; it never overwrites an existing file:

   ```bash
   [ -f .env ] || cat > .env <<EOT
   POSTGRES_PASSWORD=$(openssl rand -hex 16)
   CLICKHOUSE_PASSWORD=$(openssl rand -hex 16)
   MINIO_ROOT_PASSWORD=$(openssl rand -hex 16)
   REDIS_AUTH=$(openssl rand -hex 16)
   SALT=$(openssl rand -hex 16)
   NEXTAUTH_SECRET=$(openssl rand -hex 32)
   ENCRYPTION_KEY=$(openssl rand -hex 32)
   EOT
   ```

2. Start it and wait until the health check answers (usually 2-3 minutes):

   ```bash
   docker compose up -d
   ```

   ```bash
   curl -s http://localhost:3000/api/public/health
   ```

3. Open <http://localhost:3000>. There is no default login: click **Sign up**
   to create the first user, then create an organisation and a project.
4. In the project, open **Settings > API Keys** and create a key pair.
5. Put them in the course repo's `.env` (the one at the repo root):

   ```
   LANGFUSE_HOST=http://localhost:3000
   LANGFUSE_PUBLIC_KEY=pk-lf-...
   LANGFUSE_SECRET_KEY=sk-lf-...
   ```

6. Run a review. Its spans go to `work/spans.jsonl` and to Langfuse; the
   output's `trace_id` is the id to look up in **Tracing**.

Stop with `docker compose down`. `docker compose down -v` also deletes every
trace (the volumes). If you ever started it with other secrets, run
`down -v` before changing them, or Postgres and ClickHouse keep the old ones.

## What gets sent

With the default `TRACE_CONTENT=off`, spans carry names, counts, token
usage, stop reasons, tool names and short argument summaries (file paths,
search patterns), never prompts, code or model output. `TRACE_CONTENT=on`
sends those unredacted and prints a warning; Chapter 7 adds redaction.

## Langfuse Cloud instead

The same three variables work with Langfuse Cloud (for example
`LANGFUSE_HOST=https://cloud.langfuse.com`). Use it with **synthetic data
only**, such as this course's target app: traces leave your machine, and
argument summaries name files and search patterns even with content off.
Never point a cloud project at a real codebase without your organisation's
approval.

## Pinned versions

Langfuse web and worker `4.94.0` (override with `LANGFUSE_IMAGE_TAG`),
ClickHouse `26.3.62.3`, Postgres `17`, Redis `7`. MinIO comes from
Chainguard, which publishes only a floating tag; pin its digest after the
first pull if you need identical labs.
