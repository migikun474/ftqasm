# CLAUDE.md — ftqasm

`ftqasm` is a fault-tolerance-aware compiler and circuit-testing tool for a subset of OpenQASM 3. It is written in Python with a hand-written PLY lexer and parser.

The owner is Sai (Amirishetty Sai Vignesh). This is a portfolio project, and every line of it may be discussed in an interview, so clarity beats cleverness.

## How to work

- **The plan:** `IMPLEMENTATION_PLAN.md` is the spec. `IMPLEMENTATION_LOG.md` records progress and is the source of truth for what is done.
- **The loop for every session:**
  1. Read the log.
  2. Read the plan's Overview.
  3. Read the next phase in full.
  4. Implement only that phase.
- **Do not pull work forward from later phases**, even if it looks convenient.
- **Ambiguity:** if the phase leaves something open (a value, an interface, a choice of library), finish everything that is clear, then stop. Ask all the open questions together. Do not quietly choose a default.
- **When a phase ends**, run the checks:
  - `ruff check .`
  - `ruff format --check .`
  - `pytest`
  - `ftqasm test examples/`, once Phase 6 exists
- Mark a phase Complete in the log only when all of those pass. Then write the log entry: what was built, files touched, key decisions, and how it was verified.
- **The phase-end check-in:** give Sai a short summary in plain language and wait for the go-ahead before starting the next phase.

## Learning notes

Sai is new to the stabilizer formalism and QEC. At the end of every phase, add a section to `docs/learning_notes.md`:

- **What this phase does**, in plain language.
- **The one QEC or compiler idea Sai should be able to explain in an interview.**
- **A tiny worked example.**

Keep each section under about 300 words.

## Code rules

- Type hints everywhere. Small functions. AST and IR nodes are frozen dataclasses.
- Every user-facing error has a file, line and column, and a message a person can act on.
- Do not print and continue on errors. Raise a specific exception, or collect errors and report them together.
- Every bug fix comes with a test that fails before the fix.
- Do not add a dependency without saying why in the log entry.

## Honesty rules

- Never fabricate results. Every number in the README or `docs/report.md` must come from a script in this repository, named next to the number.
- Facts taken from papers (noise-model rates, CNOT orderings) are cited with authors, year and title. If you cannot find the source, stop and ask; do not fill in from memory.
- State plainly what the existing tools (Qiskit QEC's `get_stim_circuits`, Qrisp's `to_stim` and `find_detectors`) already do. The new parts of this project are fault-tolerance checking, circuit tests and routing that keeps fault tolerance.

## Git

- Small commits with clear messages in the conventional-commit style (`feat(parser): ...`, `test(lexer): ...`, `docs: ...`).
- **Do not add `Co-Authored-By` trailers or any AI or Claude attribution** to commits, pull requests or files. Commits are Sai's.
- Never force-push, rewrite published history or push to `main` without Sai asking.
- Never submit jobs to IBM hardware without Sai's explicit approval of the runtime estimate (Phase 10).
