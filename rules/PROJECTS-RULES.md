# Projects Rules (Every Code Repo Under This Folder)

Each project lives in its own folder and may keep a local `CLAUDE.md` / `AGENTS.md` that adds to these rules and wins where they differ. Each project's goal and current state live in its root `HANDOFF.md`; `GOALS.md` at the workspace root is the single live index across all active projects.

## Core Directive
1. **Right the first time.** Fix the root cause at the right layer. No patches, fallbacks, retry loops, special-case flags, or stopgaps. Every fix deletes the code it replaces in the same commit, and the summary names what was deleted.
2. **Small.** New code replaces old code; no dead code and no second way to do one job. A change that grows the codebase says why in its commit.
3. **One core.** Logic used in two places lives once, in a shared module. Differences are inputs, never copies or `if app == X`. Every new app starts from your shared core library and checks its README + `FIX-LIBRARY.md` before writing a new helper or UI wrapper.
4. **Native first.** Use the platform's own API, control, icon, and terminology. Any custom replacement must name the platform API checked and why it cannot do the job.
5. **One owner per job.** One starter, writer, and opener per job; call the owner, never build a second.
6. **Checks follow risk.** Manual checks prove what a human sees; automated tests guard what a human cannot see (data integrity, concurrency, sync, timing). Each test guards one named rule; retire tests for bugs fixed for good. No sleeps or wall-clock waits in tests: wait on the exact event.
7. **Fast by construction.** Waited paths have concrete speed targets, measured at realistic data sizes.

## Code Rules
1. **No silent errors:** No `try?`, empty `catch`, bare `except:`, or invented default. Missing is `nil`/`None`; unreadable throws.
2. **Bounded lifecycles:** Every task, stream, and wait ends cleanly on success, cancel, and close; nothing runs after close.
3. **Bounded loops:** Every loop is bounded; repeated failure surfaces to the user, never spins silently.
4. **Atomic state:** A write and the state it changes commit in one transaction (temp file + atomic rename for disk writes).
5. **Intent-only comments:** Comments explain *why* (2–3% of lines), never bug history or narration of what code already says.
6. **Stable identity:** Elements whose contents change keep their identity; shown frames stay until their replacement draws.
7. **Exhaustive switches:** No `default:` over your own enums; let the compiler catch new cases.
8. **Types, not strings:** Use enums/types for states, modes, and keys; make invalid states unrepresentable.
9. **One source of truth per fact** (setting, state, path, schema).
10. **Pure core, thin edge:** Decide in plain, testable functions; save, send, and render in one thin edge layer.
11. **Assert invariants:** Loud in debug, free in release.
12. **Earned dependencies:** No new third-party dependency without naming why the platform cannot do the job.
13. **Rewrite cleaner:** Never copy legacy code just because it's easy; only port it if it is meaningfully better, and rewrite it cleanly.
14. **Plain tooltips:** Every tooltip, hover text and info text is written in ASD-STE100 Simplified Technical English: approved words, active voice, one idea per sentence, at most 20 words in a sentence (the commit hook checks the length in Swift).

## Tools Do the Checking
- Shared git hooks (`core.hooksPath`) run formatting, linting, and mechanical habit checks on staged changes; owned code builds with **zero warnings**.
- A `why:` or `ok:` exemption comment (`//` or `#`) must state an invariant that cannot fail—never a convenience shortcut (never `try!` on a throwing encoder or `as!` on unvalidated input).
- One logical change per commit; the message states what changed, why, and what it deleted.
- A rule break that draws 2 reviewer blocks across repositories becomes a check in `staged.py` (or a compiler warning), so the commit catches it instead of the review.
- **The Warden** reviews code changes before merge; merged code commits carry `Reviewed-By: Warden`.

## Working Rules
1. **Fix the class, not the line:** Grep for every copy of a bug pattern and fix all of them in the same change.
2. **Verify in code (`file:line`)** before putting any fact into a report or decision.
3. **Repo hygiene:** Every repo has `HANDOFF.md` ("Pick up here", <= 15 KB / 150 lines) and `TASKS.md` (open work only) at its root. Completed rows and old notes move to `docs/archive/`. The root holds only entry/config files: scripts go in `tools/`, working copies in `lanes/`. Remove a worktree/lane and delete its local branch in the same step its PR merges.
4. **One active focus:** Every active repo pins one `ACTIVE FOCUS` at the top of `HANDOFF.md`. Devs start no backlog or polish row until that focus passes or the Architect changes it. Waiting on hardware or a human check is never a reason to start a side-quest.
5. **Honest status:** Say "landed and ready for verification," never "works," until proven.
6. **Two-strike rule:** After two failed fixes, stop—two perspectives argue opposite root causes before a third attempt.
7. **Decisions:** Every question to the owner carries a plain *why* and a recommended default.
8. **Scoped briefs:** Agent briefs give absolute paths and exact target files; agents stay inside scope.
9. **Shift left:** Before coding a non-trivial change, answer 4 lines: (1) how it advances the `ACTIVE FOCUS`; (2) the root cause and what old code it deletes; (3) whether the platform SDK or your shared core library already does it; (4) what can fail: a cancel, a second run or a normal end in the middle; nothing there yet (empty, first start, zero); an item named by its place in a list or by an old copy; a main job that waits for an optional step; a delete or replace through a link, another disk or an edited list; work with no limit; an answer that failed or never came, read as "none" or "fine". Before asking the Warden, review your own `git diff main...HEAD` against `CLEANUP-RULES.md`.

## Machine Safety
- Never kill processes by broad pattern (`pkill -f`, `killall`); stop only PIDs you started.
- Keep large assets, user saves, secrets, and build outputs out of git (`.gitignore`).
- Never bypass git hooks (`--no-verify`) or weaken safety locks to make a task pass.
