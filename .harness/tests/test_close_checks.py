"""T-458 / option 6b: IMP-6 (an act with no act_signed event is anomalous) and the
one-command epic-close report that wraps attest.py forks, warrant.py reconcile and
IMP-6 together.

Ratified 2026-10-21 (.harness/operator-rulings-2026-10-21.md, decision 1, option 6b) and
coordinator-decisions-ruling-round-2.md D-22 (IMP-1..IMP-6) / IMP-7 ("nothing above
attaches a consequence").

WHY close_checks.py'S WRAPPING OF attest.py/warrant.py IS PINNED AGAINST STUBS, NOT
ONLY THE REAL TOOLS. Both modules are under concurrent edit elsewhere in this epic
(T-448 and siblings). The IMP-7 claim this suite most needs to protect -- that a
sub-tool's own exit code (warrant.py `reconcile` exits 3 on orphans, attest.py can exit
2 on a refusal) never becomes THIS tool's exit code -- is pinned against two tiny stub
scripts that print a fixed JSON body and exit with a fixed code, so the pin holds
regardless of whichever half-finished state either real tool is in on a given day. A
separate class below (`RealClis`) also exercises the actual attest.py and warrant.py
CLIs against a throwaway root, and against the live `.harness/` tree, for integration
confidence -- but no assertion in this file depends on EITHER real tool returning a
particular exit code.
"""
import contextlib
import io
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
BIN_DIR = ROOT / ".harness" / "bin"
sys.path.insert(0, str(BIN_DIR))
import close_checks as cc  # noqa: E402
import event_stats  # noqa: E402


def _write_act(root, name, seq, kind="commit", task="T-1", prev="GENESIS"):
    d = pathlib.Path(root) / "acts" / name
    d.mkdir(parents=True, exist_ok=True)
    act = {"schema_version": 1, "name": name, "seq": seq, "kind": kind, "ref": "",
           "body": {}, "prev": prev, "ts": "2026-10-21T00:00:00Z",
           "namespace": "harness-act", "task": task, "intent": ""}
    (d / f"{seq:03d}.json").write_text(json.dumps(act), encoding="utf-8")
    return act


def _write_event(root, **fields):
    rec = {"ts": "2026-10-21T00:00:01Z", "event": "act_signed", "agent": "tester"}
    rec.update(fields)
    path = pathlib.Path(root) / "logs" / "events.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")


class Imp6Check(unittest.TestCase):
    """The core comparison: acts on disk vs act_signed events, deduped per D-9."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name) / "h"
        self.root.mkdir()

    def test_an_act_with_a_matching_event_is_not_anomalous(self):
        _write_act(self.root, "aurelia", 1)
        _write_event(self.root, name="aurelia", seq=1, act_kind="commit", task="T-1")
        out = cc.imp6_check(self.root)
        self.assertEqual(out["acts_total"], 1)
        self.assertEqual(out["acts_matched"], 1)
        self.assertEqual(out["acts_anomalous"], [])

    def test_an_act_with_no_matching_event_is_anomalous(self):
        _write_act(self.root, "orso", 1)
        out = cc.imp6_check(self.root)
        self.assertEqual(out["acts_total"], 1)
        self.assertEqual(out["acts_matched"], 0)
        self.assertEqual(len(out["acts_anomalous"]), 1)
        self.assertEqual(out["acts_anomalous"][0]["name"], "orso")
        self.assertEqual(out["acts_anomalous"][0]["seq"], 1)

    def test_a_different_seq_does_not_accidentally_match(self):
        _write_act(self.root, "orso", 2)
        _write_event(self.root, name="orso", seq=1, act_kind="commit", task="T-1")
        out = cc.imp6_check(self.root)
        self.assertEqual(len(out["acts_anomalous"]), 1)
        self.assertEqual(out["acts_anomalous"][0]["seq"], 2)

    def test_replayed_events_collapse_to_one_distinct_but_raw_stays_high(self):
        """D-9: two events are the SAME when they agree on every field except `ts`.
        A burst of three act_signed events that differ ONLY in `ts` must still count
        as raw=3, distinct=1 -- and must still match the one act on disk.

        `ts` is varied EXPLICITLY across the three writes (not left at
        `_write_event`'s fixed default). A dedup key that wrongly includes `ts` in its
        identity (e.g. a reimplementation keyed on `(ts, name)` instead of calling
        event_stats.identity) would see three distinct identities here and report
        distinct=3; against a fixture with a constant default `ts`, that regression
        would be invisible, because all three events would already share one `ts` for
        the wrong reason. Varying `ts` for real is what makes this test actually pin
        the D-9 predicate rather than passing by coincidence."""
        _write_act(self.root, "aurelia", 1)
        for ts in ("2026-10-21T00:00:01Z", "2026-10-21T00:00:02Z",
                   "2026-10-21T00:00:03Z"):
            _write_event(self.root, name="aurelia", seq=1, act_kind="commit",
                         task="T-1", ts=ts)
        out = cc.imp6_check(self.root)
        ec = out["act_signed_events"]
        self.assertEqual(ec["raw"], 3)
        self.assertEqual(ec["distinct"], 1)
        self.assertEqual(out["acts_matched"], 1)
        self.assertEqual(out["acts_anomalous"], [])

    def test_a_dedup_keyed_on_ts_instead_of_identity_would_be_caught_here(self):
        """A second, deliberately independent pin on the same mutant class as above:
        five act_signed events for ONE act, each with a distinct `ts`, must still
        collapse to distinct=1. This does not depend on the three-event fixture above
        and exercises a different count (5, not 3), so a fix that special-cases 3
        duplicates would not satisfy it either."""
        _write_act(self.root, "orso", 7)
        for i in range(5):
            _write_event(self.root, name="orso", seq=7, act_kind="commit", task="T-9",
                         ts=f"2026-10-21T00:00:{i:02d}Z")
        out = cc.imp6_check(self.root)
        ec = out["act_signed_events"]
        self.assertEqual(ec["raw"], 5)
        self.assertEqual(ec["distinct"], 1)
        self.assertEqual(out["acts_anomalous"], [])

    def test_two_properly_signed_acts_by_the_same_name_with_different_seq_both_match(
            self):
        """Pins the dedup key from the COARSE side (round 3): a key that drops `seq`
        (e.g. a reimplementation keyed on `name` alone) would wrongly treat two
        DIFFERENT acts by one agent as duplicates of each other. The ordinary case --
        one agent, two acts, seq 7 and seq 8, each with its own real act_signed event
        -- must come back as raw=2, distinct=2, both matched, and NEITHER reported
        anomalous. A dedup keyed on name only collapses the seq=7 identity and the
        seq=8 identity into one `seen` entry, drops the seq=8 event out of the
        distinct set, and the properly-signed act #8 is then reported ANOMALOUS even
        though its event is on disk -- a false positive on the single most ordinary
        scenario this module has to handle."""
        _write_act(self.root, "orso", 7)
        _write_act(self.root, "orso", 8)
        _write_event(self.root, name="orso", seq=7, act_kind="commit", task="T-1")
        _write_event(self.root, name="orso", seq=8, act_kind="commit", task="T-1")
        out = cc.imp6_check(self.root)
        ec = out["act_signed_events"]
        self.assertEqual(ec["raw"], 2)
        self.assertEqual(ec["distinct"], 2)
        self.assertEqual(out["acts_total"], 2)
        self.assertEqual(out["acts_matched"], 2)
        self.assertEqual(out["acts_anomalous"], [])

    def test_events_sharing_name_and_seq_but_differing_in_another_d9_field_stay_distinct(
            self):
        """The same coarsening failure mode, generalized beyond `seq`: D-9's own
        text defines identity as every field except `ts`, not `(name, seq)` and not
        `(name, seq, act_kind)`. Two act_signed events that share BOTH `name` and
        `seq` but disagree on `task` are still two distinct events under D-9 (they
        are not replays of each other -- a replay is byte-identical but for `ts`), so
        this must report raw=2, distinct=2. A dedup key narrowed to `(name, seq)` --
        or to `(name, seq, act_kind)` while still varying `task` -- would wrongly
        collapse this to distinct=1, understating raw replay the way
        TELEMETRY-PROVENANCE-A (M-1) exists to catch in the other direction."""
        _write_act(self.root, "aurelia", 1)
        _write_event(self.root, name="aurelia", seq=1, act_kind="commit", task="T-1")
        _write_event(self.root, name="aurelia", seq=1, act_kind="commit", task="T-2")
        out = cc.imp6_check(self.root)
        ec = out["act_signed_events"]
        self.assertEqual(ec["raw"], 2)
        self.assertEqual(ec["distinct"], 2)
        # matching is still keyed on (name, seq) only, so the one act on disk still
        # matches -- this test is about the raw/distinct count, not the match set.
        self.assertEqual(out["acts_matched"], 1)
        self.assertEqual(out["acts_anomalous"], [])

    def test_the_dedup_predicate_is_imported_from_event_stats_not_reimplemented(self):
        """Pins the no-drift claim directly: close_checks.py must use event_stats'
        own identity() object, not a lookalike copy of it."""
        self.assertIs(cc.event_stats.identity, event_stats.identity)
        self.assertEqual(cc.event_stats.DEDUP_RULE, event_stats.DEDUP_RULE)

    def test_unparseable_act_and_event_lines_are_counted_not_dropped_and_not_crashed(self):
        d = pathlib.Path(self.root) / "acts" / "orso"
        d.mkdir(parents=True)
        (d / "001.json").write_text("{not json", encoding="utf-8")
        events = pathlib.Path(self.root) / "logs" / "events.jsonl"
        events.parent.mkdir(parents=True, exist_ok=True)
        events.write_text("not json either\n", encoding="utf-8")
        out = cc.imp6_check(self.root)
        self.assertEqual(out["acts_unparseable"], 1)
        self.assertEqual(out["acts_total"], 0)
        self.assertEqual(out["act_signed_events"]["lines_unparseable"], 1)

    def test_only_act_signed_events_are_counted_not_every_event_kind(self):
        _write_act(self.root, "orso", 1)
        _write_event(self.root, name="orso", seq=1, act_kind="commit", task="T-1",
                     event="some_other_event")
        out = cc.imp6_check(self.root)
        self.assertEqual(out["act_signed_events"]["raw"], 0)
        self.assertEqual(len(out["acts_anomalous"]), 1)

    def test_the_report_carries_no_verdict_field(self):
        """IMP-7: computed and reported only. A pass/fail/verdict field here would be
        this tool deciding what an anomaly means, which D-22/IMP-7 forbids."""
        _write_act(self.root, "orso", 1)
        out = cc.imp6_check(self.root)
        forbidden = {"ok", "pass", "passed", "fail", "failed", "verdict", "clean",
                     "status", "gate", "gated"}
        self.assertEqual(set(out.keys()) & forbidden, set())


class EpicCloseWrapsThreeAndNeverGates(unittest.TestCase):
    """IMP-7 pin: close_checks.py's own exit code is never a function of what the
    three checks found. Stubs stand in for attest.py and warrant.py so the pin holds
    independent of whichever half-finished state those two modules are in today."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name) / "h"
        self.root.mkdir()
        self.stub_bin = pathlib.Path(self._tmp.name) / "bin"
        self.stub_bin.mkdir()
        self._real_here = cc.HERE
        cc.HERE = self.stub_bin
        self.addCleanup(setattr, cc, "HERE", self._real_here)

    def _install_stub(self, name, exit_code, payload):
        path = self.stub_bin / name
        path.write_text(
            "import json, sys\n"
            f"print(json.dumps({payload!r}))\n"
            f"sys.exit({exit_code})\n",
            encoding="utf-8")
        return path

    def test_a_fork_and_an_orphan_and_an_anomalous_act_all_present_exit_stays_0(self):
        self._install_stub("attest.py", 2, [{"name": "orso", "prev": "x",
                                             "branches": []}])
        self._install_stub("warrant.py", 3, {"orphans": [{"kind": "colegiado",
                                                           "id": "x"}], "clean": False})
        _write_act(self.root, "orso", 1)  # no matching event -> anomalous

        out = cc.epic_close(self.root)
        self.assertEqual(out["forks"]["exit_code"], 2)
        self.assertEqual(out["reconcile"]["exit_code"], 3)
        self.assertEqual(len(out["imp6"]["acts_anomalous"]), 1)

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cc.main(["--root", str(self.root), "epic-close"])
        self.assertEqual(rc, 0, "a sub-tool's own exit code must never become this "
                               "tool's exit code (IMP-7)")
        printed = buf.getvalue()
        self.assertIn("ANOMALOUS", printed)
        self.assertIn("orso", printed)

    def test_even_a_sub_tool_that_cannot_run_at_all_leaves_exit_at_0(self):
        # No attest.py/warrant.py stub installed at all: python itself fails to find
        # the script and exits non-zero (2). _run_cli must record that, not raise, and
        # this tool's own exit code must stay 0 regardless (IMP-7).
        out = cc.epic_close(self.root)
        self.assertNotEqual(out["forks"]["exit_code"], 0)
        self.assertNotEqual(out["reconcile"]["exit_code"], 0)
        rc = cc.main(["--root", str(self.root), "epic-close"])
        self.assertEqual(rc, 0)

    def test_top_level_report_carries_no_verdict_field_of_its_own(self):
        out = cc.epic_close(self.root)
        for key in ("ok", "passed", "gate", "gated", "verdict"):
            self.assertNotIn(key, out)


class RealClis(unittest.TestCase):
    """Integration smoke tests against the actual attest.py and warrant.py CLIs."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name) / "h"
        self.root.mkdir()

    def test_epic_close_runs_against_the_real_tools_on_an_empty_throwaway_root(self):
        out = cc.epic_close(self.root)
        self.assertIsNotNone(out["forks"]["exit_code"])
        self.assertIsNotNone(out["reconcile"]["exit_code"])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cc.main(["--root", str(self.root), "epic-close"])
        self.assertEqual(rc, 0)

    def test_the_live_repo_runs_clean_through_the_cli(self):
        """Smoke test against the real, live .harness root: this must not crash on
        whatever acts/events/warrants exist there today."""
        r = subprocess.run([sys.executable, str(BIN_DIR / "close_checks.py"),
                            "epic-close"], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("IMP-6", r.stdout)

    def test_json_mode_is_valid_json_with_the_three_sub_reports(self):
        r = subprocess.run([sys.executable, str(BIN_DIR / "close_checks.py"),
                            "--json", "epic-close"], capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        payload = json.loads(r.stdout)
        self.assertEqual(set(payload.keys()),
                         {"report", "IMP_7", "forks", "reconcile", "imp6"})

    def test_imp6_subcommand_alone_runs_against_the_live_repo(self):
        r = subprocess.run([sys.executable, str(BIN_DIR / "close_checks.py"),
                            "--json", "imp6"], capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        payload = json.loads(r.stdout)
        self.assertIn("acts_total", payload)
        self.assertIn("act_signed_events", payload)


# ------------------------------------------------------------------ wave-close (T-515)
import datetime as _dt  # noqa: E402
import os  # noqa: E402

NOW = _dt.datetime(2026, 12, 24, 12, 0, 0)


def _git(repo, *args):
    subprocess.run(["git", *args], cwd=str(repo), check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


def _bash(ts, command):
    return json.dumps({"ts": ts, "event": "PostToolUse", "tool_name": "Bash",
                       "tool_input": {"command": command}}) + "\n"


class ExecutedScripts(unittest.TestCase):
    def test_running_counts(self):
        for cmd in ("python3 .harness/bin/a.py x", "cd d && python3 -u .harness/bin/a.py",
                    "FOO=1 python3 ./a.py", "timeout 60 python3 a.py", "./a.py --help",
                    "bash -c 'python3 a.py'", "echo hi; python3 a.py | head"):
            self.assertEqual(cc.executed_scripts(cmd), {"a.py"}, cmd)

    def test_reading_grepping_editing_compiling_do_not_count(self):
        for cmd in ("cat .harness/bin/a.py", "grep -n foo .harness/bin/a.py",
                    "sed -i s/x/y/ a.py", "python3 -m py_compile a.py", "python3 -c 'import a'",
                    "git add .harness/bin/a.py", "echo python3 a.py", "vim a.py",
                    "cat <<EOF > x\npython3 a.py\nEOF"):
            self.assertNotIn("a.py", cc.executed_scripts(cmd), cmd)

    def test_a_run_after_a_heredoc_counts_and_the_body_does_not(self):
        got = cc.executed_scripts("python3 b.py <<EOF\npython3 c.py\nEOF\npython3 a.py")
        self.assertEqual(got, {"a.py", "b.py"})


    def test_a_shift_operator_does_not_hide_later_runs(self):
        self.assertEqual(cc.executed_scripts("echo $((1 << EOF))\npython3 a.py"), {"a.py"})
        self.assertEqual(cc.executed_scripts("x=$((1<<EOF)); python3 a.py"), {"a.py"})


class AtticFixtures(unittest.TestCase):
    """Five tools, one reason each: executed, only read, imported, named by a spec, named by
    nobody. Only the last one may be MOVABLE."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.tmp.name)
        self.root = self.repo / ".harness"
        for d in ("bin", "logs", "tasks", "tests"):
            (self.root / d).mkdir(parents=True)
        b = self.root / "bin"
        (b / "ran.py").write_text("print(1)\n")
        (b / "readonly.py").write_text("print(2)\n")
        (b / "lib.py").write_text("X = 1\n")
        (b / "user.py").write_text("import lib\n")
        (b / "spec.py").write_text("print(3)\n")
        (b / "nobody.py").write_text("print(4)\n")
        (self.repo / "CLAUDE.md").write_text("Run spec.py before closing.\n")
        # dated records name everything and must not hold a tool
        (self.root / "tasks" / "T-1.json").write_text('{"note": "nobody readonly"}\n')
        (self.root / "design-T-9-x.md").write_text("designed\n")
        (self.root / "precedents").mkdir()
        (self.root / "precedents" / "PR-001.json").write_text('{"cites": "prec"}\n')
        (b / "designed.py").write_text("print(5)\n")
        (b / "prec.py").write_text("print(6)\n")
        (self.root / "operator-rulings-2026-01-01.md").write_text("no tool named\n")
        (b / "ruled.py").write_text("print(7)\n")
        (b / "dated.py").write_text("print(8)\n")
        (b / "appealed.py").write_text("print(9)\n")
        (b / "hooked.py").write_text("print(10)\n")
        (b / "permitted.py").write_text("print(11)\n")
        (b / "elsewhere.py").write_text("print(12)\n")
        (self.repo / ".claude").mkdir()
        (self.repo / ".claude" / "settings.json").write_text(json.dumps({
            "permissions": {"allow": ["Bash(python3 .harness/bin/permitted.py:*)"]},
            "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
                {"type": "command",
                 "command": 'python3 "$CLAUDE_PROJECT_DIR/.harness/bin/hooked.py"'}]}]}}))
        # the three state names count as state only directly under the harness root
        (self.repo / "docs").mkdir()
        (self.repo / "docs" / "plan.md").write_text("see elsewhere\n")
        (self.root / "plan.md").write_text("see nobody\n")
        (self.root / "operator-rulings-2026-01-02.md").write_text("ruled\n")
        (self.root / "design-2026-01-05-x.md").write_text("dated\n")
        (self.root / "coordinator-decisions-ruling-2.md").write_text("appealed\n")
        lines = [_bash("2026-10-01T00:00:00Z", "grep -n x .harness/bin/readonly.py"),
                 _bash("2026-10-01T00:00:01Z", "cat .harness/bin/nobody.py"),
                 _bash("2026-10-01T00:00:02Z", "python3 .harness/bin/user.py"),
                 _bash("2026-12-20T00:00:00Z", "python3 .harness/bin/ran.py")]
        self.tr = self.root / "logs" / "transcript.jsonl"
        self.tr.write_text(
            json.dumps({"ts": "2026-07-01T00:00:00Z", "event": "SessionStart"}) + "\n"
            + "".join(lines))
        _git(self.repo, "init", "-q")
        _git(self.repo, "add", "-A")

    def tearDown(self):
        self.tmp.cleanup()

    def attic(self):
        return cc.attic_candidates(self.root, self.repo, NOW)

    def test_executed_is_not_idle(self):
        a = self.attic()
        names = [r["tool"] for r in a["movable"] + a["held"]]
        self.assertNotIn("ran.py", names)

    def test_only_read_is_idle_but_a_dated_record_naming_it_does_not_hold_it(self):
        a = self.attic()
        self.assertIn("readonly.py", [r["tool"] for r in a["movable"]])

    def test_imported_module_is_in_use(self):
        a = self.attic()
        self.assertNotIn("lib.py", [r["tool"] for r in a["movable"] + a["held"]])
        self.assertGreaterEqual(a["in_use_by_import"], 1)

    def test_named_by_a_spec_is_held_and_says_by_whom(self):
        a = self.attic()
        held = {r["tool"]: r["named_by"] for r in a["held"]}
        self.assertEqual(held.get("spec.py"), ["CLAUDE.md"])
        self.assertNotIn("spec.py", [r["tool"] for r in a["movable"]])

    def test_named_by_nobody_is_movable_and_only_that_and_the_read_one(self):
        a = self.attic()
        self.assertEqual(sorted(r["tool"] for r in a["movable"]),
                         ["nobody.py", "readonly.py", "user.py"])
        self.assertEqual([r["tool"] for r in a["held"]],
                         ["appealed.py", "dated.py", "designed.py", "elsewhere.py",
                          "permitted.py", "prec.py", "ruled.py", "spec.py"])

    def test_a_design_spec_or_a_precedent_naming_a_tool_holds_it(self):
        held = {r["tool"]: r["named_by"] for r in self.attic()["held"]}
        self.assertEqual(held["designed.py"], [".harness/design-T-9-x.md"])
        self.assertEqual(held["prec.py"], [".harness/precedents/PR-001.json"])

    def test_specs_with_a_date_or_a_ruling_name_still_hold_the_tool(self):
        held = {r["tool"]: r["named_by"] for r in self.attic()["held"]}
        self.assertEqual(held["ruled.py"], [".harness/operator-rulings-2026-01-02.md"])
        self.assertEqual(held["dated.py"], [".harness/design-2026-01-05-x.md"])
        self.assertEqual(held["appealed.py"], [".harness/coordinator-decisions-ruling-2.md"])

    def test_a_tool_a_hook_runs_is_in_use_but_a_permission_entry_is_not(self):
        a = self.attic()
        names = [r["tool"] for r in a["movable"] + a["held"]]
        self.assertNotIn("hooked.py", names)
        held = {r["tool"]: r["named_by"] for r in a["held"]}
        self.assertEqual(held["permitted.py"], [".claude/settings.json"])

    def test_state_names_only_count_as_state_under_the_harness_root(self):
        held = {r["tool"]: r["named_by"] for r in self.attic()["held"]}
        self.assertEqual(held["elsewhere.py"], ["docs/plan.md"])
        self.assertIn("nobody.py", [r["tool"] for r in self.attic()["movable"]])

    def test_an_untracked_spec_holds_the_tool(self):
        (self.repo / "NEW-SPEC.md").write_text("see nobody\n")
        held = {r["tool"]: r["named_by"] for r in self.attic()["held"]}
        self.assertEqual(held["nobody.py"], ["NEW-SPEC.md"])

    def test_a_short_transcript_says_how_many_days_it_covers(self):
        self.assertFalse(self.attic()["transcript_short"])  # 172 days
        self.tr.write_text(_bash("2026-12-01T00:00:00Z", "ls") +
                           _bash("2026-12-20T00:00:00Z", "ls"))
        b = self.attic()
        self.assertEqual(b["transcript_days"], 19)
        self.assertTrue(b["transcript_short"])

    def test_missing_transcript_is_not_available_not_a_guess(self):
        self.tr.unlink()
        a = self.attic()
        self.assertFalse(a["available"])
        self.assertIn("transcript", a["why"])


STUB_DESK = r'''
import json, sys
print(json.dumps({"decisions": [
  {"id": "D-001", "title": "t1", "question": "q1", "recommendation": "yes",
   "if_yes": "y1", "command": "run it", "created": "2026-12-14", "status": "open"},
  {"id": "D-002", "title": "t2", "question": "q2", "created": "2026-12-24", "status": "open"}],
  "problems": []}))
'''
STUB_SHARE = 'import json; print(json.dumps({"frontier_share_raw_tokens": 0.5, ' \
             '"band_frontier_share_raw_tokens": [0.53, 0.65]}))'
STUB_STATS = 'import json; print(json.dumps({"totals": {"raw": 30, "distinct": 10, ' \
             '"replay_factor": 3.0}}))'


class WaveClose(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.tmp.name) / "repo"
        self.root = self.repo / ".harness"
        (self.root / "bin").mkdir(parents=True)
        (self.root / "logs").mkdir()
        self.stubs = pathlib.Path(self.tmp.name) / "stubs"
        self.stubs.mkdir()
        (self.stubs / "operator_desk.py").write_text(STUB_DESK)
        (self.stubs / "token_share.py").write_text(STUB_SHARE)
        (self.stubs / "event_stats.py").write_text(STUB_STATS)
        (self.root / "logs" / "transcript.jsonl").write_text(_bash("2026-01-01T00:00:00Z", "ls")
                                                             + _bash("2026-12-24T00:00:00Z", "ls"))
        (self.root / "blackboard.json").write_text(json.dumps({"tasks": {
            "T-1": {"status": "open", "created_at": "2026-10-01T00:00:00Z"},
            "T-2": {"status": "open", "created_at": "2026-12-20T00:00:00Z"},
            "T-3": {"status": "review", "created_at": "2026-12-20T00:00:00Z"}}}))
        ev = [{"event": "task_handoff", "task": "T-1", "from_agent": "w", "ts": "a"},
              {"event": "task_updated", "task": "T-1", "status": "done", "agent": "v"},
              {"event": "task_handoff", "task": "T-2", "from_agent": "w", "ts": "b"},
              {"event": "task_updated", "task": "T-2", "status": "open", "agent": "v"}]
        (self.root / "logs" / "events.jsonl").write_text(
            "".join(json.dumps(e) + "\n" for e in ev + ev[:1]))
        _git(self.repo, "init", "-q")
        (self.repo / "new.txt").write_text("x")

    def tearDown(self):
        self.tmp.cleanup()

    def sheet(self):
        return cc.wave_close(self.root, self.repo, NOW, bindir=self.stubs)

    def test_sections_and_values(self):
        o = self.sheet()
        self.assertEqual(o["commits_ready"]["uncommitted"]["count"], 2)  # .harness/ and new.txt
        self.assertIsNone(o["commits_ready"]["not_pushed"]["upstream"])
        self.assertEqual(o["commits_ready"]["in_review"], ["T-3"])
        ids = {c["id"]: c for c in o["pendings"]["cards"]}
        self.assertEqual(ids["D-001"]["age_days"], 10)
        self.assertFalse(ids["D-001"]["missing_prepared_closure"])
        self.assertTrue(ids["D-002"]["missing_prepared_closure"])
        s = o["signals"]
        self.assertEqual(s["frontier_share"]["value"], 0.5)
        self.assertEqual(s["event_replay"]["value"], 3.0)
        h = s["handoffs"]
        self.assertEqual((h["handoffs"], h["verdicts"], h["sent_back"]), (2, 1, 1))
        self.assertEqual(s["old_items"]["old_tasks"], 1)
        self.assertEqual(s["old_items"]["oldest_item"], "T-1")

    def test_a_blackboard_whose_tasks_is_not_a_mapping_does_not_crash(self):
        for bad in ([1], 5, "x", None):
            (self.root / "blackboard.json").write_text(json.dumps({"tasks": bad}))
            o = self.sheet()
            self.assertEqual(o["commits_ready"]["in_review"], [])

    def test_the_handoff_line_says_when_the_log_was_read(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cc._render_wave(self.sheet())
        self.assertIn("read at", buf.getvalue())

    def test_a_missing_source_prints_not_available_with_the_reason(self):
        (self.root / "logs" / "events.jsonl").unlink()
        (self.stubs / "token_share.py").write_text("print('no json')")
        o = self.sheet()
        self.assertIsNone(o["signals"]["handoffs"]["value"])
        self.assertIsNone(o["signals"]["frontier_share"]["value"])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cc._render_wave(o)
        text = buf.getvalue()
        self.assertIn("verdicts per handoff: not available (logs/events.jsonl", text)
        self.assertIn("frontier share: not available", text)
        self.assertIn("MISSING PREPARED CLOSURE", text)
        self.assertIn("no upstream branch", text)

    def test_a_scalar_blackboard_does_not_crash(self):
        (self.root / "blackboard.json").write_text("5")
        o = self.sheet()
        self.assertIsNone(o["commits_ready"]["in_review"])

    def _text(self, o):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cc._render_wave(o)
        return buf.getvalue()

    def _board(self, tasks):
        (self.root / "blackboard.json").write_text(json.dumps({"tasks": tasks}))

    def test_a_board_without_advances_prints_nothing_about_them(self):
        o = self.sheet()
        self.assertIsNone(o["commits_ready"]["advances"])
        self.assertNotIn("advance start", self._text(o))

    def test_the_trial_count_and_the_unapproved_early_files(self):
        adv = lambda at, out, **k: dict({"by": "w", "at": at, "bases": ["T-1"],
                                         "outcome": out, "settled_at": None}, **k)
        self._board({
            "T-1": {"status": "review"},
            "T-2": {"status": "review", "files": ["a.py", "b.py"],
                    "advances": [adv("2026-12-25T01:00:00Z", None)]},
            "T-3": {"status": "open", "files": ["c.py"],
                    "advances": [adv("2026-12-25T02:00:00Z", "false")]},
            "T-4": {"status": "done", "files": ["d.py"],
                    "advances": [adv("2026-12-25T03:00:00Z", "held")]},
            "T-5": {"status": "claimed", "files": ["e.py"],
                    "advances": [adv("2026-12-25T04:00:00Z", "replaced"),
                                 adv("2026-12-25T05:00:00Z", None)]},
            "T-6": {"status": "claimed", "files": ["f.py"],
                    "advances": [adv("2026-12-25T06:00:00Z", "false")]}})
        a = self.sheet()["commits_ready"]["advances"]
        self.assertEqual((a["started"], a["false"], a["limit"], a["of"]), (5, 2, 3, 20))
        self.assertFalse(a["trial_failed"])
        self.assertEqual(sorted(a["unapproved_early_work"]), ["T-2", "T-3", "T-5"])
        self.assertEqual(a["unapproved_early_work"]["T-3"]["state"], "returned")
        text = self._text(self.sheet())
        self.assertIn("advance start trial: 5 started, 2 false, limit 3 of 20", text)
        self.assertIn("T-2 (live): a.py, b.py", text)
        self.assertNotIn("d.py", text)
        self.assertNotIn("f.py", text)

    def test_the_trial_stops_at_twenty_and_can_fail(self):
        tasks = {"T-%d" % i: {"status": "done", "advances": [
            {"at": "2026-12-25T%02d:00:00Z" % i, "outcome": "false" if i < 4 else "held"}]}
            for i in range(21)}
        tasks["T-late"] = {"status": "done", "advances": [
            {"at": "2026-12-26T00:00:00Z", "outcome": "false"}]}
        self._board(tasks)
        a = self.sheet()["commits_ready"]["advances"]
        self.assertEqual((a["started"], a["false"], a["trial_failed"]), (20, 4, True))

    def test_the_advance_block_is_in_json(self):
        self._board({"T-2": {"status": "claimed", "files": ["a.py"],
                             "advances": [{"at": "x", "outcome": None}]}})
        r = subprocess.run([sys.executable, str(BIN_DIR / "close_checks.py"), "--root",
                            str(self.root), "--json", "wave-close"], capture_output=True,
                           text=True, cwd=self.tmp.name)
        self.assertIn("T-2", json.loads(r.stdout)["commits_ready"]["advances"]
                      ["unapproved_early_work"])

    def test_a_missing_or_non_object_blackboard_says_so_but_cards_are_still_counted(self):
        bare = self.repo / "bare-root"
        (bare / "logs").mkdir(parents=True)
        cases = [(lambda: cc.wave_close(bare, self.repo, NOW, bindir=self.stubs),
                  "blackboard.json is missing")]
        for body in ("5", "[1]"):
            def run(body=body):
                (self.root / "blackboard.json").write_text(body)
                return self.sheet()
            cases.append((run, "blackboard.json is not an object"))
        for run, why in cases:
            o = run()
            g = o["signals"]["old_items"]
            self.assertIsNone(g["old_tasks"])
            self.assertEqual(g["open_cards"], 2)
            text = self._text(o)
            self.assertIn("in review: not available ({})".format(why), text)
            self.assertIn("older than 30 days: not available ({}) tasks, 0 cards".format(why),
                          text)
            self.assertIn("of not available open tasks and 2 open cards", text)

    def test_a_command_prints_byte_for_byte_one_sheet_line_per_command_line(self):
        long = "python3 x.py --flag " + "very-long-argument " * 12 + "end"
        three = 'echo "a b"\ngit -c k=v tag -s t -m "SHA256:X"\ngit push origin t'
        for cmd in (long, three):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                cc._print_command(cmd)
            lines = buf.getvalue().split("\n")
            self.assertEqual(lines[1:-1], ["      " + l for l in cmd.split("\n")])
            self.assertEqual(len(lines), len(cmd.split("\n")) + 2)

    def test_no_open_items_prints_none_not_Noned(self):
        (self.root / "blackboard.json").write_text(json.dumps({"tasks": {}}))
        (self.stubs / "operator_desk.py").write_text(
            'import json; print(json.dumps({"decisions": [], "problems": []}))')
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cc._render_wave(self.sheet())
        self.assertIn("oldest none", buf.getvalue())
        self.assertNotIn("None", buf.getvalue())

    def test_frontier_share_is_not_available_for_a_root_that_is_not_this_checkout(self):
        d = cc.sig_frontier(self.root, None)
        self.assertIsNone(d["value"])
        self.assertIn("--root", d["why"])

    def test_the_sheet_carries_no_verdict_field_anywhere(self):
        banned = {"ok", "passed", "pass", "fail", "failed", "clean", "verdict", "status"}

        def keys(x):
            if isinstance(x, dict):
                for k, v in x.items():
                    yield k
                    yield from keys(v)
            elif isinstance(x, list):
                for v in x:
                    yield from keys(v)
        self.assertFalse(banned & set(keys(self.sheet())))

    def test_it_writes_nothing(self):
        before = sorted(p.relative_to(self.tmp.name) for p in pathlib.Path(self.tmp.name)
                        .rglob("*") if ".git" not in p.parts)
        self.sheet()
        after = sorted(p.relative_to(self.tmp.name) for p in pathlib.Path(self.tmp.name)
                       .rglob("*") if ".git" not in p.parts)
        self.assertEqual(before, after)


class WaveCloseCli(unittest.TestCase):
    """The real CLI against a temporary root, never the live .harness."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.tmp.name)
        self.root = self.repo / ".harness"
        for d in ("bin", "logs", "decisions"):
            (self.root / d).mkdir(parents=True)
        (self.root / "logs" / "transcript.jsonl").write_text(_bash("2026-12-24T00:00:00Z", "ls"))
        _git(self.repo, "init", "-q")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(BIN_DIR / "close_checks.py"), "--root",
                               str(self.root)] + list(args), capture_output=True, text=True,
                              cwd=self.tmp.name)

    def test_prints_the_sheet_and_exits_0(self):
        r = self.run_cli("wave-close")
        self.assertEqual(r.returncode, 0, r.stderr)
        for head in ("1. COMMITS READY", "2. PENDINGS", "3. ATTIC", "4. SIGNALS"):
            self.assertIn(head, r.stdout)

    def test_json_is_accepted_before_and_after_the_verb(self):
        for args in (("--json", "wave-close"), ("wave-close", "--json")):
            r = self.run_cli(*args)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("signals", json.loads(r.stdout))

    def test_a_broken_blackboard_still_exits_0(self):
        (self.root / "blackboard.json").write_text('{"tasks": [1]}')
        self.assertEqual(self.run_cli("wave-close").returncode, 0)


if __name__ == "__main__":
    unittest.main()
