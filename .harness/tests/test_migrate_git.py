"""migrate_project.py makes a local git repository in an empty folder, and only there.

Real git, in throwaway folders (never in this repository). The identity comes from the
environment, and GIT_CONFIG_GLOBAL points to an empty file, so the tests pass on a machine
with no git identity as well.
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".harness" / "bin" / "migrate_project.py"
BRING = ROOT / "plugins" / "serenissima-harness" / "scripts" / "bring_harness.py"
HAVE_GIT = shutil.which("git") is not None
IDENTITY = {"GIT_AUTHOR_NAME": "Test Person", "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "Test Person", "GIT_COMMITTER_EMAIL": "test@example.invalid"}


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@unittest.skipUnless(HAVE_GIT, "git is needed")
class GitCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        self.empty_config = self.base / "empty-gitconfig"
        self.empty_config.write_text("")
        self.project = self.base / "project"
        self.project.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def env(self, identity=True, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(HOME=str(self.home), GIT_CONFIG_GLOBAL=str(self.empty_config), GIT_CONFIG_NOSYSTEM="1",
                   GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="user.useConfigOnly", GIT_CONFIG_VALUE_0="true")
        if identity:
            env.update(IDENTITY)
        env.update(extra)
        return env

    def migrate(self, *flags, target=None, **kw):
        return subprocess.run([sys.executable, str(SCRIPT), str(target or self.project), *flags],
                              capture_output=True, text=True, env=self.env(**kw))

    def git(self, *args, cwd=None):
        return subprocess.run(["git"] + list(args), cwd=str(cwd or self.project), capture_output=True,
                              text=True, env=self.env()).stdout

    def git_lines(self, out):
        return [l for l in out.splitlines() if "[GIT" in l]

    def snapshot(self, folder):
        return sorted(str(p.relative_to(folder)) for p in Path(folder).rglob("*"))

    def committed(self):
        return self.git("ls-tree", "-r", "--name-only", "HEAD").splitlines()


@unittest.skipUnless(HAVE_GIT, "git is needed")
class TableRows(GitCase):
    def test_empty_folder_gets_a_repository_and_one_commit(self):
        r = self.migrate()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.project / ".git").is_dir())
        self.assertEqual(self.git("rev-list", "--count", "HEAD").strip(), "1")
        self.assertEqual(self.git("status", "--porcelain"), "")
        line = self.git_lines(r.stdout)[0]
        sha = self.git("rev-parse", "--short", "HEAD").strip()
        self.assertIn("made a local git repository in {}, with one first commit ({}) that holds only what "
                      "this install added. Nothing was sent anywhere.".format(self.project, sha), line)
        self.assertIn("Git: the folder was empty, so it now has a local git repository with a first commit. "
                      "Tell the user in one line; there is nothing to ask.", r.stdout)

    def test_commit_message_and_no_coauthor(self):
        self.migrate()
        msg = self.git("log", "-1", "--format=%B").rstrip("\n").splitlines()
        gen = json.loads((ROOT / ".harness" / "state.json").read_text())["harness_generation"]
        self.assertEqual(msg[0], "Add Serenissima Harness (generation {})".format(gen))
        self.assertEqual(msg[1], "")
        self.assertEqual(msg[2], "https://github.com/MarioCasanovacf/serenissima-harness")
        self.assertEqual(len(msg), 3)

    def test_commit_holds_the_install_and_not_the_logs(self):
        self.migrate()
        files = self.committed()
        for name in (".gitignore", "CLAUDE.md", "AGENTS.md", ".harness/bin/blackboard.py",
                     ".harness/blackboard.json", ".claude/settings.json"):
            self.assertIn(name, files)
        self.assertFalse([f for f in files if f.startswith(".harness/logs/") and f.endswith(".jsonl")])
        self.assertNotIn(".git/HEAD", files)

    def test_own_git_is_as_today(self):
        subprocess.run(["git", "init", "-q", str(self.project)], check=True, env=self.env())
        r = self.migrate()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.git_lines(r.stdout), [])
        self.assertNotIn("Git:", r.stdout)
        self.assertIn(".harness/index/", (self.project / ".gitignore").read_text())
        self.assertEqual(subprocess.run(["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=str(self.project),
                                        capture_output=True, env=self.env()).returncode, 1)

    def test_own_git_as_a_file(self):
        (self.project / ".git").write_text("gitdir: ../elsewhere\n")
        r = self.migrate()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.git_lines(r.stdout), [])
        self.assertIn(".harness/index/", (self.project / ".gitignore").read_text())

    def test_folder_inside_another_repository(self):
        outer = self.base / "outer"
        inner = outer / "sub" / "deep"
        inner.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(outer)], check=True, env=self.env())
        r = self.migrate(target=inner)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((inner / ".git").exists())
        self.assertIn("{} is inside the repository {}: no new repository was made".format(inner, outer), r.stdout)
        self.assertNotIn("Git:", r.stdout)

    def test_folder_inside_another_repository_keeps_its_logs_out_of_the_outer_one(self):
        outer = self.base / "outer"
        inner = outer / "sub" / "deep"
        inner.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(outer)], check=True, env=self.env())
        r = self.migrate(target=inner)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("is not a git repo", r.stdout)
        self.assertIn(".harness/logs/*.jsonl", (inner / ".gitignore").read_text())
        (inner / ".harness" / "logs").mkdir(parents=True, exist_ok=True)
        (inner / ".harness" / "locks").mkdir(parents=True, exist_ok=True)
        (inner / ".harness" / "logs" / "transcript.jsonl").write_text("{}\n")
        (inner / ".harness" / "locks" / "a.lock").write_text("x")
        status = self.git("status", "--porcelain", "--ignored", "-uall", cwd=outer)
        self.assertIn("!! sub/deep/.harness/logs/transcript.jsonl", status)
        self.assertIn("!! sub/deep/.harness/locks/a.lock", status)
        added = self.git("add", "-A", "-n", cwd=outer)
        self.assertNotIn(".jsonl", added)
        self.assertNotIn(".lock", added)

    def test_folder_inside_another_repository_dry_run_lists_gitignore(self):
        outer = self.base / "outer"
        inner = outer / "sub"
        inner.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(outer)], check=True, env=self.env())
        r = self.migrate("--dry-run", target=inner)
        self.assertIn(".gitignore", r.stdout)
        self.assertNotIn("is not a git repo", r.stdout)
        self.assertFalse((inner / ".gitignore").exists())

    def test_folder_no_repository_covers_leaves_gitignore_alone(self):
        (self.project / "a.txt").write_text("mine\n")
        r = self.migrate()
        self.assertIn("is not a git repo -- .gitignore left untouched", r.stdout)
        self.assertFalse((self.project / ".gitignore").exists())

    def test_files_and_no_git(self):
        (self.project / "notes.txt").write_text("mine\n")
        r = self.migrate()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.project / ".git").exists())
        self.assertIn("{} has files and no git: no repository was made, the user decides".format(self.project),
                      r.stdout)
        self.assertIn("Git: this folder has files and no git, so nothing can bring them back after a bad "
                      "change. Ask the user once whether to make a local repository, together with your first "
                      "report. Do not stop the work for the answer.", r.stdout)

    def test_no_git_flag_makes_nothing_and_asks_nothing(self):
        for files in (False, True):
            folder = self.base / ("f" if files else "e")
            folder.mkdir()
            if files:
                (folder / "a.txt").write_text("x")
            r = self.migrate("--no-git", target=folder)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse((folder / ".git").exists())
            self.assertIn("no repository was made (--no-git)", r.stdout)
            self.assertNotIn("Git:", r.stdout)


@unittest.skipUnless(HAVE_GIT, "git is needed")
class OwnIgnoreRules(GitCase):
    """What the harness keeps on this machine stays out of a repository that somebody makes LATER,
    with a blanket add, in a folder where the install wrote no .gitignore."""
    PRIVATE = (".harness/logs/transcript.jsonl", ".harness/logs/events.jsonl", ".harness/locks/a.txt.lock",
               ".harness/locks/.guard", ".harness/keys/root_key", ".harness/runs/r-1/step.json",
               ".harness/trash/old.txt", ".harness/notify_config.json", ".harness/session_holders.json",
               ".harness/index/symbols.json", ".harness/logs/goal_mode_state.json")

    def add_all_later(self, folder):
        for name in self.PRIVATE:
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("private")
        if not (folder / ".git").exists():
            self.git("init", "-q", cwd=folder)
        self.git("add", "-A", cwd=folder)
        return self.git("ls-files", cwd=folder).splitlines()

    def check(self, *flags):
        r = self.migrate(*flags)
        self.assertEqual(r.returncode, 0, r.stderr)
        staged = self.add_all_later(self.project)
        self.assertEqual([p for p in staged if p in self.PRIVATE], [])
        for shared in (".harness/.gitignore", ".harness/blackboard.json", ".harness/state.json",
                       ".harness/bin/blackboard.py", "CLAUDE.md"):
            self.assertIn(shared, staged)

    def test_folder_with_files_and_no_git(self):
        (self.project / "a.txt").write_text("mine")
        self.check()
        self.assertFalse((self.project / ".gitignore").exists())

    def test_no_git_flag(self):
        self.check("--no-git")

    def test_repository_made_by_the_install(self):
        self.check()
        self.assertIn(".harness/.gitignore", self.committed())

    def test_rules_are_the_ones_of_the_root_file_and_two_more(self):
        mod = load(SCRIPT, "migrate_project_for_own_ignores")
        root = [e[len(".harness"):] for e in mod.GITIGNORE_ENTRIES if not e.startswith("#")]
        self.assertEqual([e for e in mod.OWN_IGNORES if not e.startswith("#")], root + ["/keys/", "/runs/"])

    def test_preview_writes_nothing(self):
        r = self.migrate("--dry-run")
        self.assertIn(".harness/.gitignore -> keeps its locks, logs, keys and run state out of any repository",
                      r.stdout)
        self.assertEqual(self.snapshot(self.project), [])


@unittest.skipUnless(HAVE_GIT, "git is needed")
class Leftovers(GitCase):
    def test_each_ignorable_leftover_still_counts_as_empty(self):
        for name in (".DS_Store", ".localized", "Thumbs.db", "desktop.ini"):
            folder = self.base / ("t" + name.replace(".", "_"))
            folder.mkdir()
            (folder / name).write_text("x")
            r = self.migrate(target=folder)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue((folder / ".git").is_dir(), name)
            listed = self.git("ls-tree", "-r", "--name-only", "HEAD", cwd=folder).splitlines()
            self.assertNotIn(name, listed)
            self.assertEqual(self.git("status", "--porcelain", cwd=folder), "", name)

    def test_claude_folder_with_only_local_settings_counts_as_empty(self):
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "settings.local.json").write_text("{}")
        (self.project / ".DS_Store").write_text("x")
        r = self.migrate()
        self.assertEqual(r.returncode, 0, r.stderr)
        files = self.committed()
        self.assertNotIn(".claude/settings.local.json", files)
        self.assertNotIn(".DS_Store", files)
        self.assertIn(".claude/settings.json", files)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_ds_store_at_any_depth_never_enters_the_commit(self):
        # a leftover at depth appears before the commit: plant it in the source-independent way
        (self.project / ".DS_Store").write_text("x")
        self.migrate()
        self.assertFalse([f for f in self.committed() if f.endswith(".DS_Store")])

    def test_claude_folder_with_another_file_is_the_users(self):
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "settings.local.json").write_text("{}")
        (self.project / ".claude" / "notes.md").write_text("mine")
        r = self.migrate()
        self.assertFalse((self.project / ".git").exists())
        self.assertIn("has files and no git", r.stdout)

    def test_local_settings_deeper_down_are_the_users(self):
        # only .claude/settings.local.json is kept out of the first commit, so the same name
        # anywhere else must stop the repository: it may hold private settings
        deep = self.project / ".claude" / "private" / "settings.local.json"
        deep.parent.mkdir(parents=True)
        deep.write_text('{"secret": 1}')
        r = self.migrate()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.project / ".git").exists())
        self.assertIn("has files and no git", r.stdout)
        self.assertEqual(deep.read_text(), '{"secret": 1}')

    def test_a_folder_with_the_name_of_a_leftover_is_the_users(self):
        (self.project / "Thumbs.db").mkdir()
        (self.project / "Thumbs.db" / "notes.md").write_text("mine")
        r = self.migrate()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.project / ".git").exists())
        self.assertIn("has files and no git", r.stdout)

    def test_claude_link_is_not_a_real_folder(self):
        (self.base / "real").mkdir()
        (self.project / ".claude").symlink_to(self.base / "real")
        r = self.migrate()
        self.assertFalse((self.project / ".git").exists())
        self.assertIn("has files and no git", r.stdout)

    def test_a_logs_folder_is_ignored_and_settings_kept_as_yours(self):
        self.migrate()
        ignored = self.git("check-ignore", ".harness/logs/events.jsonl").strip()
        self.assertEqual(ignored, ".harness/logs/events.jsonl")


@unittest.skipUnless(HAVE_GIT, "git is needed")
class DryRun(GitCase):
    def test_dry_run_writes_nothing_and_lists_gitignore(self):
        r = self.migrate("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.snapshot(self.project), [])
        self.assertIn("would make a local git repository in {}, with one first commit that holds only what "
                      "this install adds. Nothing would be sent anywhere.".format(self.project), r.stdout)
        self.assertIn(".gitignore += ", r.stdout)
        self.assertIn(".harness/locks/*.lock", r.stdout)
        self.assertNotIn("Next steps:", r.stdout)

    def test_dry_run_with_leftover_writes_nothing(self):
        (self.project / ".DS_Store").write_text("x")
        before = self.snapshot(self.project)
        self.migrate("--dry-run")
        self.assertEqual(self.snapshot(self.project), before)

    def test_dry_run_with_files_says_so(self):
        (self.project / "a.txt").write_text("x")
        r = self.migrate("--dry-run")
        self.assertEqual(self.snapshot(self.project), ["a.txt"])
        self.assertIn("has files and no git", r.stdout)


@unittest.skipUnless(HAVE_GIT, "git is needed")
class Failures(GitCase):
    def assert_install_complete(self, r):
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.project / ".harness" / "bin" / "blackboard.py").is_file())
        self.assertTrue((self.project / "AGENTS.md").is_file())
        self.assertIn("Next steps:", r.stdout)

    def test_no_identity(self):
        r = self.migrate(identity=False)
        self.assert_install_complete(r)
        self.assertTrue((self.project / ".git").is_dir())
        self.assertIn("but the first commit failed: git has no name and e-mail set. The files are staged "
                      "(the install goes on)", r.stdout)
        self.assertIn("Git: a local repository was made, but the first commit failed (git has no name and "
                      "e-mail set); the files are staged. Tell the user in one line and go on.", r.stdout)
        self.assertIn("A  .gitignore", self.git("status", "--short"))

    def test_failing_pre_commit_hook(self):
        template = self.base / "template"
        (template / "hooks").mkdir(parents=True)
        hook = template / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\necho 'hook says no' >&2\nexit 1\n")
        hook.chmod(0o755)
        r = self.migrate(GIT_TEMPLATE_DIR=str(template))
        self.assert_install_complete(r)
        self.assertIn("first commit failed: hook says no", r.stdout)
        self.assertEqual(subprocess.run(["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=str(self.project),
                                        capture_output=True, env=self.env()).returncode, 1)

    def test_signing_that_fails(self):
        r = self.migrate(GIT_CONFIG_COUNT="3", GIT_CONFIG_KEY_1="commit.gpgsign", GIT_CONFIG_VALUE_1="true",
                         GIT_CONFIG_KEY_2="gpg.program", GIT_CONFIG_VALUE_2="false")
        self.assert_install_complete(r)
        self.assertIn("first commit failed", r.stdout)
        self.assertEqual(subprocess.run(["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=str(self.project),
                                        capture_output=True, env=self.env()).returncode, 1)

    def test_no_git_in_path(self):
        empty = self.base / "nopath"
        empty.mkdir()
        r = self.migrate(PATH=str(empty))
        self.assert_install_complete(r)
        self.assertFalse((self.project / ".git").exists())
        self.assertIn("no repository was made: git is not installed (the install goes on)", r.stdout)
        self.assertIn("Git: no repository was made: git is not installed. Tell the user in one line and go on.",
                      r.stdout)

    def test_caller_git_dir_is_ignored(self):
        other = self.base / "other"
        other.mkdir()
        subprocess.run(["git", "init", "-q", str(other)], check=True, env=self.env())
        r = self.migrate(GIT_DIR=str(other / ".git"), GIT_WORK_TREE=str(other))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.project / ".git").is_dir())
        self.assertEqual(self.git("rev-list", "--count", "HEAD").strip(), "1")
        self.assertEqual(subprocess.run(["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=str(other),
                                        capture_output=True, env=self.env()).returncode, 1)
        self.assertEqual(self.snapshot(other), sorted(str(p.relative_to(other)) for p in other.rglob("*")))
        self.assertFalse((other / ".harness").exists())

    def test_commit_works_when_the_users_global_ignore_hides_local_settings(self):
        # Claude Code adds settings.local.json to the user's global ignore file
        ignore = self.base / "global-ignore"
        ignore.write_text("settings.local.json\n")
        self.empty_config.write_text("[core]\n\texcludesFile = {}\n".format(ignore))
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "settings.local.json").write_text("{}")
        r = self.migrate()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("with one first commit (", r.stdout)
        self.assertIn(".claude/settings.json", self.committed())

    def test_commit_names_files_and_skips_ds_store_at_depth(self):
        self.assertEqual(self.migrate("--no-git").returncode, 0)
        subprocess.run(["git", "init", "-q"], cwd=str(self.project), check=True, env=self.env())
        (self.project / ".claude" / "settings.local.json").write_text("{}")
        (self.project / ".harness" / ".DS_Store").write_text("x")
        mod = load(SCRIPT, "migrate_project_for_paths")
        saved = dict(os.environ)
        os.environ.update(self.env())
        try:
            ok, paths = mod._commit_paths(self.project)
        finally:
            os.environ.clear()
            os.environ.update(saved)
        self.assertTrue(ok)
        self.assertNotIn(".claude/settings.local.json", paths)
        self.assertFalse([p for p in paths if p.endswith(".DS_Store")])
        self.assertIn(".claude/settings.json", paths)
        self.assertNotIn(".", paths)

    def test_helper_reasons(self):
        mod = load(SCRIPT, "migrate_project_for_test")
        self.assertEqual(mod._git_reason("hint: x\nfatal: boom\nerror: later"), "fatal: boom")
        self.assertEqual(mod._git_reason("\nnothing special\nmore"), "nothing special")
        self.assertEqual(mod._git_reason("error: gpg failed to sign the data:\nfatal: failed to write commit object"),
                         "error: gpg failed to sign the data")
        self.assertEqual(mod._git_reason("fatal: boom:"), "fatal: boom")
        self.assertEqual(mod._git_reason("Author identity unknown\n*** Please tell me who you are."),
                         mod.NO_IDENTITY)

    def test_helper_has_no_shell_and_drops_the_variables(self):
        mod = load(SCRIPT, "migrate_project_for_test2")
        os.environ["GIT_DIR"] = "/nowhere"
        try:
            env = mod._git_env()
        finally:
            del os.environ["GIT_DIR"]
        for name in mod.GIT_ENV_DROPPED:
            self.assertNotIn(name, env)
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(mod.GIT_TIMEOUT, 60)


@unittest.skipUnless(HAVE_GIT, "git is needed")
class PluginSummary(GitCase):
    def bring(self, *flags, **kw):
        return subprocess.run([sys.executable, str(BRING), str(self.project), "--from", str(ROOT), *flags],
                              capture_output=True, text=True, env=self.env(**kw))

    def test_made(self):
        r = self.bring()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("The folder was empty, so it also has a local git repository now, with one first commit "
                      "that holds only what this install added. Nothing was sent anywhere.", r.stdout)
        self.assertIn(".git is new too: remove it only if you have made no commits of your own.", r.stdout)
        self.assertNotIn("everything in it came from this install", r.stdout)
        self.assertNotIn("safe_delete", r.stdout)
        undo = next(line for line in r.stdout.splitlines() if line.startswith("To undo"))
        self.assertTrue(undo.startswith(
            "To undo, by hand in a terminal (the hooks refuse it when an agent does it): remove .harness/, "
            "the new files listed under Added, and any folder that this leaves empty. The exceptions are "), undo)
        self.assertLess(undo.index("The exceptions are "), undo.index(".git is new too: remove it only if"))

    def test_preview(self):
        r = self.bring("--dry-run")
        self.assertIn("It would also make a local git repository with one first commit that holds only what "
                      "this install adds. Nothing would be sent anywhere.", r.stdout)
        self.assertEqual(self.snapshot(self.project), [])

    def test_files_and_no_git(self):
        (self.project / "a.txt").write_text("x")
        r = self.bring()
        self.assertIn("This folder has files and no git, so no repository was made. Your agent should ask you "
                      "once whether to make one.", r.stdout)
        self.assertNotIn(".git is new too", r.stdout)

    def test_inside_another_repository(self):
        outer = self.base / "outer"
        outer.mkdir()
        subprocess.run(["git", "init", "-q", str(outer)], check=True, env=self.env())
        self.project = outer / "app"
        self.project.mkdir()
        r = self.bring()
        self.assertIn("is inside the git repository {}, so no new repository was made".format(outer), r.stdout)
        added = [l for l in r.stdout.splitlines() if l.startswith("Added:")][0]
        self.assertIn(".gitignore", added)
        self.assertTrue((self.project / ".gitignore").exists())
        self.assertNotIn(".git is new too", r.stdout)

    def test_no_git_flag_is_passed_on(self):
        r = self.bring("--no-git")
        self.assertIn("No git repository was made, because you asked for --no-git.", r.stdout)
        self.assertFalse((self.project / ".git").exists())

    def test_failure_lines(self):
        r = self.bring(identity=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("A local git repository was made, but its first commit failed (git has no name and "
                      "e-mail set). The files are staged. The install went on.", r.stdout)
        self.assertIn(".git is new too", r.stdout)

    def test_init_failure_line(self):
        empty = self.base / "nopath"
        empty.mkdir()
        r = self.bring(PATH=str(empty))
        self.assertIn("No git repository was made: git is not installed. The install went on.", r.stdout)
        self.assertNotIn(".git is new too", r.stdout)

    def test_own_git_says_nothing_about_git(self):
        subprocess.run(["git", "init", "-q", str(self.project)], check=True, env=self.env())
        r = self.bring()
        self.assertNotIn("local git repository", r.stdout)
        self.assertNotIn("No git repository", r.stdout)


class Numbers(unittest.TestCase):
    def test_agent_limits_equal_state_json(self):
        mod = load(SCRIPT, "migrate_project_for_numbers")
        limits = json.loads((ROOT / ".harness" / "state.json").read_text())["limits"]
        self.assertEqual(mod.AGENTS_LIMITS_SENTENCE,
                         "Run at most {} agents at the same time. When the user asks for heavy use or for "
                         "more agents, go up to {} and do not ask first. Above {}, ask.".format(
                             limits["max_parallel_workers"], limits["max_parallel_workers_heavy"],
                             limits["max_parallel_workers_heavy"]))

    def test_no_again_in_the_doc_sentences(self):
        for rel in ("README.md", "USAGE.md", ".claude/agents/orchestration-planner.md",
                    "plugins/serenissima-harness/skills/start/SKILL.md",
                    ".harness/bin/migrate_project.py"):
            self.assertNotIn("without asking again", (ROOT / rel).read_text(), rel)

    def test_start_skill_does_not_stop_for_missing_git(self):
        text = (ROOT / "plugins/serenissima-harness/skills/start/SKILL.md").read_text()
        self.assertNotIn("(no git, no network)", text)
        self.assertIn("A missing git repository is not an error.", text)

    def test_readme_step_1_is_one_instruction(self):
        text = (ROOT / "README.md").read_text()
        self.assertIn("skip steps 2 to 5 and go to step 6", text)
        self.assertNotIn("1. Stop if", text)
        self.assertIn('begins with "Git:" after its number', text)

    def test_undo_line_says_by_hand_and_never_names_safe_delete(self):
        src = (ROOT / "plugins/serenissima-harness/scripts/bring_harness.py").read_text()
        self.assertNotIn("safe_delete", src)
        self.assertNotIn("came from this install", src)

    def test_undo_texts_never_say_all_of_it_can_go(self):
        new = ("If the install also started the git repository, `.git` is new too. Delete it only if you have "
               "made no commits of your own: it holds the history of your project.")
        self.assertIn(new, (ROOT / "README.md").read_text())
        for rel in ("README.md", "hf-space/build_page.py", "hf-space/index.html",
                    "plugins/serenissima-harness/scripts/bring_harness.py"):
            text = (ROOT / rel).read_text()
            self.assertNotIn("everything in the folder came from the install", text, rel)
            self.assertNotIn("everything in it came from the install", text, rel)
            self.assertNotIn("everything in it came from this install", text, rel)
        for rel in ("hf-space/build_page.py", "hf-space/index.html"):
            text = " ".join((ROOT / rel).read_text().split())
            self.assertIn("no commits of your own", text, rel)

    def test_no_text_promises_a_way_back(self):
        for rel in ("README.md", "plugins/serenissima-harness/skills/start/SKILL.md"):
            text = (ROOT / rel).read_text()
            self.assertNotIn("always a way back", text, rel)
            self.assertIn("so your project has a history from the start", text, rel)

    def test_migrate_docstring_says_gitignore_is_written_above_and_exclude_is_named(self):
        doc = load(SCRIPT, "migrate_project_for_doc").__doc__
        flat = " ".join(doc.split())
        self.assertIn("A folder above it has .git: no new repository, the report says which one it belongs "
                      "to, and .gitignore is written as in any git project", flat)
        self.assertIn(".git/info/exclude gets the names of those leftovers", flat)

    def test_text_is_in_rule_2_next_step_4_and_the_docs(self):
        mod = load(SCRIPT, "migrate_project_for_numbers2")
        sentence = mod.AGENTS_LIMITS_SENTENCE
        rule2 = [l for l in mod.AGENTS_BODY.splitlines() if l.startswith("2. ")][0]
        self.assertTrue(rule2.endswith(sentence), rule2)
        step4 = [l for l in mod._next_steps_text(Path("/x"), False, []).splitlines() if l.startswith("  4.")][0]
        self.assertTrue(step4.endswith(sentence), step4)
        self.assertIn(sentence, (ROOT / "README.md").read_text())
        self.assertIn(sentence.replace(". When", ". When").split(" When ")[0],
                      (ROOT / "plugins/serenissima-harness/skills/start/SKILL.md").read_text())


if __name__ == "__main__":
    unittest.main()
