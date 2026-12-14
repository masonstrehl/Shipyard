#!/usr/bin/env python3
"""Pulse: 1-command live status board across all repos in studio.json."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def git(repo: Path, *args: str) -> str:
    res = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)
    return res.stdout.strip()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Shipyard Pulse: multi-repo status board")
    parser.add_argument("--config", required=True, help="Path to studio.json")
    args = parser.parse_args(argv[1:])

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    root = Path(os.path.expanduser(cfg["projects_dir"])).resolve()
    free_gb = shutil.disk_usage(root).free / (1024**3)
    floor_gb = cfg.get("disk_floor_gb", 50)
    disk_flag = " [LOW DISK]" if free_gb < floor_gb else ""
    print(f"Disk: {free_gb:.1f} GB free (floor {floor_gb} GB){disk_flag}\n")

    print(f"{'Repo':24s} {'Branch':16s} {'Dirty':6s} {'Ahead':6s} {'WT':3s} {'HANDOFF':12s} Last Commit")
    print("-" * 100)
    for rel in cfg.get("repos", []):
        repo = root / rel
        if not (repo / ".git").exists():
            print(f"{rel:24s} (not a git repo)")
            continue
        status = git(repo, "status", "--porcelain=v2", "--branch").splitlines()
        header = dict(line[2:].split(" ", 1) for line in status if line.startswith("# "))
        branch = header["branch.head"]
        dirty = sum(not line.startswith("# ") for line in status)
        # git gives no branch.ab line without a reachable upstream.
        ahead = header["branch.ab"].split()[0].lstrip("+") if "branch.ab" in header else "-"
        wts = sum(line.startswith("worktree ") for line in git(repo, "worktree", "list", "--porcelain").splitlines())
        handoff = repo / "HANDOFF.md"
        h_info = f"{len(handoff.read_text(errors='replace').splitlines())}L" if handoff.is_file() else "MISSING"
        last = "no commit" if header["branch.oid"] == "(initial)" else git(repo, "log", "-1", "--format=%cs %h %s")[:44]
        print(f"{rel:24s} {branch[:16]:16s} {dirty:<6d} {ahead:6s} {wts:<3d} {h_info:12s} {last}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
