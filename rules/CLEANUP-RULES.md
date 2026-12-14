# The Warden's Judgment Rules

Mechanical habits (syntax, formatting, `try?`, bare `except:`, `default:`, missing `// why:`, file sizes) live in `tools/checks/staged.py`, never here. This file holds **judgment rules only**—capped at ~25 crisp rules.

## Core Principles
1. **Built right the first time:** No hacks, patches, or bolt-ons. Fix the root cause at the right layer and delete replaced code in the same change.
2. **One piece with inputs, never copies:** Same rule, filter, sort, or lookup in two places -> extract one shared helper. Differences are inputs, never `if app == X`.
3. **Use the owner, never a private copy:** Never build a second writer, starter, or platform type when an owner or shared core module already exists.
4. **Platform native first:** Custom controls/utilities must name the platform API checked and why it fell short.
5. **No dead code:** Delete unused functions, files, flags, and settings immediately. Never leave dead code commented out.
6. **State has one owner:** No parallel state kept in sync by hand; no two properties storing the same fact.
7. **No invented defaults:** Never use `?? fallback`, `""`, or `[]` to hide a missing or failed value.
8. **Types, not strings:** Never key logic, tags, or persistence on display strings.
9. **Nothing without a caller:** No parameter every caller fills identically, no unread model, no flag whose other branch lost its caller.
10. **Notes tell the truth:** Comments, READMEs, and `HANDOFF.md` must match the code at `HEAD`.
11. **Tests guard named rules:** No tests that pass on nothing, repeat implementation verbatim, or inject test-only hooks into production code.
12. **Fail distinctly:** Never swallow one error as another; fail-closed helpers catch and surface errors rather than hiding them.
13. **Concurrency & lifecycle:** No heavy synchronous work on the main/UI thread; every task, timer, and subscription ends cleanly on cancel/close; async callbacks never dereference freed raw pointers.
14. **Atomic user-data writes:** Write to a temp file, `fsync`, verify, then atomically rename. Migrations write the new state before forgetting the old.
15. **Clean sweeps on rename/delete:** Sweep renames and deletions across docs, scripts, keys, and logs; keep a legacy storage key only with a comment explaining why.
16. **One change per commit:** Don't bury behavior changes inside formatter passes or generated dumps.
17. **No leftover debug noise:** Remove diagnostic logs once a bug is solved; never log sensitive user data publicly.
