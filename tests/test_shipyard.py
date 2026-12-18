"""Shipyard's rules: the hook refuses what the README says it does, install.sh replaces nothing, and no file holds
personal data. Every git call runs without the caller's GIT_* variables: run from a hook, they would point each test
repository's commands at the caller's real one.
"""

import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRIVATE_NAMES = ROOT / ".git" / "info" / "private-names"


def clean_environment(home: str) -> dict[str, str]:
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment.update(
        HOME=home,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_AUTHOR_NAME="Test",
        GIT_AUTHOR_EMAIL="test@example.invalid",
        GIT_COMMITTER_NAME="Test",
        GIT_COMMITTER_EMAIL="test@example.invalid",
    )
    return environment


class Sandbox(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        self.environment = clean_environment(str(self.folder))
        self.projects = self.folder / "projects"
        self.repo = self.projects / "App"
        self.repo.mkdir(parents=True)
        self.git("init", "-q", "-b", "main")

    def run_command(self, *command: str, cwd: Path) -> subprocess.CompletedProcess:
        return subprocess.run(command, cwd=cwd, env=self.environment, capture_output=True, text=True, check=False)

    def git(self, *args: str) -> subprocess.CompletedProcess:
        result = self.run_command("git", *args, cwd=self.repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def commit(self, name: str, text: str) -> subprocess.CompletedProcess:
        (self.repo / name).write_text(text, encoding="utf-8")
        self.git("add", "--", name)
        return self.run_command("git", "commit", "-q", "-m", "change", cwd=self.repo)

    def install(self) -> subprocess.CompletedProcess:
        config = self.folder / "studio.json"
        config.write_text(json.dumps({"projects_dir": str(self.projects), "repos": ["App"]}), encoding="utf-8")
        return self.run_command("/bin/sh", str(ROOT / "install.sh"), str(config), cwd=ROOT)


class HookTests(Sandbox):
    def setUp(self) -> None:
        super().setUp()
        self.git("config", "core.hooksPath", str(ROOT / "tools" / "hooks"))

    def test_each_listed_habit_is_refused(self) -> None:
        cases = {
            "A.swift": ("let a = try? f()\n", "try? hides errors"),
            "B.swift": ("let b = d[k]!\n", "force operation"),
            "C.swift": ("switch x {\ndefault:\n    break\n}\n", "default: in switch"),
            "d.py": ("try:\n    pass\nexcept:\n    pass\n", "bare except:"),
            "e.ts": ("// @ts-ignore\nconst a = 1\n", "@ts-ignore"),
            "f.py": ('path = "/' + 'Users/someone/x"\n', "hardcoded user home path"),
            "g.bin": ("x" * (1024 * 1024 + 1), "1 MB limit"),
            "HANDOFF.md": ("line\n" * 160, "HANDOFF.md is 160L"),
        }
        for name, (text, words) in cases.items():
            with self.subTest(name=name):
                result = self.commit(name, text)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(words, result.stderr)
                self.git("rm", "-q", "--cached", name)
                (self.repo / name).unlink()

    def test_a_tooltip_sentence_over_20_words_is_refused(self) -> None:
        long = " ".join(["a"] * 21)
        full = " ".join(["a"] * 20)
        half = " ".join(["a"] * 11)
        block = f'view.help(\n    """\n    {half} \\\n    {half}\n    """)\n'
        cases = {
            "Call.swift": f'view.help("{long}")\n',
            "Hint.swift": f'view.accessibilityHint(Text("{long}"))\n',
            "Property.swift": f'button.toolTip = "{long}"\n',
            "Label.swift": f'let row = Row(about: "{long}")\n',
            "Constant.swift": f'let saveTip =\n    on\n    ? "Short." : "{long}"\n',
            "Computed.swift": f'var about: String {{\n    "{long}"\n}}\n',
            "Joined.swift": f'let row = Row(\n    help: "{half} "\n        + "{half}.")\n',
            "Block.swift": block,
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                result = self.commit(name, text)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("a tooltip sentence of", result.stderr)
                self.git("rm", "-q", "--cached", name)
                (self.repo / name).unlink()
        passing = {
            "Full.swift": f'view.help("{full}. {full}.")\n',
            "Other.swift": f'let tip = word\nlog("{long}")\n',
            "Allowed.swift": f'view.help("{long}")  // ok: a fixture\n',
        }
        for name, text in passing.items():
            with self.subTest(name=name):
                result = self.commit(name, text)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_value_and_an_await_in_one_return_of_a_task_with_a_catch_is_refused(self) -> None:
        task = "group.addTask {\n    do {\n        %s\n    } catch {\n        return (index, nil)\n    }\n}\n"
        bound = "let value = try await work(item)\n        return (index, value)"
        cases = {
            "Tuple.swift": (task % "return (index, try await work(item))", 3),
            "Lines.swift": (task % "return (\n            index,\n            try await work(item)\n        )", 3),
            "Call.swift": (task % "return Printed(index, try await work(item))", 3),
            "Bound.swift": (task % bound, None),
            "Alone.swift": (task % "return try await work(item)", None),
            "Nested.swift": (task % "return (try await work(index, item))", None),
            "NoCatch.swift": ("group.addTask {\n    return (index, try await work(item))\n}\n", None),
            "NoTask.swift": ("func run() async throws -> (Int, Int) {\n    return (1, try await work())\n}\n", None),
        }
        for name, (text, _) in cases.items():
            (self.repo / name).write_text(text, encoding="utf-8")
        self.git("add", "-A")
        result = self.run_command("git", "commit", "-q", "-m", "change", cwd=self.repo)
        self.assertNotEqual(result.returncode, 0)
        refused = re.findall(r"(\w+\.swift):(\d+): a return that holds a value", result.stderr)
        self.assertEqual(sorted(refused), sorted((name, str(line)) for name, (_, line) in cases.items() if line))

    def test_no_list_lets_a_new_save_or_a_new_file_over_10_mb_through(self) -> None:
        self.assertEqual(self.commit(".big-ok", "huge.txt\nslot1.sav\n").returncode, 0)
        cases = {
            "huge.txt": ("x" * (10 * 1024 * 1024 + 1), "a new file over 10 MB"),
            "slot1.sav": ("gold 1\n", "a save file"),
        }
        for name, (text, words) in cases.items():
            with self.subTest(name=name):
                result = self.commit(name, text)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(words, result.stderr)
                self.git("rm", "-q", "--cached", name)

    def test_a_gitignore_that_ignores_a_tracked_file_is_refused(self) -> None:
        self.assertEqual(self.commit("notes.txt", "a\n").returncode, 0)
        result = self.commit(".gitignore", "*.txt\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("notes.txt:1: tracked, but .gitignore ignores it", result.stderr)
        result = self.commit(".gitignore", "*.log\n")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_reason_on_the_line_above_lets_a_force_through(self) -> None:
        result = self.commit("A.swift", '// why: a literal that parses\nlet u = URL(string: "a:b")!\n')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_an_unusual_name_or_diff_setting_hides_nothing(self) -> None:
        self.git("config", "color.ui", "always")
        result = self.commit("caf\u00e9.py", "try:\n    pass\nexcept:\n    pass\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bare except:", result.stderr)

    def test_a_failed_git_call_refuses_the_commit(self) -> None:
        checker = str(ROOT / "tools" / "checks" / "staged.py")
        result = self.run_command("python3", "-I", checker, str(self.folder / "no-repository"), cwd=self.folder)
        self.assertNotEqual(result.returncode, 0)

    def test_the_repositorys_own_hook_still_refuses(self) -> None:
        own = self.repo / ".githooks" / "pre-commit"
        own.parent.mkdir()
        own.write_text("#!/bin/sh\necho own-hook-says-no >&2\nexit 1\n", encoding="utf-8")
        own.chmod(0o755)
        result = self.commit("a.txt", "a\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("own-hook-says-no", result.stderr)


class InstallTests(Sandbox):
    def test_it_wires_a_clean_repository(self) -> None:
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.git("config", "core.hooksPath").stdout.strip(), str(ROOT / "tools" / "hooks"))

    def test_it_replaces_no_hook_setup_and_no_rule_file_of_yours(self) -> None:
        self.git("config", "core.hooksPath", "mine")
        (self.projects / "CLAUDE.md").write_text("mine\n", encoding="utf-8")
        result = self.install()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(self.git("config", "core.hooksPath").stdout.strip(), "mine")
        self.assertEqual((self.projects / "CLAUDE.md").read_text(encoding="utf-8"), "mine\n")


class PulseTests(Sandbox):
    def test_it_reports_new_changed_and_missing_repositories(self) -> None:
        (self.repo / "a.txt").write_text("a\n", encoding="utf-8")
        config = self.folder / "studio.json"
        config.write_text(json.dumps({"projects_dir": str(self.projects), "repos": ["App", "Gone"]}), encoding="utf-8")
        script = str(ROOT / "tools" / "pulse.py")
        result = self.run_command("python3", "-I", script, "--config", str(config), cwd=self.folder)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"App +main +1 +- .*no commit")
        self.assertRegex(result.stdout, r"Gone +\(not a git repo\)")


PERSONAL = {
    "a home folder path": re.compile(r"/(?:Users|home)/(?!someone/)[A-Za-z0-9._-]+"),
    "a device id": re.compile(r"\b[0-9A-F]{8}-[0-9A-F]{16}\b"),
    "a session or device UUID": re.compile(r"\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b"),
    "an email address": re.compile(r"\b[\w.+-]+@(?!example\.)[\w-]+\.[A-Za-z]{2,}\b"),
}


def publishable_files() -> list[Path]:
    """Every file git would publish: tracked, and new ones it does not ignore."""
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    listing = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        env=environment,
        capture_output=True,
        check=True,
    )
    return [ROOT / name for name in listing.stdout.decode().split("\0") if name]


@unittest.skipUnless((ROOT / ".git").exists(), "not a git clone: git lists the files to scan")
class PrivacyTests(unittest.TestCase):
    def scan(self, patterns: dict[str, re.Pattern[str]]) -> list[str]:
        files = publishable_files()
        self.assertTrue(files, "nothing to scan")
        return [
            f"{path.relative_to(ROOT)}: {what}: {found.group(0)}"
            for path in files
            if path.is_file()
            for what, pattern in patterns.items()
            for found in pattern.finditer(f"{path.relative_to(ROOT)}\n{path.read_text(encoding='utf-8')}")
        ]

    def test_no_file_holds_personal_data(self) -> None:
        self.assertEqual(self.scan(PERSONAL), [])

    def test_no_file_holds_a_private_name(self) -> None:
        # The names are private themselves, so the maintainer's list lives outside what git publishes.
        if not PRIVATE_NAMES.is_file():
            self.skipTest("no .git/info/private-names on this clone")
        names = [line.strip() for line in PRIVATE_NAMES.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertTrue(names, "an empty list checks nothing")
        pattern = re.compile("|".join(rf"(?<![A-Za-z]){re.escape(name)}(?![a-z])" for name in names), re.IGNORECASE)
        self.assertEqual(self.scan({"a private name": pattern}), [])


if __name__ == "__main__":
    unittest.main()
