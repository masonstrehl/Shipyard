#!/usr/bin/env python3
"""Quartermaster: clears build leftovers out of the repositories in studio.json, and names what is untidy in them.

    python3 -I tools/quartermaster.py --config studio.json            dry run: prints the plan, changes nothing
    python3 -I tools/quartermaster.py --config studio.json --apply    moves the plan into the trash, deletes nothing
    python3 -I tools/quartermaster.py --config studio.json --purge    deletes trash days older than 7 days

--apply moves three things into <projects_dir>/.shipyard-trash/<day>/<original path>: `.DS_Store` files, `__pycache__`
folders, and git-ignored `build` and `dist` folders that were quiet for 14 days. It looks only in folders where git
tracks a file, so a folder you never committed is not searched.

It keeps anything that git tracks, that holds a .git, that holds a protected file, that changed in the last 6 hours,
that lies behind a link, or that holds a mount. What it cannot read or judge, it keeps and reports. Each item is judged
again just before it moves. A move is a rename on one disk: never a copy, never over a file that is already there.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import enum
import fcntl
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

HOUR, DAY = 3600, 86400
FRESH_S = 6 * HOUR
TRASH_KEEP_DAYS = 7
WORKTREE_QUIET_DAYS = 3
SCAN_LIMIT = 1_000_000  # entries one item may hold before it is kept unjudged
GIT_S = 30.0  # the longest one git call may take
TRASH = ".shipyard-trash"
MOUNTS = Path("/proc/self/mountinfo")  # Linux only: the one place that names a bind mount of the same disk
SETTINGS = {"projects_dir", "agent_rule_files", "disk_floor_gb", "cleanup", "repos"}
CLEANUP_SETTINGS = {"protect", "keep_builds"}
PROTECT = (
    "**/.env*",
    "**/.npmrc",
    "**/.netrc",
    "**/*.pem",
    "**/*.key",
    "**/*.p12",
    "**/*.p8",
    "**/*.pfx",
    "**/*.jks",
    "**/*.keystore",
    "**/id_*",
    "**/*.db*",
    "**/*.sqlite*",
    "**/saves/**",
    "**/*.sav",
    "**/*.srm",
    "**/*.ipa",
    "**/*.app",
)


class Blocked(Exception):
    """Something cannot be judged safely, so it stays as it is."""


class Rule(enum.Enum):
    """What may move, and how long everything in it must be quiet first."""

    FINDER = ("Finder file", FRESH_S)
    PYCACHE = ("Python cache", FRESH_S)
    BUILD = ("build folder", 14 * DAY)

    def __init__(self, label: str, quiet_s: float):
        self.label, self.quiet_s = label, quiet_s


FOLDER_RULES = {"__pycache__": Rule.PYCACHE, "build": Rule.BUILD, "dist": Rule.BUILD}


@dataclass(frozen=True)
class Settings:
    projects: Path
    repos: tuple[str, ...]
    protect: re.Pattern[str]
    keep_builds: frozenset[str]

    @property
    def trash(self) -> Path:
        return self.projects / TRASH

    def protects(self, path: Path) -> bool:
        return self.protect.fullmatch(key(path.relative_to(self.projects).as_posix())) is not None


@dataclass(frozen=True)
class Repo:
    """One repository and its git facts, read once."""

    name: str
    path: Path
    folders: tuple[str, ...]  # every folder that holds a tracked file, "." first
    tracked: frozenset[str]  # every tracked file and every folder that holds one, by `key`
    ignored: frozenset[str]  # the folders git ignores, each named at its top, by `accents`: `Build` is not `build`


@dataclass(frozen=True)
class Step:
    repo: Repo
    rule: Rule
    path: Path
    size: int


@dataclass(frozen=True)
class TrashDay:
    path: Path
    size: int


@dataclass
class Plan:
    moves: list[Step] = field(default_factory=list)
    purges: list[TrashDay] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)


# ---------- settings ----------


def accents(name: str) -> str:
    """A name with each accent stored one way: a Mac's disk and a person's keyboard can differ."""
    return unicodedata.normalize("NFC", name)


def key(name: str) -> str:
    """A name without regard to case or accents' storage, for the checks that keep things: a wrong match keeps more."""
    return accents(name).casefold()


def globs_regex(patterns: tuple[str, ...]) -> re.Pattern[str]:
    """Any of the protect patterns over the `key` of a path below the projects folder: "**/" is any folders or none,
    "**" at the end is anything below, "*" is part of one name."""
    parts = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*"}
    each = (re.split(r"(\*\*/|\*\*|\*)", key(pattern)) for pattern in patterns)
    whole = "|".join("".join(parts.get(piece, re.escape(piece)) for piece in pieces) for pieces in each)
    return re.compile(whole, re.DOTALL)


def names(holder: dict, setting: str) -> tuple[str, ...]:
    """A list of names in the settings; none when the setting is absent. Any other shape stops the run: a protect list
    read wrong would protect nothing."""
    value = holder.get(setting, [])
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise Blocked(f"`{setting}` in the settings must be a list of names")
    return tuple(value)


def known(holder: dict, settings: set[str]) -> None:
    unknown = sorted(set(holder) - settings)
    if unknown:
        raise Blocked(f"unknown setting: {', '.join(unknown)} (known: {', '.join(sorted(settings))})")


def protect_pattern(pattern: str, repos: tuple[str, ...]) -> str:
    """The pattern without a slash at its end. One that can match nothing stops the run."""
    if re.search(r"^[/~!]|[?\[\\]|(^|/)\.\.?(/|$)|//", pattern):
        raise Blocked(
            f"protect pattern `{pattern}`: write a path below projects_dir, with only `*` and `**` as wildcards"
        )
    first = pattern.split("/")[0]
    if "*" not in first and key(first) not in {key(repo.split("/")[0]) for repo in repos}:
        raise Blocked(f"protect pattern `{pattern}` starts with `{first}`, which `repos` does not list")
    return pattern.rstrip("/")


def read_settings(config: Path) -> Settings:
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
    except ValueError as error:
        raise Blocked(f"{config} is not JSON: {error}") from error
    if not isinstance(data, dict) or not isinstance(data.get("projects_dir"), str) or not data["projects_dir"]:
        raise Blocked(f"{config} names no projects_dir")
    known(data, SETTINGS)
    cleanup = data.get("cleanup", {})
    if not isinstance(cleanup, dict):
        raise Blocked("`cleanup` in the settings must be an object")
    known(cleanup, CLEANUP_SETTINGS)
    projects = Path(data["projects_dir"]).expanduser().resolve()
    if not projects.is_dir():
        raise Blocked(f"projects_dir is not a folder: {projects}")
    home = Path.home().resolve()
    if any(projects.samefile(place) for place in (home, *home.parents)):
        raise Blocked(f"projects_dir is the home folder or holds it: {projects}")
    repos, keep_builds = names(data, "repos"), names(cleanup, "keep_builds")
    unknown = sorted(set(keep_builds) - set(repos))
    if unknown:
        raise Blocked(f"keep_builds names what `repos` does not list: {', '.join(unknown)}")
    protect = globs_regex((*PROTECT, *(protect_pattern(pattern, repos) for pattern in names(cleanup, "protect"))))
    return Settings(projects, repos, protect, frozenset(keep_builds))


# ---------- git ----------


def git(repo: Path, *args: str) -> str:
    """git's answer for that repository. A failure or a timeout raises Blocked: an empty answer would read as "nothing
    is tracked". The caller's GIT_* settings are dropped, since a hook sets them to its own repository."""
    environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    command = ["git", "-C", str(repo), "-c", "core.fsmonitor=false", *args]
    try:
        done = subprocess.run(command, check=False, env=environment, capture_output=True, timeout=GIT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Blocked(f"git {args[0]}: {error}") from error
    if done.returncode != 0:
        raise Blocked(f"git {args[0]}: exit {done.returncode}: {os.fsdecode(done.stderr).strip()[:200]}")
    return os.fsdecode(done.stdout)


def read_repo(settings: Settings, name: str) -> Repo:
    path = settings.projects / name
    if path.resolve() != path or settings.projects not in path.parents:
        raise Blocked("not a plain folder below projects_dir")
    if not (path / ".git").exists():
        raise Blocked("not a git repository")
    files = [file for file in git(path, "ls-files", "-z").split("\0") if file]
    folders = {".", *(str(above) for file in files for above in PurePosixPath(file).parents)}
    others = git(path, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory").split("\0")
    return Repo(
        name,
        path,
        tuple(sorted(folders)),
        frozenset(map(key, (*files, *folders))),
        frozenset(accents(other.rstrip("/")) for other in others if other.endswith("/")),
    )


# ---------- the judgement ----------


@dataclass(frozen=True)
class Contents:
    newest: float
    size: int
    git: bool
    protected: Path | None


def mount_points() -> frozenset[str]:
    """Where Linux has disks and folders mounted; none on a system without MOUNTS, where a mount is another disk."""
    if not MOUNTS.exists():
        return frozenset()
    places = (line.split(" ")[4] for line in os.fsdecode(MOUNTS.read_bytes()).splitlines())
    return frozenset(re.sub(r"\\([0-7]{3})", lambda code: chr(int(code[1], 8)), place) for place in places)


def contents(settings: Settings, path: Path) -> Contents:
    """What path and everything below it holds. Links are not followed. Raises Blocked at a mount, past SCAN_LIMIT, and
    at what it cannot read."""
    newest, size, has_git, protected, count = 0.0, 0, False, None, 0
    stack = [path]
    try:
        disk, mounts = os.lstat(path).st_dev, mount_points()
        while stack:
            here = stack.pop()
            count += 1
            if count > SCAN_LIMIT:
                raise Blocked(f"more than {SCAN_LIMIT} entries")
            found = os.lstat(here)
            if found.st_dev != disk or str(here) in mounts:
                raise Blocked(f"holds a mount: {here}")
            if stat.S_ISDIR(found.st_mode):
                with os.scandir(here) as entries:
                    stack.extend(Path(entry.path) for entry in entries)
            newest = max(newest, found.st_mtime)
            size += found.st_blocks * 512
            has_git = has_git or here.name == ".git"
            protected = protected or (here if settings.protects(here) else None)
    except OSError as error:  # it changed under the scan, or it cannot be read
        raise Blocked(str(error)) from error
    return Contents(newest, size, has_git, protected)


def judge(settings: Settings, repo: Repo, rule: Rule, path: Path, now: float) -> tuple[str | None, int]:
    """Why path must stay (None when it may move), and its size. Raises Blocked when it cannot tell."""
    inside = path.relative_to(repo.path).as_posix()
    if path.is_symlink() or path.parent.resolve() != path.parent:
        return "a link", 0
    if key(inside) in repo.tracked:
        return "tracked by git", 0
    if rule is Rule.BUILD and accents(inside) not in repo.ignored:
        return "not ignored by git", 0
    if rule is Rule.BUILD and repo.name in settings.keep_builds:
        return "in keep_builds", 0
    if any(settings.protects(above) for above in path.parents if settings.projects in above.parents):
        return "in a protected folder", 0
    found = contents(settings, path)
    if found.git:
        return "holds a .git", found.size
    if found.protected:
        return f"holds a protected file: {found.protected.relative_to(settings.projects)}", found.size
    age = now - found.newest
    if age < rule.quiet_s:
        return f"changed {max(age, 0) / DAY:.1f} days ago", found.size
    return None, found.size


def candidates(repo: Repo) -> Iterator[tuple[Rule, Path]]:
    """Every leftover by name, directly in a folder where git tracks a file."""
    for folder in repo.folders:
        here = repo.path / folder
        if not here.is_dir() or here.resolve() != here:
            continue
        with os.scandir(here) as entries:
            found = sorted(entries, key=lambda entry: entry.name)
        for entry in found:
            if entry.name == ".DS_Store" and entry.is_file(follow_symlinks=False):
                yield Rule.FINDER, Path(entry.path)
            elif entry.name in FOLDER_RULES and entry.is_dir(follow_symlinks=False):
                yield FOLDER_RULES[entry.name], Path(entry.path)


# ---------- the plan ----------


def make_plan(settings: Settings, now: float) -> Plan:
    plan = Plan()
    for name in settings.repos:
        try:
            repo = read_repo(settings, name)
            for rule, path in candidates(repo):
                offer(plan, settings, repo, rule, path, now)
        except (Blocked, OSError) as error:
            plan.kept.append(f"{name}: {error}")
    for day in old_trash_days(settings, now):
        try:
            plan.purges.append(TrashDay(day, contents(settings, day).size))
        except Blocked as error:
            plan.kept.append(f"{day}: {error}")
    return plan


def offer(plan: Plan, settings: Settings, repo: Repo, rule: Rule, path: Path, now: float) -> None:
    try:
        why, size = judge(settings, repo, rule, path, now)
    except Blocked as error:
        plan.kept.append(f"{path}: {error}")
        return
    if why is None:
        plan.moves.append(Step(repo, rule, path, size))
    elif rule is Rule.BUILD:  # a fresh cache is no news; a build folder that stays is
        plan.kept.append(f"{path}: {why}")


def old_trash_days(settings: Settings, now: float) -> list[Path]:
    """The trash's day folders older than TRASH_KEEP_DAYS. Nothing else in the trash is ever deleted."""
    trash, today, old = settings.trash, datetime.date.fromtimestamp(now), []
    if trash.is_symlink():
        raise Blocked(f"the trash is a link: {trash}")
    if not trash.exists():
        return old
    for entry in sorted(trash.iterdir()):
        if not re.fullmatch(r"\d{4}-\d\d-\d\d", entry.name) or entry.is_symlink() or not entry.is_dir():
            continue
        try:
            day = datetime.date.fromisoformat(entry.name)
        except ValueError:  # a name like 2026-13-40 is no day
            continue
        if (today - day).days > TRASH_KEEP_DAYS:
            old.append(entry)
    return old


# ---------- doing it ----------


@contextlib.contextmanager
def one_run(settings: Settings) -> Iterator[None]:
    """Holds the trash's lock for the run; a second run is refused."""
    if settings.trash.is_symlink():
        raise Blocked(f"the trash is a link: {settings.trash}")
    settings.trash.mkdir(mode=0o700, exist_ok=True)  # what a private folder held stays private
    with open(settings.trash / ".lock", "w", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise Blocked("another quartermaster run is active") from error
        yield


def apply(settings: Settings, steps: list[Step], now: float) -> tuple[list[str], list[str]]:
    """Moves each step into today's trash, with the git facts read again for this run. Returns what moved and what did
    not."""
    done, left = [], []
    day = settings.trash / datetime.date.fromtimestamp(now).isoformat()
    fresh: dict[str, Repo] = {}
    for step in steps:
        try:
            if step.repo.name not in fresh:
                fresh[step.repo.name] = read_repo(settings, step.repo.name)
            why, _ = judge(settings, fresh[step.repo.name], step.rule, step.path, now)
            if why:
                raise Blocked(why)
            move(step.path, day / step.path.relative_to(settings.projects))
            done.append(f"moved {step.path}")
        except (Blocked, OSError) as error:
            left.append(f"{step.path}: {error}")
    return done, left


def move(path: Path, target: Path) -> None:
    if os.path.lexists(target):
        raise Blocked(f"the trash already holds {target}")
    if any(above.is_symlink() for above in target.parents):
        raise Blocked(f"a link in the trash: {target.parent}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if os.lstat(path).st_dev != os.lstat(target.parent).st_dev:
        raise Blocked("the trash is on another disk")
    os.rename(path, target)


def purge(settings: Settings, now: float) -> tuple[list[str], list[str]]:
    """Deletes the old trash days. Returns what went and what did not."""
    done, left = [], []
    for day in old_trash_days(settings, now):
        try:
            contents(settings, day)  # a mount in it raises: a delete must never cross one
            shutil.rmtree(day)
            done.append(f"deleted {day}")
        except (Blocked, OSError) as error:
            left.append(f"{day}: {error}")
    return done, left


# ---------- what is untidy (read only) ----------


def untidy(settings: Settings, now: float) -> list[str]:
    """One line for each thing to tidy by hand in a listed repository."""
    out = []
    for name in settings.repos:
        repo = settings.projects / name
        if not (repo / ".git").exists():
            continue  # the plan says so
        try:
            out += [f"{name}: {line}" for line in findings(repo, now)]
        except (Blocked, OSError) as error:
            out.append(f"{name}: not read: {error}")
    return out


def findings(repo: Path, now: float) -> list[str]:
    found = []
    if not (repo / git(repo, "rev-parse", "--git-path", "hooks/pre-commit").rstrip("\n")).is_file():
        found.append("no pre-commit hook")
    for block in git(repo, "worktree", "list", "--porcelain").strip().split("\n\n")[1:]:
        tree = Path(block.splitlines()[0][len("worktree ") :])
        if not tree.exists():
            found.append(f"worktree {tree} is not there; if its disk is not just unplugged, run `git worktree prune`")
            continue
        index = tree / git(tree, "rev-parse", "--git-path", "index").rstrip("\n")
        quiet = (now - os.lstat(index).st_mtime) / DAY
        if quiet > WORKTREE_QUIET_DAYS:
            found.append(f"worktree {tree} is quiet for {quiet:.0f} days")
    branches = git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads", "refs/remotes/origin").split()
    base = next((name for name in ("origin/main", "origin/master", "main", "master") if name in branches), None)
    if base:
        # A branch that a worktree has checked out is in use: git prints an empty line for it.
        form = "--format=%(if)%(worktreepath)%(then)%(else)%(refname:short)%(end)"
        listed = git(repo, "for-each-ref", f"--merged={base}", form, "refs/heads").split()
        merged = [branch for branch in listed if branch not in {"main", "master"}]
        if merged:
            found.append(f"branches merged into {base}: {', '.join(merged)}")
    return found


# ---------- the report ----------


def human(size: int) -> str:
    return f"{size / 1e9:.2f} GB" if size >= 1e8 else f"{size / 1e6:.2f} MB"


def dry_run(plan: Plan) -> list[str]:
    total = human(sum(step.size for step in plan.moves))
    lines = [f"Dry run, nothing changed. --apply would move {len(plan.moves)} item(s), up to {total}:"]
    lines += [f"  {step.rule.label}: {step.path} (up to {human(step.size)})" for step in plan.moves]
    if plan.purges:
        lines.append(f"--purge would delete {len(plan.purges)} old trash day(s):")
        lines += [f"  {day.path} (up to {human(day.size)})" for day in plan.purges]
    lines.append(
        'Sizes say "up to": files can share disk blocks, and a shared block is free only when its last file goes.'
    )
    return lines


def section(title: str, lines: list[str]) -> list[str]:
    return [title, *(f"  {line}" for line in lines)] if lines else []


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--config", required=True, help="path to studio.json")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--apply", action="store_true", help="move the plan into the trash")
    action.add_argument("--purge", action="store_true", help=f"delete trash days older than {TRASH_KEEP_DAYS} days")
    args = parser.parse_args(argv[1:])
    now = time.time()
    left: list[str] = []
    try:
        settings = read_settings(Path(args.config))
        if args.purge:
            with one_run(settings):
                done, left = purge(settings, now)
            report = [f"Deleted {len(done)} old trash day(s).", *(f"  {line}" for line in done)]
        elif args.apply:
            with one_run(settings):
                plan = make_plan(settings, now)
                done, left = apply(settings, plan.moves, now)
            report = [f"Moved {len(done)} item(s) into {settings.trash}.", *(f"  {line}" for line in done)]
            report += section("Kept:", plan.kept)
        else:
            plan = make_plan(settings, now)
            report = dry_run(plan) + section("Kept:", plan.kept) + section("To tidy by hand:", untidy(settings, now))
    except (Blocked, OSError) as error:
        print(f"quartermaster stopped: {error}", file=sys.stderr)
        return 2
    print("\n".join(report + section("Not done:", left)))
    return 1 if left else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
