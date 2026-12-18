# Shipyard

**Keep multi-project, AI-assisted codebases clean.** A small, git-native framework: shared rules in Markdown, one shared
commit hook, and two AI roles. Python 3 standard library, POSIX shell and Git; no other dependency. It works with any
coding agent, because the rules are files and the enforcement is in Git.

## The parts

| Where | What |
|---|---|
| `rules/PROJECTS-RULES.md` | The rules every project follows. |
| `rules/ARCHITECT.md` | The role that keeps direction and memory across projects. |
| `rules/WARDEN.md`, `rules/CLEANUP-RULES.md` | The role that reviews code, and its judgment rules. |
| `rules/packs/apple.md` | Extra review rules for Swift and SwiftUI. |
| `tools/hooks/`, `tools/checks/staged.py` | The shared commit hook and its checks. |
| `tools/pulse.py` | One table of every project: branch, changes, unpushed commits, handoff size, free disk. |
| `templates/` | Starter `HANDOFF.md`, `TASKS.md`, `GOALS.md` and `FIX-LIBRARY.md`. |

## What the hook refuses

It reads only what is staged, and line rules read only added lines, so old code never blocks a new commit.

- Swift `try?`, `default:`, and a force (`try!`, `as!`, `x!`, `fatalError`) without a `// why:` comment.
- A Python bare `except:`; `@ts-ignore` and `@ts-nocheck`.
- A home-folder path written into code (list the file in `.path-ok` to allow it).
- A retired name listed in `.renames` (`old -> new`).
- A file over 1 MB (list it in `.big-ok` to allow it).
- A new file over 10 MB, or a new save file (`.sav`, `.srm`). No list allows these.
- A `.gitignore` that ignores a tracked file.
- A `HANDOFF.md` over 150 lines or 15 KB.
- An empty commit message.

A repository's own `.githooks/pre-commit` and `.githooks/commit-msg` run after these checks.

## Start

```bash
git clone <this repository> shipyard
cd shipyard
cp studio.example.json studio.json
# Edit studio.json: your projects folder and repository names.
./install.sh
python3 -I tools/pulse.py --config studio.json
```

`install.sh` links the rules into your projects folder and points each listed repository at the hook. It replaces
nothing of yours: where a rule file or a hook setup is already there, it says so and leaves it.

You can take it in steps: the hook alone on one repository; then a reviewer session that reads `rules/WARDEN.md`; then
an architect session that reads `rules/ARCHITECT.md` across many repositories.

## Test

```bash
python3 -m unittest discover -s tests -v
```

## Licence

MIT. See `LICENSE`.
