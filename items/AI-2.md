title: Ask Your Diary (RAG over history)
state: idea
waits_on:
due:
size:
prs:
updated: 2026-12-31T22:47:12Z

**AI-2: Ask Your Diary (RAG over history).** Chat interface that answers questions about the diary's published entries: "When did we last go to the beach?" "What did Maya say about kindergarten?" Requires a vector or trigram index on `entries.body_markdown`. Architecture decision needed: `pgvector` (semantic similarity, higher query cost, new extension) vs. `pg_trgm` (keyword/fuzzy, lightweight, already available in Postgres). Flag this decision in `design/10-open-questions.md` before pulling into a wave. Likely files: new `routers/ask.py`, `services/rag.py`, Alembic migration for index.
