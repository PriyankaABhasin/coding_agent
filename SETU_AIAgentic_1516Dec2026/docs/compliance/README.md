# Compliance templates (Chapter 8, Topics 71-80)

> **This is a training template, not legal advice.**

Pre-filled for the course stack: the reviewer (CLI and Temporal worker), the
model provider's API, Temporal, Langfuse, Postgres with pgvector, the code
host and the local `work/` folder. Every `TODO(org)` is something only your
organisation can answer: its legal entity, contracts, regions, retention
decisions and owners. Fill them in with your privacy lead or DPO.

| File | Topic | What it is |
|---|---|---|
| [data_map.md](data_map.md) | 71-72 | Every component, the data it receives, where it is stored, for how long, under which contract |
| [subprocessors.md](subprocessors.md) | 73 | Third parties that process personal data for you |
| [dpia_screening.md](dpia_screening.md) | 76-77 | Screening questions: is a full DPIA needed? |
| [ropa_entry.md](ropa_entry.md) | 78 | The Article 30 record of processing for this tool |
| [retention.md](retention.md) | 74-75 | Retention per store and how erasure works (`scripts/erase_subject.py`) |

Cite the articles these templates refer to from `kb/sources/gdpr/`, not
from memory.
