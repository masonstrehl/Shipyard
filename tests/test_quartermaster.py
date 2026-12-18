"""Quartermaster's guards: each case fails without the one it names. Everything happens in a temporary folder."""

import contextlib
import dataclasses
import datetime
import importlib.util
import io
import json
import os
import sys
import time
import unicodedata
from pathlib import Path
from unittest import mock

from test_shipyard import ROOT, Sandbox

spec = importlib.util.spec_from_file_location("quartermaster", ROOT / "tools" / "quartermaster.py")
qm = sys.modules["quartermaster"] = importlib.util.module_from_spec(spec)  # dataclasses read the module by name
spec.loader.exec_module(qm)

NOW = time.time()


class QuartermasterTests(Sandbox):
    def setUp(self) -> None:
        super().setUp()
        self.trash = self.projects / qm.TRASH
        self.config = self.folder / "studio.json"
        self.write_config()
        self.put("src/a.py")
        (self.repo / ".gitignore").write_text("build\ndist\n__pycache__\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "first")

    def write_config(self, **changes: object) -> None:
        data = {"projects_dir": str(self.projects), "repos": ["App"], **changes}
        self.config.write_text(json.dumps(data), encoding="utf-8")

    def put(self, name: str, days: float = 30) -> Path:
        """A file in the repository, with it and its folders as old as `days`."""
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
        for here in (path, *path.parents):
            if here == self.repo:
                break
            os.utime(here, (NOW - days * qm.DAY,) * 2)
        return path

    def on_another_disk(self, name: str) -> contextlib.AbstractContextManager:
        """Every file of that name reads as one on another disk."""
        real = os.lstat

        def lstat(path: object, **options: object) -> os.stat_result:
            found = real(path, **options)
            return os.stat_result((*found[:2], found.st_dev + 1, *found[3:10])) if Path(path).name == name else found

        return mock.patch.object(qm.os, "lstat", lstat)

    def run_tool(self, *flags: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = qm.main(["quartermaster", "--config", str(self.config), *flags])
        return code, out.getvalue()

    def moved(self) -> set[str]:
        day = self.trash / datetime.date.fromtimestamp(NOW).isoformat() / "App"
        return {path.relative_to(day).as_posix() for path in day.rglob("*") if path.is_file()}

    def test_a_dry_run_changes_nothing_and_apply_moves_only_old_leftovers(self) -> None:
        self.put("build/out.o")
        self.put("src/__pycache__/a.pyc")
        self.put("src/.DS_Store")
        self.put("dist/new.js", days=3)
        self.put("mine/build/out.o")  # nothing in `mine` is tracked: not searched
        code, text = self.run_tool()
        self.assertEqual(code, 0, text)
        self.assertIn("would move 3 item(s)", text)
        self.assertIn("dist: changed 3.0 days ago", text)
        self.assertFalse(self.trash.exists())
        code, text = self.run_tool("--apply")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.moved(), {"build/out.o", "src/__pycache__/a.pyc", "src/.DS_Store"})
        self.assertTrue((self.repo / "dist/new.js").exists())
        self.assertTrue((self.repo / "mine/build/out.o").exists())

    def test_a_build_folder_stays_for_each_guard(self) -> None:
        def tracked() -> None:
            self.put("build/kept.txt")
            self.git("add", "-f", "build/kept.txt")

        def not_ignored() -> None:
            (self.repo / ".gitignore").write_text("", encoding="utf-8")

        cases = {
            "tracked by git": tracked,
            "not ignored by git": not_ignored,
            "holds a .git": lambda: self.put("build/sub/.git/HEAD"),
            "holds a protected file": lambda: self.put("build/server.PEM"),
            "in keep_builds": lambda: self.write_config(cleanup={"keep_builds": ["App"]}),
            "holds a protected file: App/build/notes": lambda: self.write_config(cleanup={"protect": ["App/build/n*"]}),
            "holds a protected file: App/build/notes/x": lambda: self.write_config(cleanup={"protect": ["app/**/X/"]}),
            "in a protected folder": lambda: self.write_config(cleanup={"protect": ["App/"]}),
        }
        for words, prepare in cases.items():
            with self.subTest(words=words):
                self.put("build/notes/x")
                prepare()
                os.utime(self.repo / "build", (NOW - 30 * qm.DAY,) * 2)
                code, text = self.run_tool("--apply")
                self.assertEqual(code, 0, text)
                self.assertIn(words, text)
                self.assertTrue((self.repo / "build/notes/x").exists())
                self.git("reset", "-q", "--hard")
                self.run_command("rm", "-rf", "build", cwd=self.repo)
                self.write_config()

    def test_a_protected_name_matches_however_its_accent_is_stored(self) -> None:
        forms = [unicodedata.normalize(form, "caf\u00e9") for form in ("NFC", "NFD")]
        for typed, stored in (forms, reversed(forms)):
            self.write_config(cleanup={"protect": [f"App/**/{typed}"]})
            settings = qm.read_settings(self.config)
            self.assertTrue(settings.protects(self.repo / "build" / stored))

    def test_an_ignored_name_in_another_case_is_not_this_folder(self) -> None:
        self.put("build/out.o")
        settings = qm.read_settings(self.config)
        repo = dataclasses.replace(qm.read_repo(settings, "App"), ignored=frozenset({"Build"}))
        why, _ = qm.judge(settings, repo, qm.Rule.BUILD, self.repo / "build", NOW)
        self.assertEqual(why, "not ignored by git")

    def test_a_link_is_never_followed(self) -> None:
        outside = self.folder / "outside"
        outside.mkdir()
        (outside / "file").write_text("x", encoding="utf-8")
        (self.repo / "build").symlink_to(outside)
        self.run_command("mv", "src", str(self.folder / "moved-src"), cwd=self.repo)
        (self.folder / "moved-src" / "__pycache__").mkdir()
        (self.repo / "src").symlink_to(self.folder / "moved-src")
        code, text = self.run_tool("--apply")
        self.assertEqual(code, 0, text)
        self.assertIn("Moved 0 item(s)", text)
        self.assertTrue((outside / "file").exists())

    def test_each_step_is_judged_again_before_it_moves(self) -> None:
        self.put("build/out.o")
        settings = qm.read_settings(self.config)
        steps = qm.make_plan(settings, NOW).moves
        self.assertEqual(len(steps), 1)
        self.put("build/new.o", days=0)
        done, left = qm.apply(settings, steps, NOW)
        self.assertEqual(done, [])
        self.assertIn("changed", left[0])

    def test_a_move_never_replaces_what_the_trash_holds_and_never_leaves_the_disk(self) -> None:
        source = self.put("build/out.o")
        target = self.trash / "there"
        target.mkdir(parents=True)
        with self.assertRaisesRegex(qm.Blocked, "already holds"):
            qm.move(source, target)
        with self.on_another_disk("out.o"):
            with self.assertRaisesRegex(qm.Blocked, "another disk"):
                qm.move(source, self.trash / "new")
        (self.trash / "linked").symlink_to(self.folder)
        with self.assertRaisesRegex(qm.Blocked, "a link in the trash"):
            qm.move(source, self.trash / "linked/App/build")
        self.assertFalse((self.folder / "App").exists(), "nothing is made behind the link")
        self.assertTrue(source.exists())

    def test_a_mount_inside_a_folder_keeps_it(self) -> None:
        self.put("build/out.o")
        with self.on_another_disk("out.o"):
            with self.assertRaisesRegex(qm.Blocked, "holds a mount"):
                qm.contents(qm.read_settings(self.config), self.repo / "build")
        # A Linux bind mount of the same disk: only the mount list tells. A space in a name is written \\040 there.
        self.put("build/my data/out.o")
        mounts = self.folder / "mountinfo"
        place = str(self.repo / "build/my data").replace(" ", "\\040")
        mounts.write_text(f"36 35 8:1 /data {place} rw - ext4 /dev/sda1 rw\n", encoding="utf-8")
        with mock.patch.object(qm, "MOUNTS", mounts):
            with self.assertRaisesRegex(qm.Blocked, "holds a mount: .*my data"):
                qm.contents(qm.read_settings(self.config), self.repo / "build")

    def test_a_failed_git_call_keeps_the_whole_repository(self) -> None:
        self.put("build/out.o")
        (self.repo / ".git" / "index").write_text("broken", encoding="utf-8")
        code, text = self.run_tool("--apply")
        self.assertIn("App: git ls-files", text)
        self.assertTrue((self.repo / "build/out.o").exists(), code)

    def test_only_purge_deletes_and_only_trash_days_older_than_7_days(self) -> None:
        today = datetime.date.fromtimestamp(NOW)
        names = {days: (today - datetime.timedelta(days=days)).isoformat() for days in (7, 8)}
        for name in (*names.values(), "notes"):
            (self.trash / name).mkdir(parents=True)
            (self.trash / name / "file").write_text("x", encoding="utf-8")
        code, text = self.run_tool("--apply")
        self.assertEqual(code, 0, text)
        self.assertTrue((self.trash / names[8]).exists())
        code, text = self.run_tool("--purge")
        self.assertEqual(code, 0, text)
        self.assertFalse((self.trash / names[8]).exists())
        self.assertTrue((self.trash / names[7] / "file").exists())
        self.assertTrue((self.trash / "notes" / "file").exists())

    def test_a_second_run_and_a_linked_trash_are_refused(self) -> None:
        with qm.one_run(qm.read_settings(self.config)):
            self.assertEqual(self.run_tool("--apply")[0], 2)
        self.run_command("rm", "-rf", str(self.trash), cwd=self.repo)
        self.trash.symlink_to(self.folder)
        for flag in ("--apply", "--purge"):
            code, text = self.run_tool(flag)
            self.assertEqual(code, 2)
            self.assertIn("the trash is a link", text)

    def test_settings_that_cannot_be_right_stop_the_run(self) -> None:
        cases = {
            "holds it": {"projects_dir": str(Path.home())},
            "is the home folder": {"projects_dir": "/"},
            "not a folder": {"projects_dir": str(self.folder / "gone")},
            "names no projects_dir": {"projects_dir": ""},
            "must be a list": {"cleanup": {"protect": "App/**"}},
            "keep_builds names": {"cleanup": {"keep_builds": ["Ap"]}},
            "unknown setting: protected": {"cleanup": {"protected": ["App/**"]}},
            "unknown setting: clean_up": {"clean_up": {"protect": ["App/**"]}},
            "starts with `fixtures`": {"cleanup": {"protect": ["fixtures/**"]}},
            **{
                f"protect pattern `{pattern}`: write a path": {"cleanup": {"protect": [pattern]}}
                for pattern in ("/App/x", "./App/x", "../App/x", "~/App/x", "!App/x", "App/?", "App/[ab]", "App//x")
            },
        }
        for words, changes in cases.items():
            with self.subTest(words=words):
                self.write_config(**changes)
                code, text = self.run_tool("--apply")
                self.assertEqual(code, 2)
                self.assertIn(words, text)

    def test_a_listed_name_that_leaves_the_projects_folder_is_kept(self) -> None:
        self.write_config(repos=["../projects/App", ".", "Gone"])
        _, text = self.run_tool()
        self.assertIn("would move 0 item(s)", text)
        self.assertEqual(text.count("not a plain folder below projects_dir"), 2)
        self.assertIn("Gone: not a git repository", text)

    def test_it_names_what_to_tidy_by_hand(self) -> None:
        self.git("branch", "done")
        self.git("worktree", "add", "-q", "-b", "used", str(self.folder / "used"))
        self.git("worktree", "add", "-q", "-b", "lost", str(self.folder / "lost"))
        self.run_command("rm", "-rf", str(self.folder / "lost"), cwd=self.repo)
        with mock.patch.object(qm.time, "time", return_value=NOW + 5 * qm.DAY):
            _, text = self.run_tool()
        self.assertIn("App: no pre-commit hook", text)
        self.assertIn("used is quiet for 5 days", text)
        self.assertIn("lost is not there", text)
        self.assertIn("branches merged into main: done\n", text + "\n")
