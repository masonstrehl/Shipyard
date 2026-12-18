#!/usr/bin/env python3
"""Shipyard mechanical pre-commit habit checker.

Inspects ONLY staged index content (never the working tree). Line rules check
added lines only so legacy code never blocks unrelated commits; file rules check
the staged file as a whole.

Exemptions:
- Add `// ok: <reason>` or `# ok: <reason>` on the line for line rules that allow it.
- Swift force ops (`try!`, `as!`, `x!`, `fatalError`) require `// why: <invariant>`
  on the same line or the line immediately above.
- Optional repo-root allowlists (one path/prefix per line, `#` comments):
  `.path-ok`, `.big-ok`, `.renames` (`old -> new`). No list lets a new save file or a new file over 10 MB pass.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable

OK = re.compile(r"(//|#)\s*ok:\s*\S")
WHY = re.compile(r"//\s*why:\s*\S")
BIG_BYTES = 1024 * 1024
HUGE_BYTES = 10 * 1024 * 1024
SAVES = {".sav", ".srm"}  # game save files: a person's own data
HANDOFF_BYTES = 15 * 1024
HANDOFF_LINES = 150

SWIFT_STRING = re.compile(r'"(?:[^"\\\n]|\\.)*"')
SWIFT_COMMENT = re.compile(r"//.*$")
HOME_PATH = re.compile(r"/(?:Users|home)/[A-Za-z0-9._-]+/")

# The tokens of a whole Swift file, as the tooltip rule reads it: a comment, a string with its interpolations, a word,
# a line end, or one other character.
INTERPOLATION = r"\\\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)"
SWIFT_TOKEN = re.compile(
    r'//[^\n]*|/\*.*?\*/|""".*?"""|"(?:' + INTERPOLATION + r'|\\.|[^"\\\n])*"|\w+|\n|\S', re.DOTALL
)
TOOLTIP_CALLS = {"help", "accessibilityHint"}
# A label, constant or property whose name says it holds help text: `help:`, `about:`, `saveTip =`.
TOOLTIP_NAME = re.compile(r"(help|info|hint|note|footer|about|tip|toolTip)|\w+(Help|Info|Hint|Note|Footer|About|Tip)")
TOOLTIP_WORDS = 20

# What opens a task body in Swift, and a `return` of a tuple or a call.
TASK_BODY = re.compile(r"\b(addTask|addTaskUnlessCancelled|Task|detached)\b")
RETURN_WITH_ARGUMENTS = re.compile(r"\breturn\s+(?:[A-Za-z_][\w.]*)?\(")
DEPTH = {"(": 1, "{": 1, "[": 1, ")": -1, "}": -1, "]": -1}


def suffix(path: str) -> str:
    return PurePosixPath(path).suffix.lower()


def is_swift(path: str) -> bool:
    return suffix(path) == ".swift"


def is_python(path: str) -> bool:
    return suffix(path) == ".py"


def is_ts_js(path: str) -> bool:
    return suffix(path) in {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"}


def is_archived(path: str) -> bool:
    return path.startswith("docs/archive/") or "/docs/archive/" in path


def swift_code(line: str) -> str:
    return SWIFT_COMMENT.sub("", SWIFT_STRING.sub('""', line))


@dataclass(frozen=True)
class LineRule:
    pattern: re.Pattern[str]
    applies: Callable[[str], bool]
    why: str
    exception: re.Pattern[str] | None = OK
    above: bool = False
    code_only: bool = False
    exempt_list: str | None = None


LINE_RULES: list[LineRule] = [
    LineRule(
        re.compile(r"\btry\?"),
        is_swift,
        "try? hides errors: handle or throw explicitly",
        code_only=True,
    ),
    LineRule(
        re.compile(r"\btry!|\bas!|\bfatalError\(|\bpreconditionFailure\(|[\w)\]]!(?!=)"),
        is_swift,
        "force operation needs `// why: <invariant>` on its line or the line above",
        exception=WHY,
        above=True,
        code_only=True,
    ),
    LineRule(
        re.compile(r"^\s*default\s*:"),
        is_swift,
        "default: in switch hides new enum cases (`// ok: system enum` if external)",
        code_only=True,
    ),
    LineRule(
        re.compile(r"^\s*except\s*:"),
        is_python,
        "bare except: hides errors; catch a specific exception",
    ),
    LineRule(
        re.compile(r"@ts-ignore|@ts-nocheck"),
        is_ts_js,
        "@ts-ignore/@ts-nocheck silences type errors; fix the type or add `// ok: <why>`",
    ),
    LineRule(
        HOME_PATH,
        lambda p: not is_archived(p),
        "hardcoded user home path; use relative paths, config, or Path.home() (`.path-ok` to exempt)",
        exempt_list=".path-ok",
    ),
]


def run_git(repo: Path, *args: str, binary: bool = False, stdin: bytes | None = None) -> bytes | str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        input=stdin,
        capture_output=True,
        check=True,  # a failed git call refuses the commit: an empty answer would pass it unread
    )
    return res.stdout if binary else res.stdout.decode("utf-8", errors="replace")


def load_list(repo: Path, filename: str) -> list[str]:
    if not run_git(repo, "ls-files", "--", filename):
        return []
    entries = []
    for raw in str(run_git(repo, "show", f":{filename}")).splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            entries.append(line)
    return entries


def is_exempt(path: str, entries: list[str]) -> bool:
    for entry in entries:
        e = entry.rstrip("/")
        if path == e or path.startswith(e + "/"):
            return True
    return False


def staged_files(repo: Path, kinds: str) -> list[str]:
    """The staged files of the given git diff kinds (A new, C copied, M changed, R moved, D deleted)."""
    # -z gives names unquoted; -M finds moves whatever the person's settings; a submodule entry holds no text to read.
    out = run_git(
        repo, "diff", "--cached", "--name-only", "-z", "-M", f"--diff-filter={kinds}", "--ignore-submodules=all"
    )
    assert isinstance(out, str)
    return [name for name in out.split("\0") if name]


def tracked_but_ignored(repo: Path) -> list[str]:
    """The tracked files that the staged `.gitignore` files ignore. git reads ignore patterns from a working tree, so
    the staged copies are written into an empty one."""
    rules = run_git(repo, "ls-files", "-z", "--", ":(glob)**/.gitignore", binary=True)
    assert isinstance(rules, bytes)
    with tempfile.TemporaryDirectory() as tree:
        run_git(repo, "checkout-index", f"--prefix={tree}/", "-z", "--stdin", stdin=rules)
        out = run_git(repo, f"--work-tree={tree}", "ls-files", "-z", "-ci", "--exclude-per-directory=.gitignore")
    assert isinstance(out, str)
    return [name for name in out.split("\0") if name]


def added_lines_for_file(repo: Path, path: str) -> list[tuple[int, str]]:
    # The person's diff settings must not change the lines the rules read.
    diff = run_git(repo, "diff", "--cached", "-U0", "--no-color", "--no-ext-diff", "--no-textconv", "--", path)
    assert isinstance(diff, str)
    added: list[tuple[int, str]] = []
    lineno = 0
    for line in diff.splitlines():
        if line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            lineno = int(m.group(1)) if m else 0
        elif line.startswith("+") and not line.startswith("+++"):
            added.append((lineno, line[1:]))
            lineno += 1
    return added


def tooltip_starts(tokens: list[tuple[str, int]]) -> list[int]:
    """Where each tooltip text starts: after `.help(` or `.accessibilityHint(`, and after a help-text name and its
    `:` or `=` (`.name:` is a case of an enum, not a label)."""
    words = [token for token, _ in tokens]
    starts = []
    for i in range(1, len(words) - 1):
        word, before, after = words[i], words[i - 1], words[i + 1]
        called = word in TOOLTIP_CALLS and before == "." and after == "("
        named = TOOLTIP_NAME.fullmatch(word) and (after == "=" or (after == ":" and before != "."))
        if called or named:
            starts.append(i + 2)
    return starts


def tooltip_strings(tokens: list[tuple[str, int]], start: int) -> list[list[tuple[str, int]]]:
    """The string literals of the expression at `start`, each with its line; literals joined by `+` are one text."""
    depth, previous, texts = 0, "", []
    for i in range(start, len(tokens)):
        token, line = tokens[i]
        if token in ("(", "[", "{"):
            depth += 1
        elif token in (")", "]", "}"):
            if depth == 0:
                break
            depth -= 1
        elif depth == 0 and token in (",", ";"):
            break
        elif token == "\n":
            following = next((t for t, _ in tokens[i:] if t != "\n"), "")
            if depth == 0 and previous not in ("", "+", "?", ":", "=") and following not in ("+", "?", ":", "{"):
                break
            continue
        if token.startswith('"'):
            if previous == "+" and texts:
                texts[-1].append((token, line))
            else:
                texts.append([(token, line)])
        previous = token
    return texts


def longest_sentence(literals: list[tuple[str, int]]) -> int:
    """The words of the longest sentence of one text. An interpolation is one word."""
    text = "".join(token.strip('"') for token, _ in literals)
    text = re.sub(INTERPOLATION, "value", re.sub(r"\\\n\s*", "", text)).replace("\\n", "\n")
    sentences = re.split(r"(?<=[.!?])\s+|\n\s*\n|\\?n\n", text)
    return max(sum(1 for word in s.split() if any(c.isalnum() for c in word)) for s in sentences)


def long_tooltips(text: str, added: set[int]) -> list[tuple[int, int]]:
    """Each tooltip with an added line and a sentence over the limit: its line and that sentence's word count. A
    `// ok: <why>` on its first line passes it."""
    lines = text.split("\n")
    tokens, line = [], 1
    for match in SWIFT_TOKEN.finditer(text):
        token = match.group()
        if not token.startswith(("//", "/*")):
            tokens.append((token, line))
        line += token.count("\n")
    found = {}
    for start in tooltip_starts(tokens):
        for literals in tooltip_strings(tokens, start):
            first = literals[0][1]
            touched = {n for token, at in literals for n in range(at, at + token.count("\n") + 1)}
            words = longest_sentence(literals)
            if words > TOOLTIP_WORDS and touched & added and not OK.search(lines[first - 1]):
                found[first] = words
    return sorted(found.items())


def closing(code: str, opening: int) -> int | None:
    """The index of the bracket that closes the one at `opening`, or None."""
    depth = 0
    for i in range(opening, len(code)):
        depth += DEPTH.get(code[i], 0)
        if depth == 0:
            return i
    return None


def holds_value_and_await(inside: str) -> bool:
    """Whether the text between two brackets has an `await` and a comma that is not inside a deeper bracket."""
    depth, comma = 0, False
    for char in inside:
        depth += DEPTH.get(char, 0)
        comma = comma or (char == "," and depth == 0)
    return comma and re.search(r"\bawait\b", inside) is not None


def enclosing_braces(code: str, position: int) -> list[int]:
    """The index of each `{` whose body holds `position`, the innermost first."""
    braces, depth = [], 0
    for i in range(position - 1, -1, -1):
        if code[i] == "}":
            depth += 1
        elif code[i] == "{" and depth:
            depth -= 1
        elif code[i] == "{":
            braces.append(i)
    return braces


def is_task_body(code: str, brace: int) -> bool:
    start = max(code.rfind(char, 0, brace) for char in "{};") + 1
    return TASK_BODY.search(code, start, brace) is not None


def is_do_with_catch(code: str, brace: int) -> bool:
    end = closing(code, brace)
    return (
        re.search(r"\bdo\s*$", code[:brace]) is not None
        and end is not None
        and re.match(r"\s*catch\b", code[end + 1 :]) is not None
    )


def awaits_in_a_returned_tuple(text: str, added: set[int]) -> list[int]:
    """The added lines of a `return` that holds a value and an `await`, in a task body that has a `do` with a `catch`.
    Apple Swift 6.4.2 was seen to read a captured value as 0 there in a Release build."""
    lines = text.split("\n")
    code = "\n".join(map(swift_code, lines))
    found = []
    for match in RETURN_WITH_ARGUMENTS.finditer(code):
        number = code.count("\n", 0, match.start()) + 1
        end = closing(code, match.end() - 1)
        if number not in added or end is None or OK.search(lines[number - 1]):
            continue
        if not holds_value_and_await(code[match.end() : end]):
            continue
        braces = enclosing_braces(code, match.start())
        if any(is_task_body(code, b) for b in braces) and any(is_do_with_catch(code, b) for b in braces):
            found.append(number)
    return found


def check_repo(repo: Path) -> list[str]:
    hits: list[str] = []
    if any(PurePosixPath(path).name == ".gitignore" for path in staged_files(repo, "ACDMR")):
        hits += [
            f"pre-commit: {path}:1: tracked, but .gitignore ignores it; narrow the pattern"
            for path in tracked_but_ignored(repo)
        ]
    files = staged_files(repo, "ACMR")
    new = set(staged_files(repo, "A"))

    exempt_cache: dict[str, list[str]] = {}
    big_ok = load_list(repo, ".big-ok")
    renames = [
        tuple(part.strip() for part in line.split("->", 1)) for line in load_list(repo, ".renames") if "->" in line
    ]

    for path in files:
        blob = run_git(repo, "show", f":{path}", binary=True)
        assert isinstance(blob, bytes)

        if path in new and suffix(path) in SAVES:
            hits.append(f"pre-commit: {path}:1: a save file; keep saves out of git")
            continue

        if path in new and len(blob) > HUGE_BYTES:
            hits.append(f"pre-commit: {path}:1: a new file over 10 MB; keep it out of git")
            continue

        if len(blob) > BIG_BYTES and not is_exempt(path, big_ok):
            mb = len(blob) / (1024 * 1024)
            hits.append(f"pre-commit: {path}:1: file is {mb:.1f} MB (>1 MB limit; add to .big-ok if intentional)")
            continue

        if b"\x00" in blob[:4096]:
            continue

        text = blob.decode("utf-8", errors="replace")
        all_lines = text.splitlines()

        if PurePosixPath(path).name == "HANDOFF.md" and not is_archived(path):
            if len(blob) > HANDOFF_BYTES or len(all_lines) > HANDOFF_LINES:
                hits.append(
                    f"pre-commit: {path}:1: HANDOFF.md is {len(all_lines)}L / {len(blob) / 1024:.1f} KB "
                    f"(limit {HANDOFF_LINES}L / 15 KB; archive older history to docs/archive/)"
                )

        added = added_lines_for_file(repo, path)
        if is_swift(path):
            for lineno in awaits_in_a_returned_tuple(text, {number for number, _ in added}):
                hits.append(
                    f"pre-commit: {path}:{lineno}: a return that holds a value and an `await`, in a task body with a "
                    "do/catch, can read the value as 0 in a Release build; write `let value = try await ...` first"
                )
        if is_swift(path) and not path.endswith("Tests.swift"):
            for lineno, words in long_tooltips(text, {number for number, _ in added}):
                hits.append(
                    f"pre-commit: {path}:{lineno}: a tooltip sentence of {words} words; "
                    f"write at most {TOOLTIP_WORDS} in each"
                )
        for lineno, raw_line in added:
            prev_line = all_lines[lineno - 2] if lineno >= 2 and lineno - 2 < len(all_lines) else ""
            for old_name, new_name in renames:
                if old_name and re.search(rf"\b{re.escape(old_name)}\b", raw_line):
                    hits.append(f"pre-commit: {path}:{lineno}: retired name `{old_name}` (use `{new_name}`)")

            for rule in LINE_RULES:
                if not rule.applies(path):
                    continue
                if rule.exempt_list:
                    entries = exempt_cache.setdefault(rule.exempt_list, load_list(repo, rule.exempt_list))
                    if is_exempt(path, entries):
                        continue
                target = swift_code(raw_line) if rule.code_only else raw_line
                if not rule.pattern.search(target):
                    continue
                if rule.exception:
                    if rule.exception.search(raw_line):
                        continue
                    if rule.above and rule.exception.search(prev_line):
                        continue
                hits.append(f"pre-commit: {path}:{lineno}: {rule.why}")

    return hits


def main(argv: list[str]) -> int:
    repo = Path(argv[1]).resolve() if len(argv) > 1 else Path.cwd()
    hits = check_repo(repo)
    for hit in hits:
        print(hit, file=sys.stderr)
    return 1 if hits else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
