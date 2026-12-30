"""Tests for flow_runner.py (design T-484 sections 3, 4 and 8).

Every test runs in a throwaway root with copied harness tools and an empty board.
HARNESS_CLAUDE_BIN points at a fake CLI that acts on the throwaway board through
blackboard.py, the way a real agent would, and prints a scripted final result. No test
calls a model or touches the live board.
"""
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
BIN_DIR = ROOT / ".harness" / "bin"
sys.path.insert(0, str(BIN_DIR))
import flow_runner as fr  # noqa: E402
import operator_desk as od  # noqa: E402

FAKE_CLI = textwrap.dedent('''\
    import json, os, subprocess, sys
    prompt = sys.stdin.read()
    agent = os.environ["CLAUDE_HARNESS_AGENT_ID"]
    calls = os.environ["FAKE_CALLS"]
    with open(calls, "a") as f:
        f.write(json.dumps({"agent": agent, "argv": sys.argv[1:], "prompt": prompt}) + "\\n")
    with open(calls) as f:
        n = sum(1 for line in f if json.loads(line)["agent"] == agent)
    plan = json.load(open(os.environ["FAKE_PLAN"])).get(agent, [])
    act, task = plan[min(n, len(plan)) - 1] if plan else ("nothing", "")
    bb = [sys.executable, ".harness/bin/blackboard.py"]
    def run(*a):
        subprocess.run(bb + list(a) + ["--agent", agent], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if act == "produce":
        run("claim", task)
        run("handoff", task, "--to-role", "verifier", "--note", "built it")
    elif act == "approve":
        run("update", task, "--status", "done", "--note", "checked")
    elif act == "reject":
        run("update", task, "--status", "open", "--note", "REJECTED: not yet")
    elif act == "crash":
        sys.stderr.write("the fake fell over\\n")
        sys.exit(1)
    elif act == "hang":  # a child keeps stdout open long after any timeout
        kid = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        if os.environ.get("FAKE_CHILD"):
            open(os.environ["FAKE_CHILD"], "w").write(str(kid.pid))
            open(os.environ["FAKE_CHILD"] + ".cli", "w").write(str(os.getpid()))
        import time; time.sleep(30)
    elif act == "detach":  # a child leaves the process group and keeps stdout open
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(6)"],
                         start_new_session=True)
        import time; time.sleep(6)
    # "lie_<act>" does nothing on the board but reports exactly what "<act>" reports.
    shown = act[4:] if act.startswith("lie_") else act
    print("working...")
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                      "duration_ms": 12, "num_turns": 3, "result": "did " + shown}))
''')

FAKE_SUITE = 'print("collecting")\nprint("7 passed, 1 skipped in 0.42s")\n'


def recipe(**over):
    r = {
        "name": "demo",
        "description": "a demo flow",
        "tests": "changed",
        "gate": True,
        "defaults": {"model": "sonnet", "effort": "high", "rounds": 2},
        "tracks": [{"task": "T-901", "verify_task": "T-902", "producer": "worker-a",
                    "verifier": "verifier-a", "title": "build the thing",
                    "brief": "Build the thing and test it."}],
    }
    r.update(over)
    return r


class Fixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = pathlib.Path(self._tmp.name)
        self.root = self.base / "repo"
        h = self.root / ".harness"
        h.mkdir(parents=True)
        shutil.copytree(str(BIN_DIR), str(h / "bin"),
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (h / "bin" / "fast_tests.py").write_text(FAKE_SUITE)
        for d in ("tasks", "locks", "logs", "flows"):
            (h / d).mkdir()
        (h / "blackboard.json").write_text(json.dumps(
            {"schema_version": "0.1.0", "generation": 1, "tasks": {}, "announcements": []}))
        (h / "state.json").write_text(json.dumps({"limits": {}}))
        self.cli = self.base / "fake_claude.py"
        self.cli.write_text(FAKE_CLI)
        self.cli.chmod(0o755)
        wrapper = self.base / "fake_claude"
        wrapper.write_text("#!/bin/sh\nexec {} {} \"$@\"\n".format(sys.executable, self.cli))
        wrapper.chmod(0o755)
        self.calls = self.base / "calls.jsonl"
        self.plan = self.base / "plan.json"
        env = {"HARNESS_CLAUDE_BIN": str(wrapper), "FAKE_CALLS": str(self.calls),
               "FAKE_PLAN": str(self.plan)}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("CLAUDE_HARNESS_AGENT_ID", None)

    def set_plan(self, plan):
        self.plan.write_text(json.dumps(plan))

    def write_recipe(self, r):
        (self.root / ".harness" / "flows" / (r["name"] + ".json")).write_text(json.dumps(r))

    def board(self):
        return json.loads((self.root / ".harness" / "blackboard.json").read_text())["tasks"]

    def call_log(self, explainer=False):
        """The CLI calls, without the gate's explanation unless asked for."""
        if not self.calls.exists():
            return []
        calls = [json.loads(l) for l in self.calls.read_text().splitlines()]
        return [c for c in calls if explainer or c["agent"] != fr.EXPLAINER]

    def events(self):
        p = self.root / ".harness" / "logs" / "events.jsonl"
        return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []


class TestValidate(Fixture):
    def problems(self, r):
        return fr.validate(self.root, r, r.get("name"))

    def test_the_shipped_example_validates_in_a_throwaway_root(self):
        r = json.loads((ROOT / ".harness" / "flows" / "example-wave.json").read_text())
        self.assertEqual(self.problems(r), [])

    def test_a_good_recipe_has_no_problems(self):
        self.assertEqual(self.problems(recipe()), [])

    def assertRefused(self, r, fragment):
        probs = self.problems(r)
        self.assertTrue(any(fragment in p for p in probs), probs)

    def test_unknown_keys_are_refused(self):
        self.assertRefused(recipe(colour="red"), "unknown keys: colour")
        r = recipe()
        r["tracks"][0]["shell"] = "rm"
        self.assertRefused(r, "unknown keys: shell")

    def test_a_task_not_on_the_board_needs_a_title(self):
        r = recipe()
        del r["tracks"][0]["title"]
        self.assertRefused(r, "T-901 is not on the board")

    def test_the_producer_cannot_be_its_own_verifier(self):
        r = recipe()
        r["tracks"][0]["verifier"] = "worker-a"
        self.assertRefused(r, "cannot be its own verifier")

    def test_rounds_outside_one_to_three(self):
        for bad in (0, 4, "2", True):
            r = recipe()
            r["tracks"][0]["rounds"] = bad
            self.assertRefused(r, "rounds must be 1, 2 or 3")

    def test_skip_permission_flags_are_denied(self):
        for flags in (["--dangerously-skip-permissions"],
                      ["--allow-dangerously-skip-permissions"],
                      ["--permission-mode", "bypassPermissions"],
                      ["--permission-mode", "acceptEdits", "--dangerously-skip-permissions"]):
            r = recipe(defaults={"permissions": flags})
            probs = self.problems(r)
            self.assertTrue(probs, flags)

    def test_unknown_permission_flags_are_refused(self):
        self.assertRefused(recipe(defaults={"permissions": ["--add-dir", "/"]}),
                           "not an allowed permission flag")

    def test_reserved_and_shared_names(self):
        r = recipe()
        r["tracks"][0]["producer"] = "operator"
        self.assertRefused(r, "reserved name")
        r = recipe()
        r["tracks"].append({"task": "T-903", "verify_task": "T-904", "producer": "worker-a",
                            "verifier": "verifier-b", "title": "t", "brief": "b"})
        self.assertRefused(r, "already works another track")

    def test_a_leak_in_the_brief_is_refused(self):
        r = recipe()
        r["tracks"][0]["brief"] = "see /Us" + "ers/jdoe/notes.txt"
        self.assertRefused(r, "leak")

    def test_name_must_match_the_file(self):
        self.assertTrue(any("does not match the file name" in p for p in
                            fr.validate(self.root, recipe(name="other"), "demo")))
        self.assertEqual(fr.validate(self.root, recipe(name="other"), "other"), [])

    def test_save_refuses_an_invalid_recipe_and_writes_a_valid_one(self):
        with self.assertRaises(fr.Refused):
            fr.save_recipe(self.root, "demo", recipe(tests="all"))
        self.assertFalse((self.root / ".harness" / "flows" / "demo.json").exists())
        fr.save_recipe(self.root, "demo", recipe())
        self.assertEqual(fr.load_recipe(self.root, "demo")["name"], "demo")

    def test_flow_names_cannot_climb_out(self):
        with self.assertRaises(fr.Refused):
            fr.recipe_path(self.root, "../evil")


class TestEnqueue(Fixture):
    def test_enqueue_creates_the_tasks_and_starts_nothing(self):
        self.write_recipe(recipe())
        run = fr.launch(self.root, "demo", "enqueue")
        self.assertEqual(run["status"], "enqueued")
        self.assertEqual(sorted(run["created_tasks"]), ["T-901", "T-902"])
        tasks = self.board()
        self.assertEqual(tasks["T-902"]["depends_on"], ["T-901"])
        self.assertEqual(tasks["T-901"]["epic"], "flow:demo")
        self.assertEqual(self.call_log(), [])
        again = fr.launch(self.root, "demo", "enqueue")
        self.assertEqual(again["created_tasks"], [])
        self.assertNotEqual(again["id"], run["id"])
        self.assertEqual(len(fr.list_runs(self.root)), 2)

    def test_an_invalid_recipe_launches_nothing(self):
        r = recipe()
        r["tracks"][0]["verifier"] = "worker-a"
        self.write_recipe(r)
        with self.assertRaises(fr.Refused):
            fr.launch(self.root, "demo", "agents", foreground=True)
        self.assertEqual(self.board(), {})
        self.assertFalse((self.root / ".harness" / "runs").exists())


class TestAgents(Fixture):
    def test_produce_verify_done_then_the_gate_waits(self):
        self.write_recipe(recipe())
        self.set_plan({"worker-a": [["produce", "T-901"]],
                       "verifier-a": [["approve", "T-901"]]})
        run = fr.launch(self.root, "demo", "agents", foreground=True)
        self.assertEqual(run["status"], "awaiting_operator")
        self.assertEqual([(s["role"], s["verdict"]) for s in run["steps"]],
                         [("producer", "review"), ("verifier", "done")])
        self.assertEqual(run["tracks"][0]["status"], "done")
        self.assertEqual(run["gate"]["status"], "pending")
        self.assertEqual(run["gate"]["suite"]["counts"], {"passed": 7, "skipped": 1})
        self.assertEqual(self.board()["T-901"]["status"], "done")
        calls = self.call_log()
        self.assertEqual([c["agent"] for c in calls], ["worker-a", "verifier-a"])
        for c in calls:
            self.assertIn("-p", c["argv"])
            self.assertEqual(c["argv"][c["argv"].index("--output-format") + 1], "json")
            self.assertNotIn("--dangerously-skip-permissions", c["argv"])
            self.assertNotIn("bypassPermissions", c["argv"])
            self.assertIn("never the full suite", c["prompt"])
        self.assertIn("T-901", calls[0]["prompt"])
        self.assertIn("Build the thing", calls[0]["prompt"])
        result = json.loads((self.root / ".harness" / "runs" / run["id"] /
                             run["steps"][0]["result_file"]).read_text())
        self.assertEqual(result["result"], "did produce")
        self.assertNotIn("working...", json.dumps(result))

    def test_a_sent_back_task_gets_a_second_round(self):
        self.write_recipe(recipe())
        self.set_plan({"worker-a": [["produce", "T-901"], ["produce", "T-901"]],
                       "verifier-a": [["reject", "T-901"], ["approve", "T-901"]]})
        run = fr.launch(self.root, "demo", "agents", foreground=True)
        self.assertEqual([(s["role"], s["round"], s["verdict"]) for s in run["steps"]],
                         [("producer", 1, "review"), ("verifier", 1, "open"),
                          ("producer", 2, "review"), ("verifier", 2, "done")])
        self.assertEqual(run["tracks"][0]["status"], "done")

    def test_the_verifier_hands_off_its_own_task_only_after_an_approval(self):
        """T-523: a verifier that returned T must not hand off its own task, which may
        depend on T. The round still proceeds: run_track reads 'open' as sent back."""
        track = recipe()["tracks"][0]
        text = fr.build_prompt(recipe(), track, "verifier")
        step = [l for l in text.splitlines() if l.startswith("5. ")][0]
        self.assertIn("Only after an approval", step)
        self.assertIn("After a return", step)
        self.assertIn("add a note to " + track["verify_task"], step)
        self.assertIn("do not hand it off", step)

    def test_rounds_run_out(self):
        r = recipe()
        r["tracks"][0]["rounds"] = 1
        self.write_recipe(r)
        self.set_plan({"worker-a": [["produce", "T-901"]],
                       "verifier-a": [["reject", "T-901"]]})
        run = fr.launch(self.root, "demo", "agents", foreground=True)
        self.assertEqual(len(run["steps"]), 2)
        self.assertEqual(run["tracks"][0]["status"], "sent back")

    def test_the_verdict_comes_from_the_board_not_the_text(self):
        self.write_recipe(recipe(gate=False))
        self.set_plan({"worker-a": [["nothing", ""]]})
        run = fr.launch(self.root, "demo", "agents", foreground=True)
        self.assertEqual(len(run["steps"]), 1)
        self.assertTrue(run["tracks"][0]["status"].startswith("failed"))
        self.assertEqual(run["status"], "failed")

    def test_a_verifier_that_reports_approval_without_acting_is_not_done(self):
        r = recipe(gate=False)
        r["tracks"][0]["rounds"] = 1
        self.write_recipe(r)
        self.set_plan({"worker-a": [["produce", "T-901"]],
                       "verifier-a": [["lie_approve", "T-901"]]})
        run = fr.launch(self.root, "demo", "agents", foreground=True)
        said = json.loads((self.root / ".harness" / "runs" / run["id"] /
                           run["steps"][1]["result_file"]).read_text())["result"]
        self.assertEqual(said, "did approve")  # the text claims what an approval claims
        self.assertEqual([(s["role"], s["verdict"]) for s in run["steps"]],
                         [("producer", "review"), ("verifier", "review")])
        self.assertTrue(run["tracks"][0]["status"].startswith("failed"), run["tracks"])
        self.assertEqual(run["status"], "failed")
        self.assertEqual(self.board()["T-901"]["status"], "review")

    def test_a_producer_that_reports_work_without_acting_fails(self):
        self.write_recipe(recipe(gate=False))
        self.set_plan({"worker-a": [["lie_produce", "T-901"]],
                       "verifier-a": [["approve", "T-901"]]})
        run = fr.launch(self.root, "demo", "agents", foreground=True)
        self.assertEqual([(s["role"], s["verdict"]) for s in run["steps"]],
                         [("producer", "open")])
        self.assertTrue(run["tracks"][0]["status"].startswith("failed"))
        self.assertEqual([c["agent"] for c in self.call_log()], ["worker-a"])

    def test_a_crashing_agent_marks_its_step_error(self):
        self.write_recipe(recipe(gate=False))
        self.set_plan({"worker-a": [["crash", ""]]})
        run = fr.launch(self.root, "demo", "agents", foreground=True)
        self.assertEqual(run["steps"][0]["status"], "error")
        kept = json.loads((self.root / ".harness" / "runs" / run["id"] /
                           run["steps"][0]["result_file"]).read_text())
        self.assertIn("fell over", kept["stderr_tail"])

    def test_without_a_gate_a_clean_run_finishes(self):
        self.write_recipe(recipe(gate=False))
        self.set_plan({"worker-a": [["produce", "T-901"]],
                       "verifier-a": [["approve", "T-901"]]})
        run = fr.launch(self.root, "demo", "agents", foreground=True)
        self.assertEqual(run["status"], "finished")
        self.assertEqual(run["gate"]["status"], "none")

    def test_verify_first_starts_with_the_verifier(self):
        self.write_recipe(recipe())
        fr.launch(self.root, "demo", "enqueue")
        subprocess.run([sys.executable, ".harness/bin/blackboard.py", "claim", "T-901",
                        "--agent", "worker-a"], cwd=str(self.root), check=True,
                       stdout=subprocess.DEVNULL)
        subprocess.run([sys.executable, ".harness/bin/blackboard.py", "handoff", "T-901",
                        "--to-role", "verifier", "--agent", "worker-a", "--note", "x"],
                       cwd=str(self.root), check=True, stdout=subprocess.DEVNULL)
        r = recipe()
        r["tracks"][0]["verify_first"] = True
        self.write_recipe(r)
        self.set_plan({"verifier-a": [["approve", "T-901"]]})
        run = fr.launch(self.root, "demo", "agents", foreground=True)
        self.assertEqual([s["role"] for s in run["steps"]], ["verifier"])
        self.assertEqual(run["tracks"][0]["status"], "done")

    def test_no_session_holder_is_registered(self):
        self.write_recipe(recipe(gate=False))
        self.set_plan({"worker-a": [["produce", "T-901"]],
                       "verifier-a": [["approve", "T-901"]]})
        fr.launch(self.root, "demo", "agents", foreground=True)
        self.assertFalse((self.root / ".harness" / "session_holders.json").exists())
        kinds = [e["event"] for e in self.events()]
        self.assertIn("flow_step_started", kinds)
        self.assertIn("flow_step_ended", kinds)

    def test_two_tracks_run_side_by_side(self):
        r = recipe(gate=False)
        r["tracks"].append({"task": "T-903", "verify_task": "T-904", "producer": "worker-b",
                            "verifier": "verifier-b", "title": "other", "brief": "Other."})
        self.write_recipe(r)
        self.set_plan({"worker-a": [["produce", "T-901"]], "verifier-a": [["approve", "T-901"]],
                       "worker-b": [["produce", "T-903"]], "verifier-b": [["approve", "T-903"]]})
        run = fr.launch(self.root, "demo", "agents", foreground=True)
        self.assertEqual([t["status"] for t in run["tracks"]], ["done", "done"])
        self.assertEqual(len(run["steps"]), 4)


def _proc_state(pid):
    """Process state letter, or None when the process is gone. Needs no ps on Linux."""
    try:
        with open("/proc/%d/stat" % pid, "rb") as fh:
            raw = fh.read().decode("ascii", "replace")
        return raw[raw.rindex(")") + 1:].split()[0]  # the state follows the LAST ")"
    except FileNotFoundError:
        if os.path.isdir("/proc/self"):
            return None  # procfs is mounted and the pid is not in it
    except (OSError, ValueError, IndexError):
        pass
    try:
        out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True,
                             text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "?"  # cannot tell: count it as alive
    return out[:1] or None


def pid_gone(pid):
    """True when the process is dead. A zombie (exited, not reaped) counts as dead."""
    try:
        os.kill(pid, 0)
    except OSError:
        return True
    return _proc_state(pid) in (None, "Z", "X")

def pid_dead(pid, wait=3.0):
    """True once the process is dead; a zombie counts as dead, since nothing may reap it."""
    end = time.monotonic() + wait
    while True:
        if pid_gone(pid):
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.05)


class TestPidDead(unittest.TestCase):
    def test_a_zombie_is_dead_and_a_sleeping_child_is_alive(self):
        zombie = subprocess.Popen(["true"])  # exits at once and is not waited for
        live = subprocess.Popen(["sleep", "30"])
        self.addCleanup(live.wait)
        self.addCleanup(live.kill)
        self.addCleanup(zombie.wait)
        end = time.monotonic() + 5
        while _proc_state(zombie.pid) != "Z" and time.monotonic() < end:
            time.sleep(0.02)
        os.kill(zombie.pid, 0)  # the old check: succeeds, so it would say alive
        self.assertTrue(pid_dead(zombie.pid, 0))
        self.assertFalse(pid_dead(live.pid, 0))


class TestSessionGroups(Fixture):
    def setUp(self):
        super().setUp()
        self.child = self.base / "child.pid"
        patcher = mock.patch.dict(os.environ, {"FAKE_CHILD": str(self.child)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def kid(self, wait=10):
        end = time.monotonic() + wait
        while time.monotonic() < end:
            if self.child.exists() and self.child.read_text().strip():
                return int(self.child.read_text())
            time.sleep(0.05)
        self.fail("the fake CLI never started its child")

    def test_call_cli_is_cut_at_its_bound_and_its_child_dies(self):
        self.set_plan({"worker-a": [["hang", ""]]})
        r = recipe(defaults={"model": "sonnet", "effort": "high", "rounds": 2, "timeout": 1})
        track = r["tracks"][0]
        t0 = time.monotonic()
        seconds, state, keep = fr._call_cli(self.root, "run-x", r, track, "worker-a",
                                            fr.claude_argv(r, track), "go", "out.json")
        self.assertLess(time.monotonic() - t0, 6)
        self.assertEqual(state, "timeout")
        self.assertTrue(pid_dead(self.kid()))

    def test_call_cli_keeps_the_stderr_tail_of_a_crash(self):
        self.set_plan({"worker-a": [["crash", ""]]})
        r = recipe()
        track = r["tracks"][0]
        _, state, keep = fr._call_cli(self.root, "run-x", r, track, "worker-a",
                                      fr.claude_argv(r, track), "go", "out.json")
        self.assertEqual((state, keep["exit"]), ("error", 1))
        self.assertIn("fell over", keep["stderr_tail"])

    def test_stop_ends_an_in_flight_session_and_its_child(self):
        self.write_recipe(recipe())
        self.set_plan({"worker-a": [["hang", ""]]})
        run = fr.launch(self.root, "demo", "agents")
        pid = run["pid"]

        def reap():
            try:
                os.killpg(pid, signal.SIGKILL)
            except OSError:
                pass
        self.addCleanup(reap)
        kid = self.kid()
        self.addCleanup(lambda: pid_dead(kid, 0) or os.kill(kid, signal.SIGKILL))
        self.assertTrue(fr.stop(self.root, run["id"])["signalled"])
        self.assertTrue(pid_dead(kid), "the session's child survived stop")
        cli_file = pathlib.Path(str(self.child) + ".cli")
        self.assertTrue(cli_file.exists(), "the fake CLI never recorded its pid")
        cli = int(cli_file.read_text())
        self.addCleanup(lambda: pid_dead(cli, 0) or os.kill(cli, signal.SIGKILL))
        self.assertTrue(pid_dead(cli), "the CLI process itself survived stop")
        end = time.monotonic() + 3  # the driver is our child: reap it so no zombie lingers
        while time.monotonic() < end:
            try:
                if os.waitpid(pid, os.WNOHANG) != (0, 0):
                    break
            except ChildProcessError:  # subprocess already reaped the driver
                break
            time.sleep(0.05)
        self.assertTrue(pid_dead(pid, 0), "the driver survived stop")


class TestDriverIsRecognised(unittest.TestCase):
    """stop() signals only a process it recognises as its own driver. A cut command line, or a
    machine without ps, must not hide it: the run would be marked stopped and its agents live on."""

    LINE = "/usr/bin/python3 " + "/a/long/path" * 12 + "/flow_runner.py --root demo-root _drive demo-1"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = pathlib.Path(self._tmp.name)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        for patcher in (mock.patch.object(fr, "PROC_DIR", str(self.base / "proc")),
                        mock.patch.dict(os.environ, {"PATH": str(self.bin)})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def fake_proc(self, argv):
        d = self.base / "proc" / str(os.getpid())
        d.mkdir(parents=True)
        (d / "cmdline").write_bytes(b"".join(a + b"\0" for a in argv))

    @unittest.skipIf(os.name == "nt", "the fake ps is a shell script")
    def test_a_ps_that_cuts_at_80_columns_does_not_hide_the_driver(self):
        ps = self.bin / "ps"
        ps.write_text('#!/bin/sh\nline="{}"\ncase " $* " in\n*" -ww "*) printf "%s\\n" "$line" ;;\n'
                      '*) printf "%.80s\\n" "$line" ;;\nesac\n'.format(self.LINE))
        ps.chmod(0o755)
        self.assertEqual(fr._command_line(os.getpid()).strip(), self.LINE)
        self.assertTrue(fr._is_our_driver(os.getpid()))

    def test_proc_is_enough_on_a_machine_without_ps(self):
        self.fake_proc(self.LINE.encode().split() + [b"\xff not UTF-8"])
        self.assertTrue(fr._is_our_driver(os.getpid()))

    def test_another_program_and_a_line_that_cannot_be_read_are_not_ours(self):
        self.assertFalse(fr._is_our_driver(os.getpid()))  # no /proc entry and no ps
        self.fake_proc([b"/usr/bin/python3", b"server.py"])
        self.assertFalse(fr._is_our_driver(os.getpid()))
        self.assertFalse(fr._is_our_driver(None))


class TestGateAndStop(Fixture):
    def test_the_gate_names_the_tests_that_failed(self):
        (self.root / ".harness" / "bin" / "fast_tests.py").write_text(
            'print("FAILED .harness/tests/test_x.py::A::test_b - AssertionError")\n'
            'print("FAILED BATCH .harness/tests/test_x.py (exit 1)")\n'
            'print("1 failed, 7 passed in 0.42s")\nraise SystemExit(1)\n')
        suite = fr.run_suite(self.root)
        self.assertEqual(suite["counts"], {"failed": 1, "passed": 7})
        self.assertEqual(suite["failures"], [
            "FAILED .harness/tests/test_x.py::A::test_b - AssertionError",
            "FAILED BATCH .harness/tests/test_x.py (exit 1)"])

    def test_a_clean_gate_names_no_failures(self):
        self.assertEqual(fr.run_suite(self.root)["failures"], [])

    def waiting_run(self):
        self.write_recipe(recipe())
        self.set_plan({"worker-a": [["produce", "T-901"]],
                       "verifier-a": [["approve", "T-901"]]})
        return fr.launch(self.root, "demo", "agents", foreground=True)

    def test_approve_once(self):
        run = self.waiting_run()
        out = fr.gate(self.root, run["id"], "approve", note="looks right")
        self.assertEqual(out["status"], "approved")
        self.assertEqual(out["gate"]["suite"]["counts"]["passed"], 7)
        with self.assertRaises(od.Refused):
            fr.gate(self.root, run["id"], "reject")

    def test_the_cli_gate_rejects(self):
        run = self.waiting_run()
        rc = fr.main(["--root", str(self.root), "gate", run["id"], "--reject",
                      "--note", "suite is red"])
        self.assertEqual(rc, 0)
        self.assertEqual(fr.read_run(self.root, run["id"])["status"], "rejected")

    def test_stop_marks_a_running_run_and_refuses_a_finished_one(self):
        run = self.waiting_run()
        with self.assertRaises(fr.Refused):
            fr.stop(self.root, run["id"])

        def as_running(r):
            r["status"] = "running"
            r["pid"] = None
            r["steps"].append({"track": "T-901", "role": "producer", "status": "running"})
        fr.update_run(self.root, run["id"], as_running)
        out = fr.stop(self.root, run["id"])
        self.assertEqual(out["status"], "stopped")
        self.assertEqual(out["steps"][-1]["status"], "stopped")
        self.assertFalse(out["signalled"])

    def test_bad_run_ids_are_refused(self):
        for bad in ("../x", "", ".."):
            with self.assertRaises(od.Refused):
                fr.read_run(self.root, bad)


class TestExplanation(Fixture):
    """At its gate a run is explained in plain words by a read-only session."""

    def gated_run(self):
        self.write_recipe(recipe())
        self.set_plan({"worker-a": [["produce", "T-901"]], "verifier-a": [["approve", "T-901"]],
                       fr.EXPLAINER: [["explain", ""]]})
        return fr.launch(self.root, "demo", "agents", foreground=True, lang="es")

    def test_the_gate_carries_an_explanation_written_read_only(self):
        run = self.gated_run()
        self.assertEqual(run["status"], "awaiting_operator")
        exp = run["gate"]["explanation"]
        self.assertEqual((exp["state"], exp["text"], exp["lang"]), ("ended", "did explain", "es"))
        call = self.call_log(explainer=True)[-1]
        self.assertEqual(call["agent"], fr.EXPLAINER)
        argv = call["argv"]
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "plan")
        i = argv.index("--disallowedTools")
        self.assertEqual(argv[i + 1:i + 5], ["Edit", "Write", "NotebookEdit", "Bash"])
        self.assertNotIn("acceptEdits", argv)
        prompt = call["prompt"]
        self.assertIn("in Spanish", prompt)
        self.assertIn("Build the thing and test it.", prompt)  # the brief
        self.assertIn("did produce", prompt)                   # the producer's result
        self.assertIn("did approve", prompt)                   # the verifier's result
        self.assertIn("flow_wave_explained", [e["event"] for e in self.events()])

    def test_a_failed_explanation_leaves_the_gate_as_it_was(self):
        self.write_recipe(recipe())
        self.set_plan({"worker-a": [["produce", "T-901"]], "verifier-a": [["approve", "T-901"]],
                       fr.EXPLAINER: [["crash", ""]]})
        run = fr.launch(self.root, "demo", "agents", foreground=True)
        self.assertEqual(run["status"], "awaiting_operator")
        self.assertEqual(run["gate"]["explanation"]["state"], "error")
        self.assertEqual(fr.gate(self.root, run["id"], "approve")["status"], "approved")
        self.assertEqual(run["gate"]["explanation"]["text"], "")

    def test_explain_again_on_demand_and_never_while_working(self):
        run = self.gated_run()
        rc = fr.main(["--root", str(self.root), "explain", run["id"], "--lang", "en"])
        self.assertEqual(rc, 0)
        self.assertEqual(fr.read_run(self.root, run["id"])["gate"]["explanation"]["lang"], "en")
        fr.update_run(self.root, run["id"], lambda r: r.update(status="running"))
        with self.assertRaises(od.Refused):
            fr.explain(self.root, run["id"])

    def test_wave_files_leave_out_the_board_bookkeeping(self):
        repo = self.root
        subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
        subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A"],
                       cwd=str(repo), check=True)
        subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x"],
                       cwd=str(repo), check=True)
        (repo / ".harness" / "bin" / "flow_runner.py").write_text("changed\n")
        (repo / ".harness" / "blackboard.json").write_text("{}")
        (repo / ".harness" / "tasks" / "T-1.json").write_text("{}")
        (repo / "new_module.py").write_text("a\nb\n")
        files = {f["path"]: f for f in fr.wave_files(repo)}
        self.assertEqual(sorted(files), [".harness/bin/flow_runner.py", "new_module.py"])
        self.assertEqual((files["new_module.py"]["added"], files["new_module.py"]["new"]), (2, True))
        only = fr.wave_files(repo, [".harness/bin/flow_runner.py"])
        self.assertEqual([f["path"] for f in only], [".harness/bin/flow_runner.py"])

    def test_wave_files_keep_non_ascii_names_as_the_lock_recorded_them(self):
        repo = self.root
        subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
        (repo / "seed.txt").write_text("a\n")
        (repo / "tab\tseed.txt").write_text("a\n")
        subprocess.run(["git", "add", "-A"], cwd=str(repo), check=True)
        subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x"],
                       cwd=str(repo), check=True)
        (repo / "seed.txt").write_text("a\nb\n")
        (repo / "tab\tseed.txt").write_text("a\nb\n")
        (repo / "naïve módulo.py").write_text("x\n")
        (repo / "plain name.py").write_text("y\n")
        locked = ["naïve módulo.py", "plain name.py", "seed.txt", "tab\tseed.txt"]
        files = {f["path"]: f for f in fr.wave_files(repo, locked)}
        self.assertEqual(sorted(files), sorted(locked))
        self.assertEqual(files["naïve módulo.py"]["added"], 1)
        self.assertEqual(files["seed.txt"]["added"], 1)
        self.assertEqual(files["tab\tseed.txt"]["added"], 1)

    def test_a_run_that_never_started_or_has_no_recipe_is_not_explained(self):
        run = self.gated_run()
        calls = len(self.call_log(explainer=True))
        fr.update_run(self.root, run["id"], lambda r: r.update(status="enqueued"))
        with self.assertRaises(od.Refused):
            fr.explain(self.root, run["id"])
        fr.update_run(self.root, run["id"], lambda r: (r.update(status="finished"),
                                                       r.pop("recipe")))
        with self.assertRaises(od.Refused):
            fr.explain(self.root, run["id"])
        self.assertEqual(len(self.call_log(explainer=True)), calls)

    def test_an_explanation_that_hangs_is_cut_at_its_bound_children_included(self):
        run = self.gated_run()
        self.set_plan({fr.EXPLAINER: [["hang", ""]]})
        t0 = time.monotonic()
        with mock.patch.object(fr, "EXPLAIN_TIMEOUT", 1):
            rec = fr.explain(self.root, run["id"])
        self.assertLess(time.monotonic() - t0, 10)
        self.assertEqual((rec["state"], rec["text"]), ("timeout", ""))
        self.assertEqual(fr.read_run(self.root, run["id"])["status"], "awaiting_operator")
        self.set_plan({fr.EXPLAINER: [["detach", ""]]})
        t0 = time.monotonic()
        with mock.patch.object(fr, "EXPLAIN_TIMEOUT", 1):
            rec = fr.explain(self.root, run["id"])
        self.assertLess(time.monotonic() - t0, 4)
        self.assertEqual(rec["state"], "timeout")

    def test_the_wave_is_what_its_producers_locked_and_later_suites_count(self):
        run = {"started": "2026-12-03T10:00:00Z", "ended": "2026-12-03T11:00:00Z",
               "gate": {"suite": {"counts": {"failed": 2}}},
               "recipe": {"tracks": [{"producer": "worker-a"}]}}
        events = [
            {"ts": "2026-12-03T09:00:00Z", "event": "lock_acquired", "holder": "worker-a", "path": "old.py"},
            {"ts": "2026-12-03T10:05:00Z", "event": "lock_acquired", "holder": "worker-a", "path": "a.py"},
            {"ts": "2026-12-03T10:06:00Z", "event": "lock_acquired", "holder": "main", "path": "mine.py"},
            {"ts": "2026-12-03T10:07:00Z", "event": "lock_acquired", "holder": "worker-a", "path": "a.py"},
            {"ts": "2026-12-03T12:00:00Z", "event": "tests_run", "agent": "main", "file_count": 999,
             "counts": {"passed": 10}},
            {"ts": "2026-12-03T12:01:00Z", "event": "tests_run", "agent": "main", "file_count": 1,
             "counts": {"passed": 1}}]
        self.assertEqual(fr.wave_paths(self.root, run, events), ["a.py"])
        later = fr._later_full_runs(self.root, run, events)
        self.assertEqual([r["counts"] for r in later], [{"passed": 10}])


class TestReadback(Fixture):
    """Before a producer works it reads its brief back in plan mode, and the run waits
    until the operator approves the reading or corrects it."""

    KEY_LEAK = "-----BEGIN OPENSSH " + "PRIVATE " + "KEY-----"

    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ, {fr.READBACK_POLL_ENV: "0.05"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def start(self, worker_plan):
        self.write_recipe(recipe(readback=True))
        self.set_plan({"worker-a": worker_plan, "verifier-a": [["approve", "T-901"]]})
        box = {}

        def go():
            box["run"] = fr.launch(self.root, "demo", "agents", foreground=True, lang="es")
        th = threading.Thread(target=go)
        th.start()
        self.addCleanup(th.join, 30)
        return th, box

    def run_id(self):
        runs = fr.list_runs(self.root)
        return runs[0]["id"] if runs else None

    def wait_for(self, cond, what):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            rid = self.run_id()
            if rid:
                run = fr.read_run(self.root, rid)
                if cond(run):
                    return run
            time.sleep(0.02)
        self.fail("timed out waiting for " + what)

    def reading(self, run, n=1):
        rb = run["tracks"][0]["readback"] or {}
        return rb.get("status") == "ready" and rb.get("round") == n

    def test_the_producer_waits_for_an_approved_reading(self):
        th, box = self.start([["read", ""], ["produce", "T-901"]])
        run = self.wait_for(self.reading, "the reading")
        self.assertEqual(run["status"], "awaiting_readback")
        self.assertEqual(run["tracks"][0]["readback"]["text"], "did read")
        calls = self.call_log()
        self.assertEqual([c["agent"] for c in calls], ["worker-a"])  # nobody works yet
        argv = calls[0]["argv"]
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "plan")
        self.assertNotIn("acceptEdits", argv)
        self.assertNotIn("--allowedTools", argv)
        self.assertIn("in Spanish", calls[0]["prompt"])
        self.assertIn("Build the thing and test it.", calls[0]["prompt"])
        out = fr.readback(self.root, run["id"], "T-901", "approve")
        self.assertEqual(out["tracks"][0]["readback"]["status"], "approved")
        self.assertEqual(out["status"], "running")
        th.join(30)
        self.assertEqual(box["run"]["status"], "awaiting_operator")
        self.assertEqual(self.board()["T-901"]["status"], "done")
        producer, verifier = self.call_log()[1:]
        self.assertIn("approved this reading", producer["prompt"])
        self.assertIn("did read", producer["prompt"])
        self.assertIn("did read", verifier["prompt"])
        self.assertIn("readback_decided", [e["event"] for e in self.events()])

    def test_a_correction_reads_again_with_the_note_and_the_new_brief(self):
        th, box = self.start([["read", ""], ["read", ""], ["produce", "T-901"]])
        run = self.wait_for(self.reading, "the first reading")
        with self.assertRaises(od.Refused):  # a correction says what to correct
            fr.readback(self.root, run["id"], "T-901", "correct")
        fr.readback(self.root, run["id"], "T-901", "correct", note="only the tests",
                    brief="Build the other thing.")
        run = self.wait_for(lambda r: self.reading(r, 2), "the second reading")
        second = self.call_log()[1]["prompt"]
        self.assertIn("only the tests", second)
        self.assertIn("Build the other thing.", second)
        self.assertIn("Your previous reading was:\ndid read", second)
        self.assertEqual(run["tracks"][0]["readback"]["brief"], "Build the other thing.")
        fr.readback(self.root, run["id"], "T-901", "approve")
        th.join(30)
        producer = self.call_log()[2]["prompt"]
        self.assertIn("Build the other thing.", producer)
        self.assertNotIn("Build the thing and test it.", producer)
        self.assertEqual(box["run"]["status"], "awaiting_operator")

    def test_stopping_while_it_waits_starts_no_producer(self):
        th, box = self.start([["read", ""], ["produce", "T-901"]])
        run = self.wait_for(self.reading, "the reading")
        self.assertEqual(fr.stop(self.root, run["id"])["status"], "stopped")
        th.join(30)
        self.assertEqual(box["run"]["status"], "stopped")
        self.assertEqual(len(self.call_log()), 1)
        self.assertNotIn("T-901", {k for k, v in self.board().items()
                                   if v.get("status") != "open"})

    def test_a_reading_is_decided_once_and_never_with_a_leak(self):
        th, _ = self.start([["read", ""], ["produce", "T-901"]])
        run = self.wait_for(self.reading, "the reading")
        with self.assertRaises(od.Refused):
            fr.readback(self.root, run["id"], "T-901", "correct", note=self.KEY_LEAK)
        with self.assertRaises(od.Refused):
            fr.readback(self.root, run["id"], "T-999", "approve")
        with self.assertRaises(od.Refused):
            fr.readback(self.root, run["id"], "T-901", "maybe")
        with self.assertRaises(od.Refused):
            fr.readback(self.root, run["id"], "T-901", "correct",
                        brief="x" * (od.MAX_BRIEF + 1))
        rc = fr.main(["--root", str(self.root), "readback", run["id"], "--task", "T-901",
                      "--approve"])
        self.assertEqual(rc, 0)
        with self.assertRaises(od.Refused):
            fr.readback(self.root, run["id"], "T-901", "approve")
        th.join(30)

    def test_an_empty_reading_fails_the_track_without_working(self):
        th, box = self.start([["crash", ""], ["produce", "T-901"]])
        th.join(30)
        run = box["run"]
        self.assertEqual(run["tracks"][0]["readback"]["status"], "failed")
        self.assertTrue(run["tracks"][0]["status"].startswith("failed"))
        self.assertEqual(len(self.call_log()), 1)

    def test_a_failed_track_takes_its_reading_off_the_operators_desk(self):
        self.write_recipe(recipe(readback=True))
        run = fr.launch(self.root, "demo", "enqueue")
        track2 = dict(run["tracks"][0], task="T-903", verify_task="T-904")

        def two_ready(r):
            r["status"] = "awaiting_readback"
            r["tracks"].append(track2)
            for t in r["tracks"]:
                t["readback"] = {"status": "ready", "round": 1, "text": "t", "decision": None}
        fr.update_run(self.root, run["id"], two_ready)
        fr._set_track(self.root, run["id"], "T-901", "failed: nobody decided the reading")
        out = fr.read_run(self.root, run["id"])
        self.assertEqual(out["tracks"][0]["readback"]["status"], "failed")
        self.assertEqual(out["status"], "awaiting_readback")  # T-903 still waits
        with self.assertRaises(od.Refused):
            fr.readback(self.root, run["id"], "T-901", "approve")
        fr.readback(self.root, run["id"], "T-903", "approve")
        self.assertEqual(fr.read_run(self.root, run["id"])["status"], "running")

    def test_an_undecided_reading_expires_while_another_track_works(self):
        r = recipe(readback=True)
        r["tracks"].append({"task": "T-903", "verify_task": "T-904", "producer": "worker-b",
                            "verifier": "verifier-b", "title": "build the other thing",
                            "brief": "Build the other thing."})
        self.write_recipe(r)
        self.set_plan({"worker-a": [["read", ""]], "worker-b": [["read", ""], ["produce", "T-903"]],
                       "verifier-b": [["approve", "T-903"]]})
        box = {}
        with mock.patch.object(fr, "READBACK_WAIT", 1.5):
            th = threading.Thread(target=lambda: box.update(
                run=fr.launch(self.root, "demo", "agents", foreground=True)))
            th.start()
            self.addCleanup(th.join, 30)
            run = self.wait_for(lambda x: all((t["readback"] or {}).get("status") == "ready"
                                              for t in x["tracks"]), "both readings")
            fr.readback(self.root, run["id"], "T-903", "approve")
            th.join(30)
        out = box["run"]
        first = out["tracks"][0]
        self.assertEqual(first["readback"]["status"], "failed")
        self.assertTrue(first["status"].startswith("failed"), first["status"])
        self.assertEqual(out["tracks"][1]["status"], "done")
        self.assertEqual(out["status"], "awaiting_operator")
        with self.assertRaises(od.Refused):
            fr.readback(self.root, out["id"], "T-901", "approve")

    def test_a_decision_in_the_last_poll_interval_is_not_lost(self):
        self.write_recipe(recipe(readback=True))
        run = fr.launch(self.root, "demo", "enqueue")

        def ready(r):
            r["status"] = "awaiting_readback"
            r["tracks"][0]["readback"] = {"status": "ready", "round": 1, "text": "t",
                                          "decision": None}
        fr.update_run(self.root, run["id"], ready)
        box = {}
        with mock.patch.dict(os.environ, {fr.READBACK_POLL_ENV: "30"}), \
                mock.patch.object(fr, "READBACK_WAIT", 0.4):
            th = threading.Thread(target=lambda: box.update(
                d=fr.wait_readback(self.root, run["id"], "T-901", 1)))
            t0 = time.monotonic()
            th.start()
            time.sleep(0.15)
            fr.readback(self.root, run["id"], "T-901", "approve")
            th.join(10)
        self.assertEqual(box["d"]["kind"], "approve")
        self.assertLess(time.monotonic() - t0, 5)  # it never sleeps past the deadline

    def test_readback_must_be_a_bool_and_lang_must_be_known(self):
        self.assertTrue(any("readback" in p for p in
                            fr.validate(self.root, recipe(readback="yes"), "demo")))
        self.write_recipe(recipe())
        with self.assertRaises(od.Refused):
            fr.launch(self.root, "demo", "enqueue", lang="fr")

    def test_without_readback_the_producer_starts_at_once(self):
        self.write_recipe(recipe())
        self.set_plan({"worker-a": [["produce", "T-901"]], "verifier-a": [["approve", "T-901"]]})
        run = fr.launch(self.root, "demo", "agents", foreground=True)
        self.assertIsNone(run["tracks"][0]["readback"])
        self.assertNotIn("plan", self.call_log()[0]["argv"])


if __name__ == "__main__":
    unittest.main()
