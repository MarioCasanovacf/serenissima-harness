"""The Claude Code plugin is a light folder with no hooks, listed by a relative path.

Pins what the front door needs: a stranger without a GitHub SSH key can install it (the
marketplace source is a path inside the repository, not an SSH clone), the repository root is
not itself a plugin (its Codex hooks must never load in Claude Code), and bring_harness.py
adds the harness to a project, never deletes and never overwrites.
"""
import html
import hashlib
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
MARKET = ROOT / ".claude-plugin" / "marketplace.json"
PLUGIN = ROOT / "plugins" / "serenissima-harness"
BRING = PLUGIN / "scripts" / "bring_harness.py"
HAVE_GIT = shutil.which("git") is not None


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def front_matter(path):
    text = Path(path).read_text(encoding="utf-8")
    assert text.startswith("---\n"), "SKILL.md must open with front matter"
    head, _, body = text[4:].partition("\n---\n")
    fields = {}
    for line in head.splitlines():
        key, sep, value = line.partition(":")
        assert sep, "front matter line without a colon: " + line
        fields[key.strip()] = value.strip().strip('"')
    return fields, body


def snapshot(folder):
    """Every path under folder with a hash of its bytes: any write, rename or delete shows."""
    out = {}
    for p in sorted(Path(folder).rglob("*")):
        key = str(p.relative_to(folder))
        out[key] = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "dir"
    return out


def run_bring(*args, env=None, script=BRING):
    return subprocess.run([sys.executable, str(script), *map(str, args)],
                          capture_output=True, text=True, env=env, timeout=300)


def load_module(script):
    spec = importlib.util.spec_from_file_location("bring_harness_under_test", str(script))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def line_after(text, label):
    """The rest of the first line of text that starts with label."""
    for line in text.splitlines():
        if line.startswith(label):
            return line[len(label):].strip()
    raise AssertionError("no line starts with {!r} in:\n{}".format(label, text))


def split_top_level(text, sep=","):
    """Split on sep outside parentheses."""
    parts, depth, cur = [], 0, ""
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == sep and depth == 0:
            parts.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        parts.append(cur.strip())
    return parts


def files_only(snap):
    return {k: v for k, v in snap.items() if v != "dir"}


class MarketplaceAndLayout(unittest.TestCase):
    def test_source_is_a_relative_path_that_exists_inside_the_repository(self):
        market = load_json(MARKET)
        self.assertEqual(len(market["plugins"]), 1)
        source = market["plugins"][0]["source"]
        self.assertIsInstance(source, str, "an object source (github, url) clones over the network")
        self.assertTrue(source.startswith("./"), source)
        self.assertNotIn("..", source)
        target = (ROOT / source).resolve()
        self.assertTrue(target.is_dir(), target)
        target.relative_to(ROOT.resolve())  # raises if it escapes the repository

    def test_no_manifest_at_the_repository_root(self):
        self.assertFalse((ROOT / ".claude-plugin" / "plugin.json").exists(),
                         "the root must not act as a plugin: its hooks/ is the Codex packaging")
        self.assertEqual(sorted(p.name for p in (ROOT / ".claude-plugin").iterdir()), ["marketplace.json"])

    def test_plugin_folder_has_no_hooks_and_no_symlink(self):
        self.assertFalse((PLUGIN / "hooks").exists())
        self.assertFalse((PLUGIN / ".claude-plugin" / "hooks.json").exists())
        manifest = load_json(PLUGIN / ".claude-plugin" / "plugin.json")
        self.assertNotIn("hooks", manifest)
        for dirpath, dirnames, filenames in os.walk(str(PLUGIN)):
            for name in dirnames + filenames:
                self.assertFalse(os.path.islink(os.path.join(dirpath, name)), name)

    def test_names_and_version_agree(self):
        market = load_json(MARKET)
        manifest = load_json(PLUGIN / ".claude-plugin" / "plugin.json")
        self.assertEqual(market["name"], "serenissima-harness")
        self.assertEqual(market["plugins"][0]["name"], manifest["name"])
        self.assertEqual(manifest["name"], PLUGIN.name)
        generation = load_json(ROOT / ".harness" / "state.json")["harness_generation"]
        self.assertEqual(manifest["version"], "{}.0.0".format(generation))

    def test_the_words_of_the_front_door(self):
        market = load_json(MARKET)
        manifest = load_json(PLUGIN / ".claude-plugin" / "plugin.json")
        blob = json.dumps([market, manifest])
        self.assertIn("Your agent says it's done. A different agent has to agree.", market["description"])
        self.assertIn("refuses to let an agent approve its own work", blob)
        self.assertNotIn("digital society", blob)
        self.assertNotIn("DAG", blob)

    def test_the_readme_has_the_agent_table_and_no_second_chat(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("| Agent | One message is enough | Reads the rules in later sessions | Automatic guards |", text)
        for row in ("| Claude Code | yes | yes | yes, from the same session in version 2.1.257 or newer |",
                    "| Codex | yes, it asks you before it downloads, because its sandbox has no network | yes | no |",
                    "| Antigravity | yes | yes | no |",
                    "| Gemini CLI | not tested with an account | `GEMINI.md` loads the rules when the project uses it | no |"):
            self.assertIn(row, text)
        self.assertIn("(tested on macOS, 30 December 2026)", text)
        self.assertTrue(text.split("Made for Claude Code.", 1)[0].endswith("\n\n"))
        flat = " ".join(text.split())
        self.assertIn("That same message is enough: no second chat, and nothing to reopen.", flat)
        self.assertIn("Do not merge or copy this repository into the project", flat)
        self.assertIn("If your sandbox has no network, ask the user to let you run the clone outside it.", flat)
        self.assertIn("`CLAUDE.md`, `AGENTS.md`, `.gitignore`, and `GEMINI.md` when it applies", flat)

    def test_the_record_in_the_front_door_is_the_real_one(self):
        """README and the public page quote the notes of a real task word for word: outside the
        marked cuts, a line must be a whole note of that agent, in the board of the recorded run."""
        run = ROOT / "projects" / "three-companies"
        notes = next(t for t in load_json(run / "board.json")["tasks"] if t["id"] == "T-002")["notes"]
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        block = text.split("```text\n", 1)[1].split("\n```", 1)[0]
        page = html.unescape((ROOT / "hf-space" / "index.html").read_text(encoding="utf-8"))
        self.assertEqual(len(block.splitlines()), 4)
        for line in block.splitlines():
            agent, quote = line.split(None, 1)
            whole = r"(?:\A|\s).*?\S.*?".join(re.escape(p.strip()) for p in quote.split("[...]"))
            self.assertTrue(any(n["agent"] == agent and re.fullmatch(whole, n["note"].strip(), re.S)
                                for n in notes), line)
            self.assertIn("<b>{}</b><span>{}</span>".format(agent, quote), page)
        self.assertEqual((ROOT / "hf-space" / "three-companies.svg").read_bytes(), (run / "run.svg").read_bytes())

    def test_agents_md_gives_the_install_and_start_commands(self):
        text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        note = text[text.index("## Multi-engine note"):]
        self.assertIn("/plugin marketplace add MarioCasanovacf/serenissima-harness", note)
        self.assertIn("/plugin install serenissima-harness@serenissima-harness", note)
        self.assertIn("/serenissima-harness:start", note)
        self.assertNotIn("ships plugin packaging", note)

    def test_license_is_the_root_license(self):
        self.assertEqual((PLUGIN / "LICENSE").read_bytes(), (ROOT / "LICENSE").read_bytes())
        self.assertTrue((PLUGIN / "README.md").is_file())

    def test_skill_front_matter_is_valid(self):
        fields, body = front_matter(PLUGIN / "skills" / "start" / "SKILL.md")
        self.assertEqual(fields["name"], "start")
        self.assertTrue(fields["description"])
        self.assertLessEqual(len(fields["description"]), 1024)
        self.assertIn("argument-hint", fields)
        self.assertIn("${CLAUDE_PLUGIN_ROOT}/scripts/bring_harness.py", body)
        self.assertIn("$ARGUMENTS", body)
        self.assertIn("section 9", body)
        self.assertIn("2.1.257", body)
        self.assertNotIn("Reopen", body)
        self.assertIn("--dry-run", body)


def section_bullets(text, heading):
    """The bullets of a '## heading' section, each joined into one line, spaces squeezed."""
    body = text.split("## " + heading + "\n", 1)[1].split("\n## ", 1)[0]
    bullets, cur = [], None
    for line in body.splitlines():
        if line.startswith("- "):
            cur = [line[2:].strip()]
            bullets.append(cur)
        elif cur is not None and line.startswith("  ") and line.strip():
            cur.append(line.strip())
        else:
            cur = None
    return [" ".join(b) for b in bullets]


class PluginWords(unittest.TestCase):
    """The words of the plugin's README and skill: the limits, the sizes, the console command, the
    three lines in CLAUDE.md and what the hooks do."""

    @classmethod
    def setUpClass(cls):
        cls.readme = (PLUGIN / "README.md").read_text(encoding="utf-8")
        cls.skill = (PLUGIN / "skills" / "start" / "SKILL.md").read_text(encoding="utf-8")
        cls.flat = " ".join(cls.readme.split())

    def test_the_six_limits_are_there_and_the_same_as_the_repository_readme(self):
        mine = section_bullets(self.readme, "Limits")
        self.assertEqual(len(mine), 6, mine)
        for needle in ("Agent names are labels", "also a model", "cost more tokens", "not a sandbox",
                       "runs the test suite on Linux", "automatic guards (hooks) exist only in Claude Code"):
            self.assertEqual(sum(needle in b for b in mine), 1, needle)
        self.assertEqual(mine, section_bullets((ROOT / "README.md").read_text(encoding="utf-8"), "Limits"))

    def test_the_three_time_ranges_and_where_they_come_from(self):
        for needle in ("1 to 2.5 minutes", "3.5 to 6", "6 to 11", "20 hidden checks",
                       "a direction, not a constant", "ORCHESTRATION.md, section 9"):
            self.assertIn(needle, self.flat)

    def test_the_console_command_is_the_one_that_works_from_the_projects_root(self):
        self.assertIn("python3 .harness/bin/console.py --open", self.readme)
        self.assertIn("from the project's root", self.flat)

    def test_what_it_needs_is_one_line(self):
        body = self.readme.split("## What it needs\n", 1)[1].split("\n## ", 1)[0].strip()
        self.assertEqual(body, "Python 3.9 or newer, git, and Claude Code or another agent that can run commands.")

    def test_the_three_lines_and_the_hooks_are_said_in_full_in_the_readme_and_the_skill(self):
        for name, text in (("README", " ".join(self.readme.split())), ("SKILL", " ".join(self.skill.split()))):
            for needle in ("hree lines at the end of `CLAUDE.md`, between two markers, that load "
                           "`.harness/harness-rules.md`",
                           "Hooks in `.claude/settings.json`, only if the project has no such file",
                           "keep agents off each other's files",
                           "keep a local log of what your agents run",
                           "refuse commands that destroy work, such as `rm -rf`, `git reset --hard` or a force push",
                           "yours stays as it is and the hooks stay off until you add them by hand"):
                self.assertIn(needle, text, name)
        self.assertIn("the rules your agent reads when a session starts", " ".join(self.readme.split()))
        self.assertNotIn("a block in `CLAUDE.md`", self.skill)

    def test_the_hook_examples_are_refused_by_the_guard(self):
        """The guard logs each refusal in the project it is told about. Tell it about a
        temporary one: these are not real refusals, and this repository's log is evidence."""
        tool = ROOT / ".harness" / "bin" / "prevent_data_loss.py"
        examples = ("rm -rf build", "git reset --hard HEAD~1", "git push --force origin main")
        with tempfile.TemporaryDirectory() as tmp:
            env = {k: v for k, v in os.environ.items()
                   if k not in ("CLAUDE_PROJECT_DIR", "CODEX_WORKSPACE_ROOT", "CODEX_PROJECT_DIR")}
            for command in examples:
                r = subprocess.run([sys.executable, str(tool)], capture_output=True, text=True, env=env,
                                   input=json.dumps({"tool_name": "Bash", "tool_input": {"command": command},
                                                     "cwd": tmp}))
                self.assertEqual(r.returncode, 2, command)
            log = Path(tmp) / ".harness" / "logs" / "events.jsonl"
            self.assertEqual(len(log.read_text(encoding="utf-8").splitlines()), len(examples))

    def test_the_install_prints_what_it_added_and_how_to_undo_and_the_failure_link(self):
        self.assertIn("the install prints exactly what it added and how to undo it", self.flat)
        link = ("https://github.com/MarioCasanovacf/serenissima-harness/issues/new?title=First%20run%3A%20"
                "&body=What%20I%20ran%3A%0A%0AWhat%20it%20printed%3A%0A%0AMy%20system%20and%20Python%20version%3A%0A")
        self.assertIn("Did it fail on your machine? [Open an issue](" + link + ") with what you ran and what "
                      "it printed. That helps more than a star.", self.flat)

    def test_the_manual_route_is_called_by_hand(self):
        self.assertIn("\n## By hand\n", self.readme)
        self.assertNotIn("Without the plugin", self.readme)
        self.assertIn("migrate_project.py <your-project> --dry-run", self.readme)


BLOCK = ("<!-- BEGIN UNIVERSAL-HARNESS -->\n@.harness/harness-rules.md\n"
         "<!-- END UNIVERSAL-HARNESS -->\n").encode()


@unittest.skipUnless(HAVE_GIT, "git is needed for the project fixtures")
class BringHarness(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        self.project = self.base / "my project"  # a space on purpose
        self.project.mkdir()
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)

    def bring(self, *flags):
        return run_bring(self.project, "--from", ROOT, *flags)

    def test_preview_writes_nothing(self):
        before = snapshot(self.project)
        r = self.bring("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(snapshot(self.project), before)
        self.assertIn("Nothing was written", r.stdout)
        self.assertIn(".harness/", r.stdout)

    def test_bring_adds_and_a_second_run_changes_nothing(self):
        r = self.bring()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.project / ".harness" / "bin" / "blackboard.py").is_file())
        self.assertTrue((self.project / "ORCHESTRATION.md").is_file())
        self.assertTrue((self.project / ".claude" / "settings.json").is_file())
        self.assertIn("Hooks: on in Claude Code 2.1.257 or newer, from this same session; in an older one, "
                      "from the next time it opens in this project. Other agents have no hooks: they follow "
                      "AGENTS.md.", r.stdout)
        self.assertNotIn("Reopen", r.stdout)
        self.assertIn("To undo", r.stdout)
        self.assertIn("any folder that this leaves empty", r.stdout)
        self.assertIn("console.py --open", r.stdout)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        after_first = snapshot(self.project)
        r2 = self.bring()
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("already in", r2.stdout)
        self.assertEqual(snapshot(self.project), after_first)

    def test_an_existing_settings_json_is_kept_and_said_so(self):
        (self.project / ".claude").mkdir()
        mine = self.project / ".claude" / "settings.json"
        mine.write_text('{"permissions": {"allow": ["Bash(ls:*)"]}}\n', encoding="utf-8")
        orch = self.project / "ORCHESTRATION.md"
        orch.write_text("my own orchestration notes\n", encoding="utf-8")
        r = self.bring()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(mine.read_text(encoding="utf-8"), '{"permissions": {"allow": ["Bash(ls:*)"]}}\n')
        self.assertEqual(orch.read_text(encoding="utf-8"), "my own orchestration notes\n")
        self.assertIn("the hooks are not on", r.stdout)
        self.assertIn("refuse commands that destroy work", r.stdout)
        self.assertIn('"hooks" block', r.stdout)
        self.assertNotIn("Hooks: on", r.stdout)
        self.assertIn(".claude/settings.json", r.stdout.split("Left alone")[1])

    def test_a_project_that_does_not_exist_is_a_clear_error(self):
        r = run_bring(self.base / "nowhere", "--from", ROOT)
        self.assertEqual(r.returncode, 1)
        self.assertIn("does not exist", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_a_from_folder_that_is_not_a_checkout_is_a_clear_error(self):
        before = snapshot(self.project)
        r = run_bring(self.project, "--from", self.base)
        self.assertEqual(r.returncode, 1)
        self.assertIn("not a harness checkout", r.stderr)
        self.assertEqual(snapshot(self.project), before)

    # ---- what is new and what was only extended ----

    OWN_FILES = {
        "CLAUDE.md": "# My notes\nDo not touch.\n",
        ".gitignore": "node_modules/\n*.log\n",
        ".claude/agents/mine.md": "my own agent\n",
        ".claude/skills/mine/SKILL.md": "---\nname: mine\n---\nmy own skill\n",
    }

    def write_own_files(self):
        for name, text in self.OWN_FILES.items():
            path = self.project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def follow_the_undo(self, stdout, folder):
        """Does what the printed text says, to the letter, inside folder, and nothing more:
        remove .harness/ and the new files named under Added; in each file named under
        'Added lines to files you already have', delete only the last N lines it names."""
        folder = Path(folder)
        for item in split_top_level(line_after(stdout, "Added:")):
            grouped = re.match(r"(\d+) files in (\S+) \((.*)\)$", item)
            if item.startswith(".harness/"):
                shutil.rmtree(str(folder / ".harness"))
            elif grouped:
                names = [n.strip() for n in grouped.group(3).split(",")]
                self.assertEqual(len(names), int(grouped.group(1)))
                for name in names:
                    (folder / grouped.group(2) / name).unlink()
            else:
                (folder / item.partition(" (")[0]).unlink()
        if "Added lines to files you already have:" not in stdout:
            return
        parts = line_after(stdout, "Added lines to files you already have:").split("; ")
        for part in parts:
            name, _, what = part.partition(" (")
            count = int(re.search(r"the last (\d+) lines", what).group(1))
            path = folder / name
            kept = path.read_bytes().splitlines(keepends=True)
            self.assertGreater(len(kept), count)
            data = b"".join(kept[:len(kept) - count])
            if "no newline at its end, so one newline was added after it" in what:
                self.assertTrue(data.endswith(b"\n"))
                data = data[:-1]
            path.write_bytes(data)

    def test_the_undo_never_says_to_remove_a_file_that_may_hold_later_work(self):
        r = self.bring()
        self.assertEqual(r.returncode, 0, r.stderr)
        undo = line_after(r.stdout, "To undo")
        self.assertIn("The exceptions are CLAUDE.md, AGENTS.md, .gitignore and .claude/settings.json", undo)
        self.assertIn("remove only the harness block or lines from them", undo)
        self.assertIn("only if nothing else is in it", undo)

    def test_added_names_no_file_the_project_already_had(self):
        self.write_own_files()
        for flags, added, lines_to in (
                (("--dry-run",), "It would add:", "It would add lines to files you already have:"),
                ((), "Added:", "Added lines to files you already have:")):
            r = self.bring(*flags)
            self.assertEqual(r.returncode, 0, r.stderr)
            new = line_after(r.stdout, added)
            for name in ("CLAUDE.md", ".gitignore", "mine"):
                self.assertNotIn(name, new, "{} is the project's own, it is not new".format(name))
            self.assertIn(".harness/", new)
            self.assertIn("6 files in .claude/agents (", new)
            extended = line_after(r.stdout, lines_to)
            self.assertIn("CLAUDE.md (", extended)
            self.assertIn(".gitignore (", extended)
            self.assertNotIn("mine", extended)
            self.assertIn("UNIVERSAL-HARNESS", extended)

    def test_a_folder_is_never_listed_when_the_project_had_files_in_it(self):
        self.write_own_files()
        r = self.bring()
        items = split_top_level(line_after(r.stdout, "Added:"))
        for item in items:
            self.assertNotIn(item, (".claude", ".claude/agents", ".claude/skills", ".claude/skills/mine"))
            if item.startswith(".harness/") or re.match(r"\d+ files in ", item):
                continue
            # every plain path is a file the migration wrote, not one the project had
            item = item.partition(" (")[0]
            self.assertTrue((self.project / item).is_file(), item)
            self.assertNotIn(item, self.OWN_FILES)

    def test_following_the_undo_text_gives_the_original_files_back_byte_for_byte(self):
        self.write_own_files()
        original = files_only(snapshot(self.project))
        r = self.bring()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotEqual(files_only(snapshot(self.project)), original)
        undone = self.base / "undone"
        shutil.copytree(str(self.project), str(undone))
        self.follow_the_undo(r.stdout, undone)
        self.assertEqual(files_only(snapshot(undone)), original)

    def test_following_the_undo_text_in_a_bare_project_leaves_it_bare(self):
        original = files_only(snapshot(self.project))
        r = self.bring()
        self.assertIn("CLAUDE.md", line_after(r.stdout, "Added:"))  # nothing was there: the file is new
        self.assertNotIn("Added lines to files you already have:", r.stdout)
        undone = self.base / "undone"
        shutil.copytree(str(self.project), str(undone))
        self.follow_the_undo(r.stdout, undone)
        self.assertEqual(files_only(snapshot(undone)), original)

    def test_the_summary_counts_the_lines_names_the_markers_and_the_rules_file(self):
        self.write_own_files()
        r = self.bring()
        extended = line_after(r.stdout, "Added lines to files you already have:")
        claude = split_top_level(extended, ";")[0]
        self.assertIn("the last 4 lines of the file: one empty line, then", claude)
        for needle in ("<!-- BEGIN UNIVERSAL-HARNESS -->", "@.harness/harness-rules.md",
                       "<!-- END UNIVERSAL-HARNESS -->"):
            self.assertIn(needle, claude)
        text = (self.project / "CLAUDE.md").read_bytes()
        self.assertEqual(text, self.OWN_FILES["CLAUDE.md"].encode() + b"\n" + BLOCK)
        self.assertEqual(len(text.splitlines()) - len(self.OWN_FILES["CLAUDE.md"].splitlines()), 4)
        rules = (self.project / ".harness" / "harness-rules.md").read_bytes()
        self.assertTrue(rules.startswith(b"## Serenissima Harness, for any coding agent\n"))
        self.assertTrue(rules.endswith(b"\n---\n\n" + (ROOT / "claude.md").read_bytes()))
        self.assertIn("harness-rules.md", line_after(r.stdout, "Added:"))
        self.assertNotIn("no newline", extended)

    def test_the_preview_and_the_summary_give_one_count_per_file(self):
        names = ("CLAUDE.md", "AGENTS.md", "GEMINI.md", ".gitignore")
        for label, data in (("newline", b"mine\n"), ("no-newline", b"mine"), ("empty", b"")):
            with self.subTest(label):
                project = self.base / label
                project.mkdir()
                subprocess.run(["git", "init", "-q", str(project)], check=True)
                for name in names:
                    (project / name).write_bytes(data)
                dry = run_bring(project, "--from", ROOT, "--dry-run")
                real = run_bring(project, "--from", ROOT)
                front = r"((?:one empty line, then )?)"
                said = re.findall(r"(\S+) \((\d+) lines at the end of the file: " + front, dry.stdout)
                done = re.findall(r"(\S+) \(the last (\d+) lines of the file: " + front, real.stdout)
                self.assertEqual(sorted(n for n, _, _ in said), sorted(names), dry.stdout)
                self.assertEqual(said, done)

    def test_a_new_claude_md_is_listed_as_new_with_its_three_lines(self):
        r = self.bring("--dry-run")
        self.assertIn("CLAUDE.md (new: the three lines that load .harness/harness-rules.md)",
                      line_after(r.stdout, "It would add:"))
        r = self.bring()
        self.assertIn("CLAUDE.md (new: the three lines that load .harness/harness-rules.md)",
                      line_after(r.stdout, "Added:"))
        self.assertEqual((self.project / "CLAUDE.md").read_bytes(), BLOCK)

    def test_a_file_without_a_final_newline_is_said_so_and_the_undo_gives_it_back(self):
        own = {"CLAUDE.md": b"# Mine\nlast line without a newline",
               ".gitignore": b"node_modules/"}
        for name, data in own.items():
            (self.project / name).write_bytes(data)
        original = files_only(snapshot(self.project))
        dry = self.bring("--dry-run")
        self.assertEqual(dry.stdout.count("one newline would be added after it"), 2)
        self.assertEqual(files_only(snapshot(self.project)), original)
        r = self.bring()
        extended = line_after(r.stdout, "Added lines to files you already have:")
        self.assertEqual(extended.count("your last line had no newline at its end, so one newline was "
                                        "added after it: remove that newline too"), 2)
        self.assertEqual((self.project / "CLAUDE.md").read_bytes(), own["CLAUDE.md"] + b"\n\n" + BLOCK)
        self.assertIn("the last 4 lines of the file", extended)  # an empty line and the three lines
        undone = self.base / "undone"
        shutil.copytree(str(self.project), str(undone))
        self.follow_the_undo(r.stdout, undone)
        self.assertEqual(files_only(snapshot(undone)), original)

    def test_markers_already_in_claude_md_are_said_and_the_file_is_not_touched(self):
        mine = b"mine\n<!-- BEGIN UNIVERSAL-HARNESS -->\nold\n<!-- END UNIVERSAL-HARNESS -->\n"
        (self.project / "CLAUDE.md").write_bytes(mine)
        r = self.bring()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.project / "CLAUDE.md").read_bytes(), mine)
        self.assertIn("already has the harness markers", r.stdout)
        self.assertIn("@.harness/harness-rules.md", r.stdout)
        self.assertNotIn("CLAUDE.md (", r.stdout.split("To undo")[0].replace("CLAUDE.md (new", ""))

    # ---- AGENTS.md and GEMINI.md in the summary and in the undo ----

    def test_a_new_agents_md_is_listed_as_new_and_the_undo_gives_the_bare_project_back(self):
        original = files_only(snapshot(self.project))
        r = self.bring()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("AGENTS.md (new: the work rules for any coding agent)", line_after(r.stdout, "Added:"))
        self.assertNotIn("GEMINI.md", r.stdout)
        undone = self.base / "undone"
        shutil.copytree(str(self.project), str(undone))
        self.follow_the_undo(r.stdout, undone)
        self.assertEqual(files_only(snapshot(undone)), original)

    def test_an_existing_agents_md_is_counted_and_the_undo_gives_it_back_byte_for_byte(self):
        for own in (b"# Agents\nmine\n", b"# Agents\nno newline at the end"):
            with self.subTest(own=own):
                project = self.base / ("agents-" + str(len(own)))
                project.mkdir()
                (project / "AGENTS.md").write_bytes(own)
                original = files_only(snapshot(project))
                r = run_bring(project, "--from", ROOT)
                self.assertEqual(r.returncode, 0, r.stderr)
                extended = line_after(r.stdout, "Added lines to files you already have:")
                self.assertIn("AGENTS.md (the last 11 lines of the file", extended)
                self.assertNotIn("AGENTS.md", line_after(r.stdout, "Added:"))
                self.assertIn("the block between <!-- BEGIN UNIVERSAL-HARNESS --> and "
                              "<!-- END UNIVERSAL-HARNESS -->", extended)
                undone = self.base / ("undone-" + str(len(own)))
                shutil.copytree(str(project), str(undone))
                self.follow_the_undo(r.stdout, undone)
                self.assertEqual(files_only(snapshot(undone)), original)

    def test_a_gemini_md_is_counted_too(self):
        (self.project / "GEMINI.md").write_bytes(b"# Gemini\n")
        original = files_only(snapshot(self.project))
        r = self.bring()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("GEMINI.md (the last 4 lines of the file", line_after(r.stdout, "Added lines to files you already have:"))
        undone = self.base / "undone"
        shutil.copytree(str(self.project), str(undone))
        self.follow_the_undo(r.stdout, undone)
        self.assertEqual(files_only(snapshot(undone)), original)

    def test_markers_already_in_agents_md_are_said(self):
        mine = b"<!-- BEGIN UNIVERSAL-HARNESS -->\nold\n<!-- END UNIVERSAL-HARNESS -->\n"
        (self.project / "AGENTS.md").write_bytes(mine)
        r = self.bring()
        self.assertEqual((self.project / "AGENTS.md").read_bytes(), mine)
        self.assertIn("Your AGENTS.md already has the harness markers, so it was left as it is.", r.stdout)

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root can write a read-only file")
    def test_a_file_that_cannot_be_written_is_named_with_its_reason(self):
        agents = self.project / "AGENTS.md"
        agents.write_bytes(b"locked\n")
        os.chmod(str(agents), 0o444)
        self.addCleanup(os.chmod, str(agents), 0o644)
        r = self.bring()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(agents.read_bytes(), b"locked\n")
        self.assertIn("Could not write AGENTS.md: Permission denied. The install went on without it.", r.stdout)
        self.assertTrue((self.project / ".harness" / "bin" / "blackboard.py").is_file())

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root can write a read-only file")
    def test_a_file_that_cannot_be_written_is_not_listed_as_added_and_not_in_the_undo(self):
        (self.project / "CLAUDE.md").write_bytes(b"mine\n")
        (self.project / "AGENTS.md").write_bytes(b"locked\n")
        os.chmod(str(self.project / "AGENTS.md"), 0o444)
        self.addCleanup(os.chmod, str(self.project / "AGENTS.md"), 0o644)
        r = self.bring()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.project / "AGENTS.md").read_bytes(), b"locked\n")
        self.assertIn("Could not write AGENTS.md: Permission denied.", r.stdout)
        listed = line_after(r.stdout, "Added lines to files you already have:")
        self.assertIn("CLAUDE.md", listed)
        self.assertNotIn("AGENTS.md", listed, "nothing was added there")
        self.assertNotIn("AGENTS.md", r.stdout.split("To undo")[1].split("Files it could not")[0])

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root can write a read-only file")
    def test_a_read_only_claude_md_is_not_listed_and_the_undo_does_not_ask_to_delete_lines(self):
        (self.project / "CLAUDE.md").write_bytes(b"mine\n")
        os.chmod(str(self.project / "CLAUDE.md"), 0o444)
        self.addCleanup(os.chmod, str(self.project / "CLAUDE.md"), 0o644)
        r = self.bring()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Could not write CLAUDE.md: Permission denied.", r.stdout)
        self.assertNotIn("Added lines to files you already have:", r.stdout)
        self.assertNotIn("delete only the last lines", r.stdout)
        self.assertNotIn("CLAUDE.md", line_after(r.stdout, "Added:"))

    def test_a_link_that_leaves_the_project_is_named_and_the_file_outside_is_not_touched(self):
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        names = ("CLAUDE.md", "AGENTS.md", "GEMINI.md", ".gitignore")
        outside = self.base / "outside"
        outside.mkdir()
        for name in names:
            (outside / name).write_bytes(b"shared by all my projects\n")
            os.symlink(str(outside / name), str(self.project / name))
        r = self.bring()
        self.assertEqual(r.returncode, 0, r.stderr)
        for name in names:
            with self.subTest(name=name):
                self.assertEqual((outside / name).read_bytes(), b"shared by all my projects\n")
                said = line_after(r.stdout, "Your {} is a link that leaves the project,".format(name))
                self.assertIn("so it is left alone.", said)
                self.assertIn("locks, logs" if name == ".gitignore" else
                              "tell it to read .harness/harness-rules.md first", said)
        self.assertNotIn("Added lines to files you already have:", r.stdout)
        self.assertTrue((self.project / ".harness" / "harness-rules.md").is_file(), "the file the line names")

    def test_a_harness_folder_without_the_board_tool_says_to_rename_it(self):
        (self.project / ".harness").mkdir()
        (self.project / ".harness" / "notes.txt").write_text("mine\n", encoding="utf-8")
        before = snapshot(self.project)
        r = self.bring()
        self.assertEqual(r.returncode, 1)
        self.assertIn(str(self.project / ".harness"), r.stderr)
        self.assertIn("Rename", r.stderr)
        self.assertIn("run again", r.stderr)
        self.assertNotIn("--force", r.stderr + r.stdout)
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(snapshot(self.project), before)

    # ---- the temporary clone of the last resort ----

    def git_origin(self, name="origin", migrate_body=None):
        origin = self.stub_checkout(self.base / name)
        if migrate_body is not None:
            (origin / ".harness" / "bin" / "migrate_project.py").write_text(migrate_body, encoding="utf-8")
        for cmd in (["init", "-q"], ["add", "."],
                    ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "x"]):
            subprocess.run(["git", "-C", str(origin), *cmd], check=True, capture_output=True)
        return origin

    def temp_env(self, **extra):
        tmp = self.base / "tmp"
        tmp.mkdir(exist_ok=True)
        return tmp, dict(os.environ, TMPDIR=str(tmp), **extra)

    def own_temp_folders(self, tmp):
        return sorted(p.name for p in tmp.glob("serenissima-harness-*"))

    def test_the_temporary_clone_is_removed_when_the_run_ends(self):
        origin = self.git_origin()
        script = self.lonely_script()
        tmp, env = self.temp_env(BRING_HARNESS_URL=str(origin))
        elsewhere = tmp / "serenissima-harness-not-mine"  # same prefix, made by someone else
        elsewhere.mkdir()
        (elsewhere / "keep.txt").write_text("keep\n", encoding="utf-8")
        (tmp / "other-folder").mkdir()
        for flags in (("--dry-run",), ()):
            r = run_bring(self.project, *flags, script=script, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("STUB-MARK.md", r.stdout)
            self.assertEqual(self.own_temp_folders(tmp), ["serenissima-harness-not-mine"])
        self.assertEqual((elsewhere / "keep.txt").read_text(encoding="utf-8"), "keep\n")
        self.assertTrue((tmp / "other-folder").is_dir())

    def test_the_temporary_clone_is_removed_after_an_error_too(self):
        failing = "import sys\nsys.stderr.write('stub migration refuses\\n')\nsys.exit(1)\n"
        origin = self.git_origin("origin-failing", migrate_body=failing)
        script = self.lonely_script()
        tmp, env = self.temp_env(BRING_HARNESS_URL=str(origin))
        r = run_bring(self.project, script=script, env=env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("stub migration refuses", r.stderr)
        self.assertEqual(self.own_temp_folders(tmp), [])
        # and when the clone itself fails
        tmp2, env2 = self.temp_env(BRING_HARNESS_URL=str(self.base / "no-such-repository"))
        r2 = run_bring(self.project, script=script, env=env2)
        self.assertEqual(r2.returncode, 1)
        self.assertIn("Could not fetch the harness", r2.stderr)
        self.assertEqual(self.own_temp_folders(tmp2), [])

    def test_remove_temp_only_removes_a_folder_named_like_its_own(self):
        mod = load_module(BRING)
        mine = self.base / (mod.TEMP_PREFIX + "abc")
        yours = self.base / "your-folder"
        for folder in (mine, yours):
            folder.mkdir()
            (folder / "f.txt").write_text("x\n", encoding="utf-8")
        mod.remove_temp([mine, yours, self.base / "missing"])
        self.assertFalse(mine.exists())
        self.assertTrue((yours / "f.txt").is_file())

    def lonely_script(self):
        """A copy of the script with no checkout above it and no marketplace clone."""
        folder = self.base / "lonely" / "plugin" / "scripts"
        folder.mkdir(parents=True)
        dest = folder / "bring_harness.py"
        shutil.copy2(BRING, dest)
        return dest

    def test_a_missing_git_is_a_clear_error_and_nothing_is_written(self):
        script = self.lonely_script()
        empty = self.base / "empty-path"
        empty.mkdir()
        before = snapshot(self.project)
        r = run_bring(self.project, script=script, env={"PATH": str(empty)})
        self.assertEqual(r.returncode, 1)
        self.assertIn("git is not installed", r.stderr)
        self.assertIn("--from", r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(snapshot(self.project), before)

    def test_no_network_is_a_clear_error(self):
        script = self.lonely_script()
        env = dict(os.environ, BRING_HARNESS_URL=str(self.base / "no-such-repository"))
        r = run_bring(self.project, script=script, env=env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("Could not fetch the harness", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_a_failed_clone_prints_the_fatal_line_of_git_and_keeps_the_advice(self):
        fake = self.base / "fakegit"
        fake.mkdir()
        git = fake / "git"
        git.write_text("#!/bin/sh\n"
                       "echo 'Cloning into somewhere...' >&2\n"
                       "echo 'fatal: unable to access the repository: could not resolve host' >&2\n"
                       "echo 'hint: this last line is only a hint' >&2\n"
                       "exit 128\n", encoding="utf-8")
        git.chmod(0o755)
        script = self.lonely_script()
        before = snapshot(self.project)
        r = run_bring(self.project, script=script,
                      env=dict(os.environ, PATH=str(fake) + os.pathsep + os.environ["PATH"]))
        self.assertEqual(r.returncode, 1)
        self.assertIn("Could not fetch the harness (fatal: unable to access the repository: could not "
                      "resolve host).", r.stderr)
        self.assertNotIn("only a hint", r.stderr)
        self.assertIn("Check the network, or clone", r.stderr)
        self.assertIn("--from <that folder>", r.stderr)
        self.assertEqual(snapshot(self.project), before)

    def test_git_reason_takes_the_first_fatal_line_else_the_first_line(self):
        mod = load_module(BRING)
        self.assertEqual(mod.git_reason("warning: a\nfatal: b\nfatal: c\nhint: d\n"), "fatal: b")
        self.assertEqual(mod.git_reason("error: first\nhint: last\n"), "error: first")
        self.assertEqual(mod.git_reason(""), "git clone failed")

    def test_a_clone_of_a_missing_repository_says_why_in_gits_own_words(self):
        script = self.lonely_script()
        env = dict(os.environ, BRING_HARNESS_URL=str(self.base / "no-such-repository"))
        r = run_bring(self.project, script=script, env=env)
        self.assertEqual(r.returncode, 1)
        self.assertRegex(r.stderr, r"Could not fetch the harness \(fatal: ")

    def stub_checkout(self, folder):
        """A tiny stand-in for a harness checkout: its migrate script only reports."""
        bin_dir = Path(folder) / ".harness" / "bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / "migrate_project.py").write_text(
            "import sys\n"
            "target = sys.argv[1]\n"
            "print('  [COPY       ] src -> ' + target + '/STUB-MARK.md')\n", encoding="utf-8")
        return Path(folder)

    def test_the_marketplace_clone_is_found_from_the_cache_layout(self):
        plugins_root = self.base / "plugins-root"
        script_dir = plugins_root / "cache" / "mkt" / "pl" / "6.0.0" / "scripts"
        script_dir.mkdir(parents=True)
        script = script_dir / "bring_harness.py"
        shutil.copy2(BRING, script)
        mod = load_module(script)
        # no clone yet: the lookup does not invent one
        self.assertEqual(mod.marketplace_clone(script), plugins_root.resolve() / "marketplaces" / "mkt")
        self.assertFalse(mod.is_checkout(mod.marketplace_clone(script)))
        clone = self.stub_checkout(plugins_root / "marketplaces" / "mkt")
        found, where = mod.find_checkout(None, script)
        self.assertEqual(found, clone.resolve())
        self.assertIn("marketplace clone", where)
        r = run_bring(self.project, "--dry-run", script=script)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STUB-MARK.md", r.stdout)

    def test_the_clone_above_the_plugin_comes_before_the_marketplace_clone(self):
        checkout = self.stub_checkout(self.base / "clone")
        script_dir = checkout / "plugins" / "p" / "scripts"
        script_dir.mkdir(parents=True)
        script = script_dir / "bring_harness.py"
        shutil.copy2(BRING, script)
        found, where = load_module(script).find_checkout(None, script)
        self.assertEqual(found, checkout.resolve())
        self.assertIn("loaded from", where)

    def test_from_comes_before_everything(self):
        mine = self.stub_checkout(self.base / "mine")
        found, where = load_module(BRING).find_checkout(str(mine), BRING)
        self.assertEqual(found, mine.resolve())
        self.assertEqual(where, "--from")

    def test_the_last_resort_is_a_shallow_clone_into_a_new_temporary_folder(self):
        origin = self.stub_checkout(self.base / "origin")
        for cmd in (["init", "-q"], ["add", "."],
                    ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "x"]):
            subprocess.run(["git", "-C", str(origin), *cmd], check=True, capture_output=True)
        script = self.lonely_script()
        tmp, env = self.temp_env(BRING_HARNESS_URL=str(origin))
        r = run_bring(self.project, "--dry-run", script=script, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STUB-MARK.md", r.stdout)
        self.assertEqual(self.own_temp_folders(tmp), [])


if __name__ == "__main__":
    unittest.main()
