#!/bin/sh
# Links the shared rules into your projects folder and points each listed repo at the shared git hooks.
# It replaces nothing of yours: a rule file, link or hook setup it did not make is left as is and reported.
set -eu

SHIPYARD_DIR="$(cd "$(dirname "$0")" && pwd)"
CONFIG="${1:-$SHIPYARD_DIR/studio.json}"

if [ ! -f "$CONFIG" ]; then
  echo "No config found at $CONFIG" >&2
  echo "Copy studio.example.json to studio.json, edit your paths, then run ./install.sh again" >&2
  exit 1
fi

python3 -I - "$SHIPYARD_DIR" "$CONFIG" <<'PY'
import json
import os
import subprocess
import sys
from pathlib import Path

shipyard = Path(sys.argv[1]).resolve()
cfg = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
projects = Path(os.path.expanduser(cfg["projects_dir"])).resolve()
if not projects.is_dir():
    sys.exit(f"projects_dir does not exist: {projects}")
hooks = shipyard / "tools" / "hooks"
rules = shipyard / "rules" / "PROJECTS-RULES.md"
refused = []


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)


for filename in cfg.get("agent_rule_files", ["CLAUDE.md"]):
    link = projects / filename
    if link.is_symlink() and link.resolve() == rules:
        continue
    if link.is_symlink() or link.exists():
        refused.append(f"{link}: already there; merge or remove it yourself")
        continue
    link.symlink_to(rules)
    print(f"linked {link} -> {rules}")

for name in cfg.get("repos", []):
    repo = projects / name
    if not (repo / ".git").exists():
        refused.append(f"{name}: not a git repo")
        continue
    current = git(repo, "config", "--get", "core.hooksPath")
    if current.returncode not in (0, 1):
        refused.append(f"{name}: git config failed: {current.stderr.strip()}")
        continue
    if current.stdout.strip() not in ("", str(hooks)):
        refused.append(f"{name}: core.hooksPath is already {current.stdout.strip()}")
        continue
    common = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common.returncode != 0:
        refused.append(f"{name}: git failed: {common.stderr.strip()}")
        continue
    folder = Path(common.stdout.strip()) / "hooks"
    own = [p.name for p in folder.glob("*") if not p.name.endswith(".sample")] if folder.is_dir() else []
    if own and not current.stdout.strip():
        refused.append(f"{name}: has its own hooks ({', '.join(sorted(own))}); move them to .githooks/ first")
        continue
    git(repo, "config", "core.hooksPath", str(hooks)).check_returncode()
    print(f"wired the hooks on {name}")

for line in refused:
    print(f"skipped {line}", file=sys.stderr)
sys.exit(1 if refused else 0)
PY
