"""migrate_project.py closes with the size-first next steps (and not on --dry-run)."""
import http.client
import json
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
            self.assertIn("Reopen it there before board work.", tail)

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


BLOCK = ("<!-- BEGIN UNIVERSAL-HARNESS -->\n@.harness/harness-rules.md\n"
         "<!-- END UNIVERSAL-HARNESS -->\n").encode()
SPEC = ROOT / "claude.md"


def tree(folder):
    """Every file under folder, with its bytes."""
    return {str(f.relative_to(folder)): f.read_bytes()
            for f in sorted(Path(folder).rglob("*")) if f.is_file()}


class MigrateRules(unittest.TestCase):
    """The rules go to .harness/harness-rules.md, byte for byte the spec of this repository, and
    the project's CLAUDE.md only gets one empty line and three lines that load that file."""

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

    def test_a_project_with_its_own_claude_md_gets_one_empty_line_and_three_lines(self):
        own = "# My notes\nDo not touch.\n".encode()
        self.claude.write_bytes(own)
        r = migrate(self.project)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.claude.read_bytes(), own + b"\n" + BLOCK)
        self.assertEqual(self.rules.read_bytes(), SPEC.read_bytes())
        self.assertNotIn("no final newline", r.stdout)

    def test_a_bare_project_gets_the_three_lines_only(self):
        r = migrate(self.project)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.claude.read_bytes(), BLOCK)
        self.assertEqual(len(BLOCK.splitlines()), 3)
        self.assertEqual(self.rules.read_bytes(), SPEC.read_bytes())

    def test_an_empty_claude_md_gets_the_three_lines_only(self):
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
        self.assertEqual(self.rules.read_bytes(), SPEC.read_bytes(), "the rules file is still written")
        r2 = migrate(self.project, "--force")
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(self.claude.read_bytes(), own)
        self.assertEqual(self.rules.read_bytes(), SPEC.read_bytes())
        self.assertTrue((self.project / ".harness.bak-1" / "harness-rules.md").is_file())

    def test_force_on_a_project_without_markers_adds_the_block_once(self):
        own = b"mine\n"
        self.claude.write_bytes(own)
        self.assertEqual(migrate(self.project).returncode, 0)
        self.assertEqual(migrate(self.project, "--force").returncode, 0)
        self.assertEqual(self.claude.read_bytes(), own + b"\n" + BLOCK)

    def test_the_dry_run_names_the_rules_file_and_the_three_lines_and_writes_nothing(self):
        self.claude.write_bytes(b"mine\n")
        r = migrate(self.project, "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(".harness/harness-rules.md", r.stdout)
        self.assertIn("append 3 lines to", r.stdout)
        self.assertIn("@.harness/harness-rules.md", r.stdout)
        self.assertEqual(tree(self.project), {"CLAUDE.md": b"mine\n"})

    def test_no_ignore_line_hides_the_rules_file(self):
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        self.assertEqual(migrate(self.project).returncode, 0)
        self.assertTrue((self.project / ".gitignore").is_file())
        for name in (".harness/harness-rules.md", "CLAUDE.md"):
            check = subprocess.run(["git", "-C", str(self.project), "check-ignore", "-q", name])
            self.assertEqual(check.returncode, 1, name + " must not be ignored")

    def test_the_docstring_describes_the_three_lines_and_the_rules_file(self):
        doc = " ".join(SCRIPT.read_text(encoding="utf-8").split('"""')[1].split())
        for needle in ("harness-rules.md", "three lines", "<!-- BEGIN UNIVERSAL-HARNESS -->",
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
        self.assertEqual((second / ".harness" / "harness-rules.md").read_bytes(), SPEC.read_bytes())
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
        self.assertEqual((second / ".harness" / "harness-rules.md").read_bytes(), spec + b"\n")
        for name, data in tree(second).items():
            self.assertNotIn(b"PRIVATE-NOTE", data, name)


if __name__ == "__main__":
    unittest.main()
