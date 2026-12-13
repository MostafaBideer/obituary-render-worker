# obituary-render-worker

One render cycle per run, started by the Supabase watchdog (workflow_dispatch) when a case is waiting.

- `pipeline/` is the approved render pipeline, unmodified (see pipeline/README.md and pipeline/DECISIONS.md).
- `run_cycle.py` supplies the key and work root, runs exactly one cycle, and exits with the pipeline's code.
- `sql/recover.sql` is the server-side watchdog: it re-queues a case whose claim died on a transient
  failure (max 3 attempts) and flags a case that needs the owner. It never touches a gate.

The worker only claims, renders, uploads and posts /result. It never reviews, approves or publishes.
A case that stops at a gate stays stopped and is reported; nothing is guessed.
