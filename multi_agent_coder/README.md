# multi_agent_coder

Multi-agent coding system. Built so far: **Product Architect** and **Backend** agents.
Planned (not built): frontend, data modeling (raw SQL, no ORM), web-fetch docs, refactoring, QA.

Flow: brief -> `ArchitectAgent` -> validated `ArchitectureSpec` (JSON + Markdown) -> `BackendAgent` -> files on disk.

- Agents return strict JSON; invalid output (bad spec, syntax errors, ORM use, unsafe paths) is fed back to the model for up to 3 attempts.
- Backend code must use raw SQL behind repository modules (no ORM).

```bash
pip install anthropic pytest
export ANTHROPIC_API_KEY=...
python run.py "A todo app with users and tasks" -o out/    # add --design-only to stop at the spec
python -m pytest tests                                     # offline, uses a fake LLM
```
