# Postgres + pgvector for Chapter 8

The compliance knowledge base lives in one table, `kb_chunks`, with an HNSW
index for cosine search. `scripts/erase_subject.py` and the erasure demo also
use a small `finding_memory` table here.

## First run

From `deploy/pgvector/` (it never overwrites an existing file):

```bash
[ -f .env ] || printf 'PGVECTOR_PASSWORD=%s\n' "$(openssl rand -hex 16)" > .env
```

```bash
docker compose up -d
```

Then add the matching URL to the repo's `.env` (host port 5433, user and
database `kb`):

```
DATABASE_URL=postgresql://kb:<the password from deploy/pgvector/.env>@localhost:5433/kb
```

Load the knowledge base from the repo root:

```bash
python -m reviewer.kb.ingest kb/sources
```

The extension, table and index are created by `ingest`, not by this
container, so the same code works against any Postgres with pgvector.

## Stop or reset

`docker compose down` stops it and keeps the data. Adding `-v` also deletes
the volume, and with it the knowledge base and `finding_memory`.
