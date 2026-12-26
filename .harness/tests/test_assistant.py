"""Tests for assistant.py and the console's /api/assistant/ask route.

Every test runs in a throwaway root. HARNESS_CLAUDE_BIN points at a fake CLI that logs
its arguments and prompt and prints a scripted final result, so no test calls a model.
"""
import http.client
import json
import os
import pathlib
import re
import shutil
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
UI = ROOT / ".harness" / "ui"
sys.path.insert(0, str(BIN_DIR))
import assistant as asst  # noqa: E402
import console  # noqa: E402
import operator_desk as od  # noqa: E402

FAKE_CLI = textwrap.dedent('''\
    import json, os, sys, time
    prompt = sys.stdin.read()
    with open(os.environ["FAKE_CALLS"], "a") as f:
        f.write(json.dumps({"argv": sys.argv[1:], "prompt": prompt,
                            "agent": os.environ.get("CLAUDE_HARNESS_AGENT_ID")}) + "\\n")
    mode = os.environ.get("FAKE_MODE", "ok")
    if mode == "slow":
        time.sleep(float(os.environ.get("FAKE_SLEEP", "1.5")))
    if mode == "hang":  # a child holds stdout long after any bound
        import subprocess
        kid = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        open(os.environ["FAKE_CHILD"], "w").write(str(kid.pid))
        time.sleep(30)
    if mode == "crash":
        sys.stderr.write("the fake fell over\\n")
        sys.exit(1)
    text = open(os.environ["FAKE_ANSWER"]).read()
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                      "session_id": "0f0e0d0c-1111-2222-3333-444455556666", "result": text}))
''')

ANSWER = """Hay una ola esperando tu visto bueno. La suite pasó.
PROPOSE {"kind": "gate", "run": "demo-20261203T000000Z", "decision": "approve", "note": "suite green", "extra": "x"}
PROPOSE {"kind": "shell", "cmd": "rm -rf /"}
PROPOSE {"kind": "verdict", "task": "../etc", "outcome": "done"}
PROPOSE {"kind": "readback", "run": "r1", "task": "T-901", "decision": "correct"}
PROPOSE not json
"""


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
        for d in ("tasks", "locks", "logs", "flows", "decisions", "rulings"):
            (h / d).mkdir()
        (h / "blackboard.json").write_text(json.dumps(
            {"schema_version": "0.1.0", "generation": 1, "tasks": {}, "announcements": []}))
        (h / "state.json").write_text(json.dumps({"limits": {}}))
        cli = self.base / "fake_claude.py"
        cli.write_text(FAKE_CLI)
        wrapper = self.base / "fake_claude"
        wrapper.write_text("#!/bin/sh\nexec {} {} \"$@\"\n".format(sys.executable, cli))
        wrapper.chmod(0o755)
        self.calls = self.base / "calls.jsonl"
        self.answer = self.base / "answer.txt"
        self.answer.write_text(ANSWER)
        env = {"HARNESS_CLAUDE_BIN": str(wrapper), "FAKE_CALLS": str(self.calls),
               "FAKE_ANSWER": str(self.answer), "FAKE_MODE": "ok"}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        for k in (asst.MODEL_ENV, asst.EFFORT_ENV):
            os.environ.pop(k, None)

    def call_log(self):
        if not self.calls.exists():
            return []
        return [json.loads(l) for l in self.calls.read_text().splitlines()]

    def events(self):
        p = self.root / ".harness" / "logs" / "events.jsonl"
        return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []


class TestAsk(Fixture):
    def test_the_session_can_read_and_never_write(self):
        out = asst.ask(self.root, "¿Qué pasa?", {"runs": []})
        self.assertEqual(out["state"], "ended")
        argv = self.call_log()[0]["argv"]
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "plan")
        i = argv.index("--disallowedTools")
        self.assertEqual(argv[i + 1:i + 5], ["Edit", "Write", "NotebookEdit", "Bash"])
        self.assertEqual(argv[argv.index("--model") + 1], "sonnet")
        for flag in ("acceptEdits", "--allowedTools", "--dangerously-skip-permissions",
                     "bypassPermissions", "--resume"):
            self.assertNotIn(flag, argv)
        self.assertEqual(self.call_log()[0]["agent"], "assistant")

    def test_the_prompt_carries_the_context_the_question_and_the_language(self):
        asst.ask(self.root, "¿Qué espera de mí?", {"gates_waiting": [{"run": "r-7"}]}, lang="es")
        prompt = self.call_log()[0]["prompt"]
        self.assertIn("in Spanish", prompt)
        self.assertIn('"run":"r-7"', prompt)
        self.assertTrue(prompt.rstrip().endswith("¿Qué espera de mí?"))
        self.assertIn("PROPOSE", prompt)

    def test_a_follow_up_resumes_the_session(self):
        first = asst.ask(self.root, "uno", {})
        self.assertEqual(first["session"], "0f0e0d0c-1111-2222-3333-444455556666")
        asst.ask(self.root, "dos", {}, session=first["session"], lang="en")
        argv, prompt = self.call_log()[1]["argv"], self.call_log()[1]["prompt"]
        self.assertEqual(argv[argv.index("--resume") + 1], first["session"])
        self.assertIn("asks again", prompt)
        self.assertIn("in English", prompt)

    def test_only_well_formed_proposals_survive(self):
        out = asst.ask(self.root, "aprueba la ola", {})
        self.assertEqual(out["text"], "Hay una ola esperando tu visto bueno. La suite pasó.")
        self.assertEqual(out["proposals"], [{"kind": "gate", "run": "demo-20261203T000000Z",
                                             "decision": "approve", "note": "suite green"}])
        self.assertEqual(out["dropped"], 4)

    def test_ids_with_a_trailing_newline_or_an_odd_kind_are_refused(self):
        for bad in ({"kind": "verdict", "task": "T-123\n", "outcome": "done"},
                    {"kind": "stop", "run": "r1\n"},
                    {"kind": "rule", "decision": "D-001", "choice": "yes\nno"},
                    {"kind": ["gate"], "run": "r1", "decision": "approve"},
                    {"kind": {"k": 1}}, {"kind": None}, ["stop"]):
            self.assertIsNone(asst.check_proposal(bad), bad)
        self.answer.write_text('ok\nPROPOSE {"kind": ["stop"], "run": "r1"}\n')
        out = asst.ask(self.root, "q", {})
        self.assertEqual((out["state"], out["proposals"], out["dropped"]), ("ended", [], 1))

    def test_a_monstrous_proposal_line_is_dropped_and_the_answer_kept(self):
        nested = "PROPOSE " + "[" * 5000 + "]" * 5000
        long_one = 'PROPOSE {"kind": "stop", "run": "r1", "pad": "' + "x" * 3000 + '"}'
        text, proposals, dropped = asst.split_answer("hola\n" + nested + "\n" + long_one)
        self.assertEqual((text, proposals, dropped), ("hola", [], 2))

    def test_a_session_id_never_looks_like_a_flag(self):
        for bad in ("--permission-mode", "-abcdefgh", "abcdefgh\n", "short"):
            with self.assertRaises(od.Refused):
                asst.ask(self.root, "q", {}, session=bad)
        self.assertEqual(self.call_log(), [])

    def test_proposals_are_capped_and_deduplicated(self):
        line = 'PROPOSE {"kind": "stop", "run": "r%d"}\n'
        self.answer.write_text("ok\n" + line % 1 + line % 1 + "".join(
            line % n for n in range(2, 10)))
        out = asst.ask(self.root, "para todo", {})
        self.assertEqual(len(out["proposals"]), asst.MAX_PROPOSALS)
        self.assertEqual(len({p["run"] for p in out["proposals"]}), asst.MAX_PROPOSALS)

    def test_bad_questions_are_refused_before_any_session(self):
        for kwargs in ({"question": "  "}, {"question": "x" * (asst.MAX_QUESTION + 1)},
                       {"question": "q", "lang": "fr"},
                       {"question": "q", "session": "../../x"},
                       {"question": "q", "session": "--dangerously-skip-permissions"}):
            with self.assertRaises(od.Refused):
                asst.ask(self.root, context={}, **kwargs)
        self.assertEqual(self.call_log(), [])

    def test_a_crash_answers_nothing_and_says_so(self):
        os.environ["FAKE_MODE"] = "crash"
        out = asst.ask(self.root, "hola", {})
        self.assertEqual((out["state"], out["text"], out["proposals"]), ("error", "", []))
        self.assertIn("fell over", out["detail"])

    def test_one_question_at_a_time(self):
        os.environ["FAKE_MODE"] = "slow"
        th = threading.Thread(target=asst.ask, args=(self.root, "lenta", {}))
        th.start()
        self.addCleanup(th.join, 30)
        deadline = time.monotonic() + 10
        while not self.call_log() and time.monotonic() < deadline:
            time.sleep(0.02)
        with self.assertRaises(od.Refused):
            asst.ask(self.root, "otra", {})
        th.join(30)
        self.assertEqual(asst.ask(self.root, "ya", {})["state"], "ended")

    def test_a_hanging_session_is_cut_at_its_bound_with_its_child_and_frees_the_lock(self):
        child = self.base / "child.pid"
        os.environ["FAKE_MODE"] = "hang"
        os.environ["FAKE_CHILD"] = str(child)
        self.addCleanup(os.environ.pop, "FAKE_CHILD", None)
        t0 = time.monotonic()
        with mock.patch.object(asst, "TIMEOUT", 1):
            out = asst.ask(self.root, "hola", {})
        self.assertLess(time.monotonic() - t0, 6)
        self.assertEqual((out["state"], out["text"]), ("timeout", ""))
        pid = int(child.read_text())
        end = time.monotonic() + 3
        while time.monotonic() < end:
            if pid_gone(pid):
                break
            time.sleep(0.05)
        else:
            self.fail("the child of the session survived the timeout")
        os.environ["FAKE_MODE"] = "ok"
        self.assertEqual(asst.ask(self.root, "ya", {})["state"], "ended")

    def test_the_event_keeps_counts_and_no_text(self):
        asst.ask(self.root, "una pregunta privada", {})
        ev = [e for e in self.events() if e["event"] == "assistant_answered"]
        self.assertEqual(len(ev), 1)
        self.assertEqual((ev[0]["proposals"], ev[0]["dropped"], ev[0]["question_chars"]),
                         (1, 4, len("una pregunta privada")))
        self.assertNotIn("privada", json.dumps(ev[0]))
        self.assertNotIn("visto bueno", json.dumps(ev[0]))

    def test_the_context_is_trimmed_to_its_budget(self):
        big = {"recent_events": [{"n": i, "pad": "x" * 200} for i in range(500)], "now": "t"}
        text = asst._context_text(big)
        self.assertLessEqual(len(text), asst.MAX_CONTEXT)
        self.assertEqual(json.loads(text)["now"], "t")


class TestRoute(Fixture):
    def setUp(self):
        super().setUp()
        self.srv = console.ConsoleServer(self.root, port=0, poll=0.1, token="tok-123")
        self.port = self.srv.server_address[1]
        th = threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05})
        th.daemon = True
        th.start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def post(self, path, body, token="tok-123"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        conn.request("POST", path, body=json.dumps(body).encode(), headers={
            "Host": "127.0.0.1:{}".format(self.port), "Content-Type": "application/json",
            "X-Console-Token": token})
        r = conn.getresponse()
        out = json.loads(r.read().decode())
        conn.close()
        return r.status, out

    def test_asking_needs_the_token_and_returns_the_answer(self):
        self.assertEqual(self.post("/api/assistant/ask", {"question": "hola"}, token="no")[0], 403)
        self.assertEqual(self.call_log(), [])
        status, out = self.post("/api/assistant/ask", {"question": "hola", "lang": "es"})
        self.assertEqual(status, 200, out)
        self.assertEqual(out["result"]["proposals"][0]["kind"], "gate")
        self.assertIn('"board_counts"', self.call_log()[0]["prompt"])
        self.assertEqual(self.post("/api/assistant/ask", {"question": ""})[0], 409)

    def test_a_slow_question_does_not_hold_up_writes(self):
        os.environ["FAKE_MODE"] = "slow"
        os.environ["FAKE_SLEEP"] = "3"
        th = threading.Thread(target=self.post, args=("/api/assistant/ask", {"question": "q"}))
        th.start()
        self.addCleanup(th.join, 30)
        deadline = time.monotonic() + 10
        while not self.call_log() and time.monotonic() < deadline:
            time.sleep(0.02)
        t0 = time.monotonic()
        status, _ = self.post("/api/tasks", {"title": "while it thinks"})
        self.assertEqual(status, 200)
        self.assertLess(time.monotonic() - t0, 2.5)


class TestPageWiring(unittest.TestCase):
    """Every kind the assistant may propose has a card label and calls an existing route."""

    def test_each_kind_has_a_route_and_a_label(self):
        js = (UI / "app.js").read_text(encoding="utf-8")
        routes = js[js.index("var PROPOSAL_ROUTES"):js.index("var PROPOSAL_KEYS")]
        keys = js[js.index("var PROPOSAL_KEYS"):js.index("var EXAMPLES")]
        posts = [rx for rx, _ in console.POST_ROUTES]
        samples = {"tasks": "/api/tasks/T-123/verdict", "runs": "/api/runs/r-1/x",
                   "decisions": "/api/decisions/D-001/rule", "flows": "/api/flows/demo/launch"}
        for kind in asst.PROPOSAL_KINDS:
            self.assertRegex(routes, r"\b" + kind + r": function")
            self.assertIn('{}: "asst.p.{}"'.format(kind, kind), keys)
        for path in re.findall(r'"(/api/[a-z]+/)" \+ encodeURIComponent\(p\.\w+\) \+ "(/[a-z]+)"',
                               routes):
            sample = samples[path[0].split("/")[2]]
            url = sample.rsplit("/", 1)[0] + path[1]
            self.assertTrue(any(rx.match(url) for rx in posts), url)


if __name__ == "__main__":
    unittest.main()
