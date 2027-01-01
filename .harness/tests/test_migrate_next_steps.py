"""migrate_project.py closes with the size-first next steps (and not on --dry-run)."""
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".harness" / "bin" / "migrate_project.py"


def migrate(target, *flags):
    return subprocess.run([sys.executable, str(SCRIPT), str(target), *flags],
                          capture_output=True, text=True)


class MigrateNextSteps(unittest.TestCase):
    def test_section_9_named_before_board(self):
        with tempfile.TemporaryDirectory() as d:
            r = migrate(d)
            self.assertEqual(r.returncode, 0, r.stderr)
            out = r.stdout
            self.assertIn("Next steps:", out)
            tail = out[out.index("Next steps:"):]
            self.assertIn("Work in " + str(Path(d).resolve()), tail)
            self.assertIn("section 9 (Size first)", tail)
            self.assertLess(tail.index("section 9"), tail.index("board"))

    def test_no_board_path_present(self):
        with tempfile.TemporaryDirectory() as d:
            tail = migrate(d).stdout
            self.assertIn("do it now, with no board and no plan", tail)
            self.assertIn("one closing check by a different agent", tail)
            self.assertNotIn("protected_paths", tail)
            self.assertNotIn("Reopen", tail)
            self.assertIn("nobody has to reopen anything", tail)

    def test_console_line_in_next_steps(self):
        with tempfile.TemporaryDirectory() as d:
            tail = migrate(d).stdout
            self.assertIn("python3 .harness/bin/console.py --open", tail)

    def test_no_source_path_in_any_file_of_the_target(self):
        """The migration names the project and its public URL, never the path
        of the checkout it ran from (a stranger's copy must not carry ours)."""
        with tempfile.TemporaryDirectory() as d:
            r = migrate(d)
            self.assertEqual(r.returncode, 0, r.stderr)
            needles = {str(ROOT).encode(), str(ROOT.resolve()).encode()}
            seen = 0
            for f in sorted(Path(d).rglob("*")):
                if not f.is_file():
                    continue
                seen += 1
                data = f.read_bytes()
                for needle in needles:
                    self.assertNotIn(needle, data, "source path found in " + str(f))
            self.assertGreater(seen, 20)
            self.assertEqual(list(Path(d).rglob("*.pyc")), [])
            self.assertEqual([p for p in Path(d).rglob("__pycache__")], [])

    def test_every_relative_link_of_the_copied_guides_was_installed(self):
        """USAGE.md once sent a newcomer to examples/, a folder the install does not copy."""
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(migrate(d).returncode, 0)
            seen, dead = 0, []
            for guide in sorted(Path(d).rglob("*.md")):
                for link in re.findall(r"\]\(([^)#\s]+)(?:#[^)\s]*)?\)", guide.read_text(encoding="utf-8")):
                    if re.match(r"[a-z][a-z+.-]*:", link):
                        continue
                    seen += 1
                    if not (guide.parent / link).exists():
                        dead.append("{}: {}".format(guide.relative_to(d), link))
            self.assertEqual(dead, [])
            self.assertGreater(seen, 0)

    def test_provenance_names_the_project_and_its_url(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(migrate(d).returncode, 0)
            url = "https://github.com/MarioCasanovacf/serenissima-harness"
            plan = (Path(d) / ".harness" / "plan.md").read_text(encoding="utf-8")
            self.assertIn("Serenissima Harness (" + url + ")", plan)
            bb = json.loads((Path(d) / ".harness" / "blackboard.json").read_text(encoding="utf-8"))
            self.assertIn(url, bb["announcements"][0]["message"])
            st = json.loads((Path(d) / ".harness" / "state.json").read_text(encoding="utf-8"))
            self.assertIn(url, st["created_by"])
            self.assertIn(url, st["evolution"]["notes"])

    def test_no_reference_to_the_explainer_page(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("harness-explainer", text)

    def test_dry_run_does_not_print_it(self):
        with tempfile.TemporaryDirectory() as d:
            r = migrate(d, "--dry-run")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn("Next steps:", r.stdout)
            self.assertNotIn("Size first", r.stdout)


class MigrateConsole(unittest.TestCase):
    """`python3 .harness/bin/console.py --open` works in a project the harness was brought into:
    the page (ui/) and the recipe folder (flows/) cross over; the measured wave times and the
    recipes of this repository do not."""

    def test_ui_and_flows_are_carried_and_what_is_ours_is_not(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(migrate(d).returncode, 0)
            ui, src = Path(d) / ".harness" / "ui", ROOT / ".harness" / "ui"
            for rel in ("index.html", "app.js", "styles.css", "i18n/en.json", "i18n/es.json"):
                self.assertEqual((ui / rel).read_bytes(), (src / rel).read_bytes(), rel)
            self.assertTrue((src / "waves-measured.json").is_file(), "the source has the file")
            self.assertFalse((ui / "waves-measured.json").exists(), "this repository's times must not cross")
            flows = Path(d) / ".harness" / "flows"
            self.assertTrue(flows.is_dir())
            self.assertEqual(list(flows.iterdir()), [], "recipes of this repository name its own tasks")

    def test_the_dry_run_says_it_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            r = migrate(d, "--dry-run")
            self.assertIn(".harness/ui", r.stdout)
            self.assertIn("waves-measured.json", r.stdout)
            self.assertEqual(list(Path(d).iterdir()), [])

    def test_the_docstring_names_ui_flows_and_the_file_left_out(self):
        doc = SCRIPT.read_text(encoding="utf-8").split('"""')[1]
        for needle in (".harness/ui/", ".harness/flows/", "waves-measured.json", "console.py"):
            self.assertIn(needle, doc)

    def test_the_console_of_the_new_project_serves_every_tab(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(migrate(d).returncode, 0)
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            proc = subprocess.Popen(
                [sys.executable, str(Path(d) / ".harness" / "bin" / "console.py"), "--port", str(port)],
                cwd=d, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
            try:
                def get(path):
                    for _ in range(50):
                        try:
                            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                            conn.request("GET", path)
                            resp = conn.getresponse()
                            return resp.status, resp.read().decode("utf-8")
                        except OSError:
                            time.sleep(0.1)
                    self.fail("the console of the new project did not answer: " + path)
                # the page and what the page loads
                for path in ("/", "/ui/app.js", "/ui/styles.css", "/ui/i18n/en.json", "/ui/i18n/es.json"):
                    status, body = get(path)
                    self.assertEqual(status, 200, path)
                    self.assertTrue(body, path)
                # what each of the five tabs asks for
                tabs = {"live": ["/api/board", "/api/activity", "/api/events", "/api/runs", "/api/charts/waves"],
                        "operator": ["/api/operator", "/api/close-report"],
                        "society": ["/api/society"],
                        "flows": ["/api/flows", "/api/runs"],
                        "assistant": []}
                for tab, paths in tabs.items():
                    for path in paths:
                        status, body = get(path)
                        self.assertEqual(status, 200, "{} ({} tab)".format(path, tab))
                        json.loads(body)
                waves = json.loads(get("/api/charts/waves")[1])
                self.assertEqual(waves["waves"], [], "a new project shows none of this repository's times")
                self.assertEqual(json.loads(get("/api/flows")[1]), {"flows": []})
            finally:
                proc.terminate()
                try:
                    proc.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.communicate()


# what CLAUDE.md gets: three lines that load the rules file (the work rules head that file)
BLOCK = ("<!-- BEGIN UNIVERSAL-HARNESS -->\n@.harness/harness-rules.md\n"
         "<!-- END UNIVERSAL-HARNESS -->\n").encode()
SPEC = ROOT / "claude.md"


def tree(folder):
    """Every file under folder, with its bytes."""
    return {str(f.relative_to(folder)): f.read_bytes()
            for f in sorted(Path(folder).rglob("*")) if f.is_file()}


class MigrateRules(unittest.TestCase):
    """The rules go to .harness/harness-rules.md (the four work rules, ---, then the spec of this repository), and
    the project's CLAUDE.md gets one empty line and three lines that load that file."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        self.project = self.base / "project"
        self.project.mkdir()
        self.claude = self.project / "CLAUDE.md"
        self.rules = self.project / ".harness" / "harness-rules.md"

    def test_the_spec_is_a_real_file_the_tests_can_compare_with(self):
        self.assertGreater(len(SPEC.read_bytes()), 5000)
        self.assertNotIn(b"UNIVERSAL-HARNESS", SPEC.read_bytes())

    def test_a_project_with_its_own_claude_md_gets_one_empty_line_and_the_block(self):
        own = "# My notes\nDo not touch.\n".encode()
        self.claude.write_bytes(own)
        r = migrate(self.project)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.claude.read_bytes(), own + b"\n" + BLOCK)
        self.assertEqual(self.rules.read_bytes(), RULES_HEAD + SPEC.read_bytes())
        self.assertNotIn("no final newline", r.stdout)

    def test_a_bare_project_gets_the_block_only(self):
        r = migrate(self.project)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.claude.read_bytes(), BLOCK)
        self.assertEqual(self.rules.read_bytes(), RULES_HEAD + SPEC.read_bytes())

    def test_an_empty_claude_md_gets_the_block_only(self):
        self.claude.write_bytes(b"")
        self.assertEqual(migrate(self.project).returncode, 0)
        self.assertEqual(self.claude.read_bytes(), BLOCK)

    def test_a_file_without_a_final_newline_gets_one_and_the_report_says_so(self):
        own = b"# My notes\nlast line, no newline"
        self.claude.write_bytes(own)
        dry = migrate(self.project, "--dry-run")
        self.assertIn("no final newline", dry.stdout)
        self.assertEqual(self.claude.read_bytes(), own, "the preview writes nothing")
        r = migrate(self.project)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.claude.read_bytes(), own + b"\n\n" + BLOCK)
        self.assertIn("had no final newline, so one newline was added after its last line", r.stdout)

    def test_markers_already_there_leave_the_file_untouched_also_with_force(self):
        own = (b"mine\n\n<!-- BEGIN UNIVERSAL-HARNESS -->\nold text of the rules\n"
               b"<!-- END UNIVERSAL-HARNESS -->\nmore of mine")
        self.claude.write_bytes(own)
        r = migrate(self.project)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.claude.read_bytes(), own)
        self.assertIn("left untouched", r.stdout)
        self.assertEqual(self.rules.read_bytes(), RULES_HEAD + SPEC.read_bytes(), "the rules file is still written")
        r2 = migrate(self.project, "--force")
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(self.claude.read_bytes(), own)
        self.assertEqual(self.rules.read_bytes(), RULES_HEAD + SPEC.read_bytes())
        self.assertTrue((self.project / ".harness.bak-1" / "harness-rules.md").is_file())

    def test_force_on_a_project_without_markers_adds_the_block_once(self):
        own = b"mine\n"
        self.claude.write_bytes(own)
        self.assertEqual(migrate(self.project).returncode, 0)
        self.assertEqual(migrate(self.project, "--force").returncode, 0)
        self.assertEqual(self.claude.read_bytes(), own + b"\n" + BLOCK)

    def test_the_dry_run_names_the_rules_file_and_the_block_and_writes_nothing(self):
        self.claude.write_bytes(b"mine\n")
        r = migrate(self.project, "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(".harness/harness-rules.md", r.stdout)
        self.assertIn("append {} lines to".format(len(BLOCK.splitlines())), r.stdout)
        self.assertIn("@.harness/harness-rules.md", r.stdout)
        self.assertEqual(tree(self.project), {"CLAUDE.md": b"mine\n"})

    def test_no_ignore_line_hides_the_rules_file(self):
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        self.assertEqual(migrate(self.project).returncode, 0)
        self.assertTrue((self.project / ".gitignore").is_file())
        for name in (".harness/harness-rules.md", "CLAUDE.md"):
            check = subprocess.run(["git", "-C", str(self.project), "check-ignore", "-q", name])
            self.assertEqual(check.returncode, 1, name + " must not be ignored")

    def test_the_docstring_describes_the_block_and_the_rules_file(self):
        doc = " ".join(SCRIPT.read_text(encoding="utf-8").split('"""')[1].split())
        for needle in ("harness-rules.md", "AGENTS.md and (when the project uses Gemini CLI) GEMINI.md", "three lines in CLAUDE.md", "<!-- BEGIN UNIVERSAL-HARNESS -->",
                       "no final newline", "never the source project's own CLAUDE.md"):
            self.assertIn(needle, doc)

    # ---- a project that was itself set up by the install is a source too ----

    def run_copy_of_first(self, first, second):
        return subprocess.run([sys.executable, str(first / ".harness" / "bin" / "migrate_project.py"),
                               str(second)], capture_output=True, text=True)

    def test_a_second_hand_install_carries_the_rules_and_none_of_the_first_projects_notes(self):
        secret = b"PRIVATE-NOTE-OF-THE-FIRST-USER: the staging password is hunter2\n"
        first = self.base / "first"
        first.mkdir()
        (first / "CLAUDE.md").write_bytes(b"# first project\n" + secret)
        self.assertEqual(migrate(first).returncode, 0)
        self.assertEqual((first / "CLAUDE.md").read_bytes().count(secret), 1)
        second = self.base / "second"
        second.mkdir()
        (second / "CLAUDE.md").write_bytes(b"# second project\n")
        r = self.run_copy_of_first(first, second)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((second / ".harness" / "harness-rules.md").read_bytes(), RULES_HEAD + SPEC.read_bytes())
        self.assertEqual((second / "CLAUDE.md").read_bytes(), b"# second project\n\n" + BLOCK)
        for name, data in tree(second).items():
            self.assertNotIn(b"PRIVATE-NOTE", data, name)
            self.assertNotIn(b"hunter2", data, name)
        self.assertNotIn("PRIVATE-NOTE", r.stdout)

    def test_a_source_set_up_by_an_older_install_gives_only_what_is_between_its_markers(self):
        first = self.base / "first"
        first.mkdir()
        self.assertEqual(migrate(first).returncode, 0)
        # the older install had no such file: move it out of the way
        (first / ".harness" / "harness-rules.md").rename(self.base / "moved-rules.md")
        spec = SPEC.read_bytes().rstrip(b"\n")
        (first / "CLAUDE.md").write_bytes(
            b"PRIVATE-NOTE above\n\n<!-- BEGIN UNIVERSAL-HARNESS -->\n" + spec +
            b"\n<!-- END UNIVERSAL-HARNESS -->\nPRIVATE-NOTE below\n")
        second = self.base / "second"
        second.mkdir()
        r = self.run_copy_of_first(first, second)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((second / ".harness" / "harness-rules.md").read_bytes(), RULES_HEAD + spec + b"\n")
        for name, data in tree(second).items():
            self.assertNotIn(b"PRIVATE-NOTE", data, name)


AGENTS_BLOCK = """<!-- BEGIN UNIVERSAL-HARNESS -->
## Serenissima Harness, for any coding agent

This project has a task board, file locks and work rules in `.harness/`. Before you change a file here:

1. Size the job. If one agent can finish it in one sitting, do it directly: no board and no plan. When you finish, have a different agent (a subagent or another session, not you) run it and check it against the goal. Only then say that it is done.
2. If the job is larger, read `USAGE.md` and use the board: `python3 .harness/bin/blackboard.py status`. Claim a task together with the files it will change before you edit them. The agent that did the work never approves it: the command refuses. Run at most 4 agents at the same time. When the user asks for heavy use or for more agents, go up to 15 and do not ask first. Above 15, ask.
3. Do not run commands that destroy work, such as `rm -rf`, `git reset --hard` or a force push. To take a file out, use `python3 .harness/bin/safe_delete.py quarantine <path>`. Push or publish only when the user asked for it or said yes.
4. The full rules: `ORCHESTRATION.md` (section 9, "Size first", comes first) and `.harness/harness-rules.md`.
<!-- END UNIVERSAL-HARNESS -->
""".encode()
LINKED_BLOCK = AGENTS_BLOCK.replace(b"<!-- END UNIVERSAL-HARNESS -->",
                                    b"@.harness/harness-rules.md\n<!-- END UNIVERSAL-HARNESS -->")
# the rules file: the four work rules, one line with ---, then the bytes of claude.md
WORK_RULES = AGENTS_BLOCK.split(b"<!-- BEGIN UNIVERSAL-HARNESS -->\n", 1)[1].rsplit(
    b"<!-- END UNIVERSAL-HARNESS -->", 1)[0]
RULES_HEAD = WORK_RULES + b"\n---\n\n"
GEMINI_BLOCK = b"<!-- BEGIN UNIVERSAL-HARNESS -->\n@AGENTS.md\n<!-- END UNIVERSAL-HARNESS -->\n"


def migrate_env(target, *flags, **env):
    """Like migrate(), with GEMINI_CLI out of the environment unless a test sets it."""
    base = {k: v for k, v in os.environ.items() if k != "GEMINI_CLI"}
    base.update(env)
    return subprocess.run([sys.executable, str(SCRIPT), str(target), *flags],
                          capture_output=True, text=True, env=base)


class MigrateAgentFiles(unittest.TestCase):
    """AGENTS.md (Codex and Antigravity) and GEMINI.md get a block by the same rule as CLAUDE.md."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        self.project = self.base / "project"
        self.project.mkdir()
        self.agents = self.project / "AGENTS.md"
        self.claude = self.project / "CLAUDE.md"
        self.gemini = self.project / "GEMINI.md"

    def link(self, name, to):
        try:
            os.symlink(str(to), str(self.project / name))
        except (OSError, NotImplementedError):
            self.skipTest("this system cannot make links")

    # ---- AGENTS.md: the same add rule as CLAUDE.md ----

    def test_a_bare_project_gets_a_new_agents_md_with_the_block_only(self):
        r = migrate_env(self.project)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.agents.read_bytes(), AGENTS_BLOCK)
        self.assertEqual(self.claude.read_bytes(), BLOCK)
        self.assertFalse(self.gemini.exists())

    def test_an_existing_agents_md_gets_one_blank_line_then_the_block_and_the_undo_is_byte_exact(self):
        own = b"# Agents\nMy own rules.\n"
        self.agents.write_bytes(own)
        r = migrate_env(self.project)
        self.assertEqual(r.returncode, 0, r.stderr)
        after = self.agents.read_bytes()
        self.assertEqual(after, own + b"\n" + AGENTS_BLOCK)
        self.assertEqual(after[:len(own)], own)
        self.assertEqual(after[:len(after) - len(AGENTS_BLOCK) - 1], own, "deleting the blank line and the block gives it back")
        self.assertNotIn("no final newline", r.stdout)

    def test_an_agents_md_without_a_final_newline_gets_one_and_the_report_says_so(self):
        own = b"# Agents\nlast line, no newline"
        self.agents.write_bytes(own)
        dry = migrate_env(self.project, "--dry-run")
        self.assertIn("no final newline", dry.stdout)
        self.assertEqual(self.agents.read_bytes(), own)
        r = migrate_env(self.project)
        self.assertEqual(r.returncode, 0, r.stderr)
        after = self.agents.read_bytes()
        self.assertEqual(after, own + b"\n\n" + AGENTS_BLOCK)
        self.assertEqual(after[:len(after) - len(AGENTS_BLOCK) - 2], own)
        self.assertIn("had no final newline, so one newline was added after its last line", r.stdout)

    def test_markers_already_in_agents_md_leave_it_untouched_also_with_force(self):
        own = b"mine\n<!-- BEGIN UNIVERSAL-HARNESS -->\nold\n<!-- END UNIVERSAL-HARNESS -->\nmore"
        self.agents.write_bytes(own)
        r = migrate_env(self.project)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.agents.read_bytes(), own)
        self.assertIn("AGENTS.md already has UNIVERSAL-HARNESS markers", r.stdout)
        self.assertEqual(migrate_env(self.project, "--force").returncode, 0)
        self.assertEqual(self.agents.read_bytes(), own)

    def test_force_on_a_project_without_markers_adds_the_agents_block_once(self):
        own = b"mine\n"
        self.agents.write_bytes(own)
        self.assertEqual(migrate_env(self.project).returncode, 0)
        self.assertEqual(migrate_env(self.project, "--force").returncode, 0)
        self.assertEqual(self.agents.read_bytes(), own + b"\n" + AGENTS_BLOCK)

    def test_the_dry_run_writes_nothing_and_names_agents_md(self):
        self.agents.write_bytes(b"mine\n")
        r = migrate_env(self.project, "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("lines to " + str(self.agents), r.stdout)
        self.assertEqual(tree(self.project), {"AGENTS.md": b"mine\n"})

    def test_an_agents_md_over_32000_bytes_is_reported(self):
        self.agents.write_bytes(b"x" * 33000 + b"\n")
        r = migrate_env(self.project)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Codex reads only its first 32 KiB", r.stdout)
        small = self.base / "small"
        small.mkdir()
        self.assertNotIn("32 KiB", migrate_env(small).stdout)

    # ---- CLAUDE.md and AGENTS.md are one file ----

    def test_claude_md_a_link_to_agents_md_gets_one_block(self):
        self.agents.write_bytes(b"# Shared\n")
        self.link("CLAUDE.md", "AGENTS.md")
        r = migrate_env(self.project)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.agents.read_bytes(), b"# Shared\n\n" + LINKED_BLOCK)
        self.assertTrue(self.claude.is_symlink())
        self.assertEqual(self.claude.read_bytes().count(b"BEGIN UNIVERSAL-HARNESS"), 1)

    def test_agents_md_a_link_to_claude_md_gets_one_block(self):
        self.claude.write_bytes(b"# Shared\n")
        self.link("AGENTS.md", "CLAUDE.md")
        r = migrate_env(self.project)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.claude.read_bytes(), b"# Shared\n\n" + LINKED_BLOCK)
        self.assertTrue(self.agents.is_symlink())
        self.assertEqual(self.agents.read_bytes().count(b"BEGIN UNIVERSAL-HARNESS"), 1)

    def test_a_link_that_leaves_the_project_is_never_written_through(self):
        outside = self.base / "outside.md"
        outside.write_bytes(b"not part of the project\n")
        self.link("AGENTS.md", outside)
        r = migrate_env(self.project)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(outside.read_bytes(), b"not part of the project\n")
        self.assertIn("resolves outside", r.stdout)
        self.assertEqual(self.claude.read_bytes(), BLOCK, "the other file is still done")

    def test_a_claude_md_link_that_leaves_the_project_is_never_written_through(self):
        outside = self.base / "outside.md"
        outside.write_bytes(b"not part of the project\n")
        self.link("CLAUDE.md", outside)
        r = migrate_env(self.project)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(outside.read_bytes(), b"not part of the project\n")
        self.assertIn("resolves outside", r.stdout)
        self.assertEqual(self.agents.read_bytes(), AGENTS_BLOCK)

    # ---- GEMINI.md ----

    def test_an_existing_gemini_md_gets_the_three_lines(self):
        self.gemini.write_bytes(b"# Gemini\n")
        self.assertEqual(migrate_env(self.project).returncode, 0)
        self.assertEqual(self.gemini.read_bytes(), b"# Gemini\n\n" + GEMINI_BLOCK)

    def test_a_gemini_folder_makes_a_new_gemini_md(self):
        (self.project / ".gemini").mkdir()
        self.assertEqual(migrate_env(self.project).returncode, 0)
        self.assertEqual(self.gemini.read_bytes(), GEMINI_BLOCK)

    def test_the_gemini_cli_variable_makes_a_new_gemini_md(self):
        self.assertEqual(migrate_env(self.project, GEMINI_CLI="1").returncode, 0)
        self.assertEqual(self.gemini.read_bytes(), GEMINI_BLOCK)

    def test_none_of_the_three_conditions_leaves_gemini_md_alone(self):
        self.assertEqual(migrate_env(self.project).returncode, 0)
        self.assertFalse(self.gemini.exists())

    def test_a_gemini_md_that_already_loads_agents_md_is_left_as_it_is(self):
        for line in (b"@AGENTS.md", b"@./AGENTS.md"):
            project = self.base / ("p" + str(len(line)))
            project.mkdir()
            own = b"# Gemini\n" + line + b"\nmore\n"
            (project / "GEMINI.md").write_bytes(own)
            r = migrate_env(project)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((project / "GEMINI.md").read_bytes(), own)
            self.assertIn("already loads AGENTS.md", r.stdout)

    def test_gemini_md_markers_already_there_are_left_untouched(self):
        own = b"<!-- BEGIN UNIVERSAL-HARNESS -->\nx\n<!-- END UNIVERSAL-HARNESS -->\n"
        self.gemini.write_bytes(own)
        self.assertEqual(migrate_env(self.project, "--force").returncode, 0)
        self.assertEqual(self.gemini.read_bytes(), own)

    # ---- a write that fails does not stop the install ----

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root can write a read-only file")
    def test_a_read_only_agents_md_is_reported_and_the_install_goes_on(self):
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        self.agents.write_bytes(b"locked\n")
        os.chmod(str(self.agents), 0o444)
        self.addCleanup(os.chmod, str(self.agents), 0o644)
        r = migrate_env(self.project)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.agents.read_bytes(), b"locked\n")
        failed = [ln for ln in r.stdout.splitlines() if ln.lstrip().startswith("[FAILED")]
        self.assertEqual(len(failed), 1, r.stdout)
        self.assertIn("AGENTS.md", failed[0])
        self.assertIn("Permission denied", failed[0])
        last = r.stdout.rstrip().splitlines()[-1]
        self.assertTrue(last.startswith("NOT WRITTEN: "), last)
        self.assertIn("AGENTS.md", last)
        self.assertIn("Permission denied", last)
        self.assertEqual(self.claude.read_bytes(), BLOCK, "the next file was written")
        self.assertTrue((self.project / ".harness" / "bin" / "blackboard.py").is_file())
        self.assertIn(".harness/locks/*.lock", (self.project / ".gitignore").read_text(encoding="utf-8"))

    # ---- the four work rules reach every agent through the rules file ----

    def test_the_rules_file_starts_with_the_four_work_rules_and_claude_md_stays_at_three_lines(self):
        self.assertEqual(migrate_env(self.project).returncode, 0)
        rules = (self.project / ".harness" / "harness-rules.md").read_bytes()
        self.assertTrue(rules.startswith(RULES_HEAD), "work rules, a line with ---, then claude.md")
        self.assertTrue(rules.endswith(SPEC.read_bytes()))
        text = rules.decode()
        for word in ("Size the job", "git reset --hard", "force push", "safe_delete.py", "blackboard.py"):
            self.assertIn(word, text.split("\n---\n")[0])
        self.assertEqual(len(self.claude.read_bytes().splitlines()), 3, "the user's file stays short")

    def test_a_source_whose_rules_file_already_has_the_work_rules_is_copied_as_it_is(self):
        first = self.base / "first"
        first.mkdir()
        self.assertEqual(migrate_env(first).returncode, 0)
        second = self.base / "second"
        second.mkdir()
        r = subprocess.run([sys.executable, str(first / ".harness" / "bin" / "migrate_project.py"), str(second)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        data = (second / ".harness" / "harness-rules.md").read_bytes()
        self.assertEqual(data, (first / ".harness" / "harness-rules.md").read_bytes())
        self.assertEqual(data.count(b"Size the job"), 1, "the text is never there twice")

    # ---- the block names only what exists ----

    def test_every_command_and_section_named_in_the_block_exists(self):
        self.assertEqual(migrate_env(self.project).returncode, 0)
        text = AGENTS_BLOCK.decode()
        commands = re.findall(r"`(python3 \.harness/bin/[^`]+)`", text)
        self.assertEqual(len(commands), 2, commands)
        for command in commands:
            words = []
            for word in command.split()[1:]:
                if word.startswith("<"):
                    break
                words.append(word)
            r = subprocess.run([sys.executable, *words[:1], *words[1:], "--help"], cwd=str(self.project),
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, command + "\n" + r.stderr)
            self.assertIn("usage:", r.stdout, command)
        claim = subprocess.run([sys.executable, ".harness/bin/blackboard.py", "claim", "--help"],
                               cwd=str(self.project), capture_output=True, text=True)
        self.assertIn("--file", claim.stdout, "the block says to claim a task with its files")
        for name in re.findall(r"`([A-Z]+\.md)`", text):
            self.assertTrue((self.project / name).is_file(), name)
        self.assertTrue((self.project / ".harness" / "harness-rules.md").is_file())
        self.assertIn("## 9. Size first", (self.project / "ORCHESTRATION.md").read_text(encoding="utf-8"))

    # ---- the next steps ----

    def test_the_next_steps_say_the_hooks_are_on_and_nobody_reopens(self):
        tail = migrate_env(self.project).stdout
        tail = tail[tail.index("Next steps:"):]
        self.assertIn("1. Go on in this same conversation: nobody has to reopen anything. "
                      "If the user gave no goal, ask for it now in one sentence.", tail)
        self.assertIn("5. Hooks: Claude Code 2.1.257 or newer has them on already; an older one, from the "
                      "next time it opens here. Other agents have no hooks: they follow AGENTS.md.", tail)
        self.assertIn("6. To watch the board in a browser: python3 .harness/bin/console.py --open", tail)

    def test_the_next_steps_say_the_hooks_are_off_when_the_projects_settings_were_kept(self):
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "settings.json").write_text("{}\n", encoding="utf-8")
        tail = migrate_env(self.project).stdout
        tail = tail[tail.index("Next steps:"):]
        self.assertIn("5. Hooks: off, because the project's own .claude/settings.json was kept.", tail)
        self.assertNotIn("2.1.257", tail)

    def test_the_docstring_describes_agents_md_gemini_md_and_the_failures(self):
        doc = " ".join(SCRIPT.read_text(encoding="utf-8").split('"""')[1].split())
        for needle in ("AGENTS.md", "GEMINI.md", "@AGENTS.md", "32 KiB", "resolves outside the target folder",
                       "[FAILED]", "GEMINI_CLI", ".gemini/", "same session"):
            self.assertIn(needle, doc)


class PublicTextAboutHooks(unittest.TestCase):
    """No public text tells a person to reopen the agent, or says that the hooks wait for the next
    session without the version that decides it."""

    FILES = ("README.md", "plugins/serenissima-harness/README.md",
             "plugins/serenissima-harness/skills/start/SKILL.md",
             "plugins/serenissima-harness/scripts/bring_harness.py",
             ".harness/bin/migrate_project.py", "hf-space/build_page.py", "hf-space/index.html")

    def test_nothing_says_reopen_claude_code(self):
        for name in self.FILES:
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertNotIn("Reopen Claude Code", text, name)
            self.assertNotIn("Reopen it there", text, name)

    def test_next_time_it_opens_always_comes_with_the_version(self):
        for name in self.FILES:
            text = " ".join((ROOT / name).read_text(encoding="utf-8").split())
            for found in re.finditer(r"next time (Claude Code|it) opens", text):
                near = text[max(0, found.start() - 240):found.end() + 240]
                self.assertIn("2.1.257", near, name + ": " + near)


if __name__ == "__main__":
    unittest.main()
