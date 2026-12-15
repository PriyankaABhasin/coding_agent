# Chapter 8 demos

| Demo | Topic | Needs | Shows |
|------|-------|-------|-------|
| `python -m demos.ch8.d01_chunking` | 68 | pgvector container, `DATABASE_URL` | The same sources cut every 800 characters and per control, five queries, and whether the top hit carries the control ID to cite. |
| `python -m demos.ch8.d02_citation_check` | 70 | nothing | A compliance finding citing a real-looking control it never retrieved is rejected by name; the repair cites a returned control and passes. |
| `python -m demos.ch8.d03_erasure` | 75 | pgvector container, `DATABASE_URL` | Subject-tagged spans and `finding_memory` rows, `erase_subject --tag`, and both stores checked afterwards. |

Start the database first (`deploy/pgvector/README.md`). The first run of d01
or d03 downloads the embedding model once; after that everything is local.

Erasure for a real review:

```bash
python -m reviewer.review <sha> --subject TICKET-4711
python -m scripts.erase_subject --tag TICKET-4711 --dry-run
python -m scripts.erase_subject --tag TICKET-4711
```
