"""T-522: advance start, a dependent task starts on the hand-off of its base, on trial.
Spec: .harness/design-T-522-advance-start.md; authority: card C of
.harness/operator-rulings-2026-12-25.md.

Each test drives the real CLIs by subprocess over a throwaway tree (the style of
test_claim_locks.py): nothing here touches the live board, locks or events.

The world of most tests: T-a is handed off and in review (the base), T-b is open and
depends on T-a, and three finished tasks carry an approved first verdict (the streak).
"""
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

from test_dispatch_token_wiring import scratch_tree, task, run  # noqa: E402
from test_claim_locks import (board, save_board, live_locks, events, out, claim)  # noqa: E402

BB = "blackboard.py"
HANDOFF = {"to_role": "verifier", "from": "producer", "note": "n", "ts": "2026-12-01T00:00:00Z"}
CASCADE = "refused (cascade gate): T-b depends on unfinished task(s): T-a. "


def verdict(outcome, n):
    return {"outcome": outcome, "ts": "2026-12-01T00:00:{:02d}Z".format(n)}


def streak_tasks(outcomes=("approved", "approved", "approved")):
    tasks = {}
    for i, o in enumerate(outcomes):
        t = task("e", status="done")
        t["first_verdict"] = verdict(o, i)
        tasks["S-{}".format(i)] = t
    return tasks


def world(test, *, streak=("approved",) * 3, base_files=("src/base.py",), b_files=("src/b.py",),
          b_role="worker", extra=None, base_status="review"):
    tasks = streak_tasks(streak)
    a = task("e", status=base_status)
    a["handoff"] = dict(HANDOFF)
    a["files"] = list(base_files)
    b = task("e", role=b_role)
    b["depends_on"] = ["T-a"]
    b["files"] = list(b_files)
    tasks["T-a"], tasks["T-b"] = a, b
    tasks.update(extra or {})
    return scratch_tree(test, tasks)


def set_task(root, tid, **fields):
    bb = board(root)
    bb["tasks"][tid].update(fields)
    save_board(root, bb)


def seed_advances(root, outcomes):
    """A finished task S-adv holding one advance per outcome, oldest first."""
    bb = board(root)
    t = task("e", status="done")
    t["advances"] = [{"by": "x", "at": "2026-11-01T00:00:{:02d}Z".format(i), "bases": ["T-a"],
                      "outcome": o, "settled_at": None} for i, o in enumerate(outcomes)]
    bb["tasks"]["S-adv"] = t
    save_board(root, bb)


def expired():
    return (datetime.now(timezone.utc) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")


def expire_lease(root, tid):
    """The lease and its locks end together, as they do in real time."""
    set_task(root, tid, claim_expires_at=expired())
    for lp in (root / ".harness" / "locks").glob("*.lock"):
        d = json.loads(lp.read_text())
        d["acquired_at"] = "2026-12-01T00:00:00Z"
        d["ttl_seconds"] = 60
        lp.write_text(json.dumps(d))


def advance(root, agent="w"):
    return claim(root, "T-b", agent)


def verdict_cmd(root, tid, status, *extra, agent="judge"):
    return run(root, BB, "update", tid, "--agent", agent, "--status", status, *extra)


class Refusals(unittest.TestCase):
    def refused(self, root):
        r = advance(root)
        self.assertNotEqual(r.returncode, 0, out(r))
        self.assertEqual(board(root)["tasks"]["T-b"]["status"], "open")
        self.assertEqual(live_locks(root), {})
        return out(r)

    def test_reason1_base_not_handed_off_gives_the_plain_cascade_text(self):
        root = world(self)
        set_task(root, "T-a", status="open", handoff=None)
        text = self.refused(root)
        self.assertEqual(text.strip(), (CASCADE + "Delegation is dependency-gated — claim an "
                         "unblocked task instead: `python3 .harness/bin/blackboard.py next "
                         "--agent w`").strip())
        self.assertNotIn("advance start", text)

    def test_reason1_base_held_by_its_own_producer_is_not_handed_off(self):
        root = world(self)
        set_task(root, "T-a", status="in_progress", claimed_by="producer")
        self.assertNotIn("advance start", self.refused(root))

    def test_reason2_permission_off(self):
        root = world(self, streak=("approved", "returned", "approved"))
        text = self.refused(root)
        self.assertTrue(text.startswith(CASCADE))
        self.assertIn("\nadvance start: not allowed: the permission is off", text)

    def test_reason3_a_review_never_starts_early(self):
        root = world(self, b_role="verifier")
        self.assertIn("advance start: not allowed: a review never starts early", self.refused(root))

    def test_reason4_one_step_only(self):
        root = world(self)
        bb = board(root)
        c = task("e")
        c["depends_on"] = ["T-b"]
        c["files"] = ["src/c.py"]
        bb["tasks"]["T-c"] = c
        save_board(root, bb)
        r = claim(root, "T-c", "w")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("advance start", out(r))  # T-b is not handed off: plain text
        set_task(root, "T-b", status="review", handoff=dict(HANDOFF))
        r = claim(root, "T-c", "w")
        self.assertIn("advance start: not allowed: T-b has unmet bases of its own", out(r))

    def test_reason5_no_declared_file(self):
        root = world(self, b_files=())
        self.assertIn("advance start: not allowed: the task declares no file", self.refused(root))

    def test_reason5_file_shared_with_the_base(self):
        root = world(self, b_files=("src/base.py",))
        self.assertIn("advance start: not allowed: 'src/base.py' is also a file or artifact of T-a",
                      self.refused(root))

    def test_reason5_file_that_is_an_artifact_of_the_base(self):
        root = world(self, base_files=())
        set_task(root, "T-a", artifacts=["src/b.py"])
        self.assertIn("'src/b.py' is also a file or artifact of T-a", self.refused(root))

    def test_reason5_file_added_on_the_claim_line_counts_too(self):
        root = world(self, b_files=())
        r = claim(root, "T-b", "w", "--file", "src/base.py")
        self.assertIn("is also a file or artifact of T-a", out(r))
        self.assertEqual(board(root)["tasks"]["T-b"]["status"], "open")

    def test_reason6_signed_or_append_only_registers(self):
        for f in (".harness/trust/root.pub", ".harness/keys/k", ".harness/constitutional/c.json",
                  ".harness/rulings/r.json", ".harness/operator-rulings-2026-12-25.md",
                  ".harness/decisions/d.md", ".harness/acts/a.json"):
            with self.subTest(f=f):
                root = world(self, b_files=(f,))
                self.assertIn("advance start: not allowed: '{}' is in a signed or append-only "
                              "register".format(f), self.refused(root))

    def test_reason6_path_spellings_do_not_bypass_the_register(self):
        for f in ("x/../.harness/keys/k", ".harness/Trust/k", "./.harness/warrants/w",
                  ".harness/OPERATOR-rulings-2026-12-25.md", "../outside.txt", "/abs/.harness/trust/k"):
            with self.subTest(f=f):
                root = world(self, b_files=(f,))
                self.assertIn("advance start: not allowed", self.refused(root))

    def test_reason6_other_harness_files_are_fine(self):
        root = world(self, b_files=(".harness/tests/test_x.py",))
        self.assertEqual(advance(root).returncode, 0)


class Permission(unittest.TestCase):
    def allowed(self, root):
        return advance(root).returncode == 0

    def test_fewer_than_three_first_verdicts_means_no_permission(self):
        self.assertFalse(self.allowed(world(self, streak=("approved", "approved"))))

    def test_three_approvals_switch_it_on(self):
        self.assertTrue(self.allowed(world(self)))

    def test_a_return_switches_it_off_and_three_approvals_after_it_switch_it_on(self):
        self.assertFalse(self.allowed(world(self, streak=("approved", "approved", "returned"))))
        self.assertTrue(self.allowed(world(self, streak=("returned", "approved", "approved",
                                                         "approved"))))

    def test_a_return_older_than_the_last_three_does_not_count(self):
        self.assertTrue(self.allowed(world(self, streak=("returned", "approved", "approved",
                                                         "approved"))))

    def test_first_verdict_is_written_once_by_real_updates(self):
        root = world(self, extra={"T-x": dict(task("e", status="review"), handoff=dict(HANDOFF))})
        self.assertEqual(verdict_cmd(root, "T-x", "open").returncode, 0)
        self.assertEqual(board(root)["tasks"]["T-x"]["first_verdict"]["outcome"], "returned")
        set_task(root, "T-x", status="review", handoff=dict(HANDOFF))
        self.assertEqual(verdict_cmd(root, "T-x", "done").returncode, 0)
        self.assertEqual(board(root)["tasks"]["T-x"]["first_verdict"]["outcome"], "returned")
        self.assertEqual(verdict_cmd(root, "T-a", "done").returncode, 0)
        self.assertEqual(board(root)["tasks"]["T-a"]["first_verdict"]["outcome"], "approved")

    def test_a_close_by_override_writes_no_first_verdict(self):
        root = world(self)
        r = run(root, BB, "update", "T-a", "--agent", "producer", "--status", "done",
                "--override-producer-check", "--note", "own work")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertNotIn("first_verdict", board(root)["tasks"]["T-a"])

    def test_a_verifier_execute_close_writes_none(self):
        t = task("e", role="verifier")
        root = world(self, extra={"T-v": t})
        self.assertEqual(verdict_cmd(root, "T-v", "done").returncode, 0)
        self.assertNotIn("first_verdict", board(root)["tasks"]["T-v"])

    def test_trial_fails_on_the_fourth_false_inside_the_first_twenty(self):
        root = world(self)
        seed_advances(root, ["held"] * 5 + ["false", "false", "false"] + ["held"] * 5 + ["false"])
        r = advance(root)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("trial failed: 4 of the first 20 early starts were false (limit 3)", out(r))

    def test_three_false_in_the_trial_still_allow(self):
        root = world(self)
        seed_advances(root, ["false"] * 3 + ["held"] * 10)
        self.assertEqual(advance(root).returncode, 0)

    def test_a_fourth_false_after_the_twentieth_does_not_switch_it_off(self):
        root = world(self)
        seed_advances(root, ["false"] * 3 + ["held"] * 17 + ["false"])
        self.assertEqual(advance(root).returncode, 0)

    def test_the_trial_window_is_the_first_twenty_not_the_last_twenty(self):
        root = world(self)
        # first 20: 3 false, permission stays ON; the last 20 would hold 6 false.
        seed_advances(root, ["held"] * 3 + ["false"] * 3 + ["held"] * 14 + ["false"] * 4)
        self.assertEqual(advance(root).returncode, 0)

    def test_replaced_advances_are_left_out_of_the_trial(self):
        root = world(self)
        seed_advances(root, ["false"] * 3 + ["replaced"] * 5 + ["held"] * 14 + ["false"])
        # 3 false + 14 held + 1 false = 18 counted, 4 false: off. Without the replaced, same.
        self.assertNotEqual(advance(root).returncode, 0)
        root = world(self)
        seed_advances(root, ["false"] * 3 + ["replaced"] * 10 + ["held"] * 10 + ["false"])
        # 3 + 10 held fill the first 13; false is #14 of the counted window: off.
        self.assertNotEqual(advance(root).returncode, 0)
        root = world(self)
        seed_advances(root, ["false"] * 3 + ["held"] * 17 + ["replaced"] + ["false"])
        # the replaced one does not push the last false into the window of 20 either: 21st.
        self.assertEqual(advance(root).returncode, 0)


class TheAdvanceClaim(unittest.TestCase):
    def test_claim_takes_locks_and_prints_the_message(self):
        root = world(self)
        r = advance(root)
        self.assertEqual(r.returncode, 0, out(r))
        self.assertEqual(sorted(live_locks(root)), ["src/b.py"])
        text = out(r)
        self.assertIn("ADVANCE START: T-b rests on T-a, which is still in review.", text)
        self.assertIn("Write only the declared files. Do not push, delete, sign or send anything.",
                      text)
        self.assertIn("Hand off when ready. Nobody can review it before T-a is done. "
                      "If T-a is returned, stop: this task goes back to open.", text)
        t = board(root)["tasks"]["T-b"]
        self.assertEqual((t["status"], t["claimed_by"]), ("claimed", "w"))
        self.assertEqual(len(t["advances"]), 1)
        self.assertEqual((t["advances"][0]["by"], t["advances"][0]["bases"],
                          t["advances"][0]["outcome"]), ("w", ["T-a"], None))
        self.assertEqual(len(events(root, "advance_started")), 1)

    def test_a_plain_claim_has_no_advance(self):
        root = world(self, base_status="done")
        r = advance(root)
        self.assertEqual(r.returncode, 0, out(r))
        self.assertNotIn("ADVANCE", out(r))
        self.assertNotIn("advances", board(root)["tasks"]["T-b"])

    def test_busy_file_refuses_the_advance_and_records_nothing(self):
        root = world(self)
        run(root, "lock.py", "acquire", "src/b.py", "--holder", "other", "--task", "T-z")
        r = advance(root)
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("advances", board(root)["tasks"]["T-b"])

    def test_the_replaced_advance(self):
        root = world(self)
        self.assertEqual(advance(root, "w1").returncode, 0)
        expire_lease(root, "T-b")
        self.assertEqual(advance(root, "w2").returncode, 0)
        adv = board(root)["tasks"]["T-b"]["advances"]
        self.assertEqual([a["outcome"] for a in adv], ["replaced", None])
        self.assertEqual([a["by"] for a in adv], ["w1", "w2"])
        self.assertTrue(adv[0]["settled_at"])


class ClosingInOrder(unittest.TestCase):
    def advanced_and_handed_off(self, **kw):
        root = world(self, **kw)
        self.assertEqual(advance(root).returncode, 0)
        r = run(root, BB, "handoff", "T-b", "--agent", "w", "--to-role", "verifier", "--note", "n")
        self.assertEqual(r.returncode, 0, out(r))
        return root

    def test_a_review_task_with_unmet_bases_is_not_claimable(self):
        root = self.advanced_and_handed_off()
        r = claim(root, "T-b", "judge")
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(out(r).startswith(CASCADE))
        self.assertEqual(board(root)["tasks"]["T-b"]["status"], "review")
        st = run(root, BB, "status").stdout
        self.assertIn("gated (cascade): T-b waits for T-a", st)
        self.assertNotIn("claimable now: T-b", st)
        nx = run(root, BB, "next", "--agent", "judge", "--role", "verifier")
        self.assertNotIn("T-b", nx.stdout.split("phase-b")[0])

    def test_done_is_refused_in_review_and_goes_through_after_the_base(self):
        root = self.advanced_and_handed_off()
        r = verdict_cmd(root, "T-b", "done")
        self.assertIn("cascade gate", out(r))
        self.assertEqual(verdict_cmd(root, "T-a", "done").returncode, 0)
        self.assertEqual(claim(root, "T-b", "judge").returncode, 0)
        self.assertEqual(verdict_cmd(root, "T-b", "done").returncode, 0)

    def test_a_third_party_cannot_overwrite_the_handoff_of_early_work(self):
        root = self.advanced_and_handed_off()
        r = run(root, BB, "handoff", "T-b", "--agent", "Z", "--to-role", "verifier", "--note", "x")
        self.assertNotEqual(r.returncode, 0, out(r))
        self.assertEqual(board(root)["tasks"]["T-b"]["handoff"]["from"], "w")
        r = verdict_cmd(root, "T-b", "failed", agent="Z")
        self.assertNotEqual(r.returncode, 0, out(r))
        self.assertEqual(board(root)["tasks"]["T-b"]["status"], "review")
        r = run(root, BB, "handoff", "T-b", "--agent", "w", "--to-role", "verifier", "--note", "again")
        self.assertEqual(r.returncode, 0, out(r))

    def test_side_door_update_claimed_on_open_is_refused(self):
        root = world(self)
        for status in ("claimed", "in_progress"):
            r = run(root, BB, "update", "T-b", "--agent", "w", "--status", status)
            self.assertNotEqual(r.returncode, 0)
            self.assertTrue(out(r).startswith(CASCADE))
        self.assertEqual(board(root)["tasks"]["T-b"]["status"], "open")

    def test_side_door_handoff_from_open_is_refused(self):
        root = world(self)
        r = run(root, BB, "handoff", "T-b", "--agent", "w", "--to-role", "verifier")
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(out(r).startswith(CASCADE))
        self.assertEqual(board(root)["tasks"]["T-b"]["status"], "open")

    def test_update_review_then_handoff_is_not_a_side_door(self):
        root = world(self, streak=("approved", "returned", "approved"))  # permission off
        r = run(root, BB, "update", "T-b", "--agent", "w", "--status", "review")
        self.assertNotEqual(r.returncode, 0, out(r))
        self.assertTrue(out(r).startswith(CASCADE), out(r))
        r = run(root, BB, "handoff", "T-b", "--agent", "w", "--to-role", "verifier", "--note", "x")
        self.assertNotEqual(r.returncode, 0, out(r))
        t = board(root)["tasks"]["T-b"]
        self.assertEqual((t["status"], t.get("handoff"), t.get("advances")), ("open", None, None))

    def test_update_review_on_blocked_is_refused_for_the_holder_too(self):
        root = world(self)
        self.assertEqual(advance(root).returncode, 0)
        self.assertEqual(verdict_cmd(root, "T-b", "blocked", agent="w").returncode, 0)
        r = run(root, BB, "update", "T-b", "--agent", "w", "--status", "review")
        self.assertNotEqual(r.returncode, 0, out(r))
        self.assertEqual(board(root)["tasks"]["T-b"]["status"], "blocked")

    def test_handoff_of_a_review_task_without_handoff_record_needs_the_advance(self):
        root = world(self)
        set_task(root, "T-b", status="review")  # reached without a hand-off record
        r = run(root, BB, "handoff", "T-b", "--agent", "w", "--to-role", "verifier")
        self.assertNotEqual(r.returncode, 0, out(r))
        self.assertTrue(out(r).startswith(CASCADE), out(r))
        self.assertIsNone(board(root)["tasks"]["T-b"].get("handoff"))

    def test_side_doors_on_a_blocked_task(self):
        root = world(self)
        set_task(root, "T-b", status="blocked", claimed_by="w", claim_expires_at=expired())
        r = run(root, BB, "update", "T-b", "--agent", "w", "--status", "in_progress")
        self.assertTrue(out(r).startswith(CASCADE), out(r))
        r = run(root, BB, "handoff", "T-b", "--agent", "w", "--to-role", "verifier")
        self.assertTrue(out(r).startswith(CASCADE), out(r))
        self.assertEqual(board(root)["tasks"]["T-b"]["status"], "blocked")

    def test_the_holder_of_the_live_advance_cannot_resume_by_update_only_by_claim(self):
        root = world(self)
        self.assertEqual(advance(root).returncode, 0)
        self.assertEqual(verdict_cmd(root, "T-b", "blocked", agent="w").returncode, 0)
        for status in ("claimed", "in_progress"):
            r = run(root, BB, "update", "T-b", "--agent", "w", "--status", status)
            self.assertNotEqual(r.returncode, 0, out(r))
            self.assertTrue(out(r).startswith(CASCADE), out(r))
            self.assertIn("the way back in is claim", out(r))
            self.assertEqual(board(root)["tasks"]["T-b"]["status"], "blocked")

    def test_the_holder_of_the_live_advance_on_an_open_task_goes_back_in_by_claim(self):
        root = world(self)
        self.assertEqual(advance(root).returncode, 0)
        expire_lease(root, "T-b")
        run(root, BB, "status")  # the lease ended: T-b is open, the advance still live
        self.assertEqual(board(root)["tasks"]["T-b"]["status"], "open")
        r = run(root, BB, "update", "T-b", "--agent", "w", "--status", "in_progress")
        self.assertNotEqual(r.returncode, 0, out(r))
        self.assertIn("the way back in is claim", out(r))
        r = claim(root, "T-b", "w")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertEqual(board(root)["tasks"]["T-b"]["status"], "claimed")
        self.assertEqual(sorted(live_locks(root)), ["src/b.py"])

    def test_the_holder_of_the_live_advance_cannot_leave_review_by_update(self):
        root = world(self)
        self.assertEqual(advance(root).returncode, 0)
        run(root, BB, "handoff", "T-b", "--agent", "w", "--to-role", "verifier")
        r = run(root, BB, "update", "T-b", "--agent", "w", "--status", "in_progress")
        self.assertNotEqual(r.returncode, 0, out(r))
        self.assertIn("the way back in is claim", out(r))
        self.assertEqual(board(root)["tasks"]["T-b"]["status"], "review")

    def test_a_task_already_in_progress_whose_base_was_reopened_is_left_alone(self):
        root = world(self, base_status="done")
        self.assertEqual(advance(root).returncode, 0)
        set_task(root, "T-a", status="open", handoff=None)
        r = run(root, BB, "update", "T-b", "--agent", "w", "--status", "in_progress")
        self.assertEqual(r.returncode, 0, out(r))

    def test_hand_off_after_the_lease_expired(self):
        root = world(self)
        self.assertEqual(advance(root).returncode, 0)
        expire_lease(root, "T-b")
        run(root, BB, "status")  # expiry runs on every command: T-b is open again
        self.assertEqual(board(root)["tasks"]["T-b"]["status"], "open")
        self.assertEqual(live_locks(root), {})
        r = run(root, BB, "handoff", "T-b", "--agent", "w", "--to-role", "verifier")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertEqual(board(root)["tasks"]["T-b"]["status"], "review")
        r = run(root, BB, "handoff", "T-b", "--agent", "someone-else", "--to-role", "verifier")
        self.assertNotEqual(r.returncode, 0)  # T-522: early work in review keeps its producer's hand-off


class Settling(unittest.TestCase):
    def two_bases(self):
        root = world(self)
        bb = board(root)
        c = task("e", status="review")
        c["handoff"] = dict(HANDOFF)
        c["files"] = ["src/c.py"]
        bb["tasks"]["T-c"] = c
        bb["tasks"]["T-b"]["depends_on"] = ["T-a", "T-c"]
        save_board(root, bb)
        r = advance(root)
        self.assertEqual(r.returncode, 0)
        self.assertIn("T-b rests on T-a, T-c, which are still in review", out(r))
        return root

    def adv(self, root):
        return board(root)["tasks"]["T-b"]["advances"][-1]

    def test_held_with_one_base(self):
        root = world(self)
        advance(root)
        r = verdict_cmd(root, "T-a", "done")
        self.assertIn("advance start: T-b on T-a settled as held.", out(r))
        self.assertEqual(self.adv(root)["outcome"], "held")
        self.assertEqual(self.adv(root)["settled_at"] is not None, True)
        self.assertEqual(events(root, "advance_settled")[0]["outcome"], "held")
        self.assertEqual(board(root)["tasks"]["T-b"]["status"], "claimed")

    def test_held_with_two_bases_waits_for_the_second(self):
        root = self.two_bases()
        self.assertEqual(self.adv(root)["bases"], ["T-a", "T-c"])
        verdict_cmd(root, "T-a", "done")
        self.assertIsNone(self.adv(root)["outcome"])
        verdict_cmd(root, "T-c", "done")
        self.assertEqual(self.adv(root)["outcome"], "held")

    def test_false_with_one_base_sends_the_task_back_to_open_and_keeps_the_locks(self):
        root = world(self)
        advance(root)
        run(root, BB, "handoff", "T-b", "--agent", "w", "--to-role", "verifier")
        # lock taken by hand after the hand-off must stay too
        run(root, "lock.py", "acquire", "src/extra.py", "--holder", "w", "--task", "T-b")
        r = verdict_cmd(root, "T-a", "open")
        self.assertIn("advance start: T-b on T-a settled as false.", out(r))
        t = board(root)["tasks"]["T-b"]
        self.assertEqual((t["status"], t["claimed_by"], t["claim_expires_at"], t["handoff"]),
                         ("open", None, None, None))
        self.assertEqual(t["advances"][-1]["outcome"], "false")
        self.assertNotIn("first_verdict", t)
        self.assertIn("src/extra.py", live_locks(root))
        note = json.loads((root / ".harness/tasks/T-b.json").read_text())["notes"][-1]["note"]
        self.assertIn("T-a was returned", note)
        self.assertIn("src/b.py", note)
        self.assertEqual(board(root)["tasks"]["T-a"]["first_verdict"]["outcome"], "returned")

    def test_false_keeps_the_locks_of_a_claimed_task(self):
        root = world(self)
        advance(root)
        verdict_cmd(root, "T-a", "failed")
        self.assertEqual(sorted(live_locks(root)), ["src/b.py"])
        t = board(root)["tasks"]["T-b"]
        self.assertEqual((t["status"], t["claimed_by"]), ("open", None))
        self.assertEqual(t["advances"][-1]["outcome"], "false")

    def test_false_with_two_bases_on_the_first_return(self):
        root = self.two_bases()
        verdict_cmd(root, "T-c", "open")
        self.assertEqual(self.adv(root)["outcome"], "false")
        self.assertEqual(board(root)["tasks"]["T-b"]["status"], "open")
        self.assertEqual(len(events(root, "advance_settled")), 1)

    def test_a_refusal_after_a_false_start_names_the_base_and_the_release_command(self):
        root = world(self)
        advance(root)
        verdict_cmd(root, "T-a", "open")
        for argv in (("update", "T-b", "--agent", "w", "--status", "in_progress"),
                     ("handoff", "T-b", "--agent", "w", "--to-role", "verifier"),
                     ("claim", "T-b", "--agent", "w")):
            r = run(root, BB, *argv)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("turned out false: T-a was returned", out(r))
            self.assertIn("python3 .harness/bin/lock.py release src/b.py --holder w", out(r))

    def test_closing_the_base_by_failure_with_no_advance_does_nothing_extra(self):
        root = world(self)
        r = verdict_cmd(root, "T-a", "failed")
        self.assertNotIn("advance start", out(r))
        self.assertEqual(events(root, "advance_settled"), [])


class StatusLines(unittest.TestCase):
    def test_on_with_a_candidate(self):
        root = world(self)
        st = run(root, BB, "status").stdout
        self.assertIn("advance start: ON (last 3 first verdicts approved; trial: 0 started, "
                      "0 false, limit 3 of 20)", st)
        self.assertIn("may start early: T-b on T-a", st)

    def test_off_names_the_reason_and_lists_no_candidate(self):
        root = world(self, streak=("approved", "approved"))
        st = run(root, BB, "status").stdout
        self.assertIn("advance start: OFF (fewer than 3 first verdicts so far (2);", st)
        self.assertNotIn("may start early", st)

    def test_counts_follow_the_advances(self):
        root = world(self)
        seed_advances(root, ["false", "held", "replaced"])
        st = run(root, BB, "status").stdout
        self.assertIn("trial: 2 started, 1 false, limit 3 of 20", st)

    def test_no_candidate_when_the_base_is_not_handed_off(self):
        root = world(self)
        set_task(root, "T-a", handoff=None, status="open")
        self.assertNotIn("may start early", run(root, BB, "status").stdout)

    def test_a_started_advance_is_no_longer_a_candidate(self):
        root = world(self)
        advance(root)
        self.assertNotIn("may start early", run(root, BB, "status").stdout)


if __name__ == "__main__":
    unittest.main()


class EarlyReturnAndCase(unittest.TestCase):
    def handed_off_advance(self, **kw):
        root = world(self, **kw)
        self.assertEqual(advance(root).returncode, 0)
        r = run(root, BB, "handoff", "T-b", "--agent", "w", "--to-role", "verifier", "--note", "n")
        self.assertEqual(r.returncode, 0, out(r))
        return root

    def test_a_third_party_cannot_return_early_work(self):
        for status in ("open", "failed"):
            root = self.handed_off_advance()
            r = verdict_cmd(root, "T-b", status, agent="random", )
            self.assertNotEqual(r.returncode, 0, out(r))
            self.assertIn("cascade gate", out(r))
            b = board(root)["tasks"]["T-b"]
            self.assertEqual(b["status"], "review")
            self.assertNotIn("first_verdict", b)
            self.assertIsNone(b["advances"][-1]["outcome"])
            self.assertIn("advance start: ON", run(root, BB, "status").stdout)

    def test_the_producer_may_withdraw_and_it_is_not_a_first_verdict(self):
        root = self.handed_off_advance()
        r = verdict_cmd(root, "T-b", "open", agent="w")
        self.assertEqual(r.returncode, 0, out(r))
        b = board(root)["tasks"]["T-b"]
        self.assertEqual(b["status"], "open")
        self.assertNotIn("first_verdict", b)
        self.assertIn("advance start: ON", run(root, BB, "status").stdout)

    def test_a_producer_withdrawing_a_handoff_writes_no_verdict_with_or_without_an_advance(self):
        # without an advance: the base is done, so the hand-off is plain
        root = world(self, base_status="done")
        r = run(root, BB, "claim", "T-b", "--agent", "w")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertEqual(run(root, BB, "handoff", "T-b", "--agent", "w", "--to-role",
                             "verifier", "--note", "n").returncode, 0)
        self.assertEqual(verdict_cmd(root, "T-b", "open", agent="w").returncode, 0)
        self.assertNotIn("first_verdict", board(root)["tasks"]["T-b"])
        # a different agent returning it is a verdict
        root = world(self, base_status="done")
        claim(root, "T-b", "w")
        run(root, BB, "handoff", "T-b", "--agent", "w", "--to-role", "verifier", "--note", "n")
        self.assertEqual(verdict_cmd(root, "T-b", "open", agent="judge").returncode, 0)
        self.assertEqual(board(root)["tasks"]["T-b"]["first_verdict"]["outcome"], "returned")

    def test_claude_and_gemini_spec_files_are_not_discardable_at_any_depth_and_case(self):
        for f in ("claude.md", "CLAUDE.md", "gemini.md", "sub/dir/Gemini.MD", "./x/../a/Claude.md",
                  ".harness/harness-rules.md", ".Harness/Harness-Rules.MD"):
            with self.subTest(f=f):
                root = world(self, b_files=(f,))
                self.assertIn("advance start: not allowed", out(advance(root)))
                self.assertEqual(board(root)["tasks"]["T-b"]["status"], "open")
        root = world(self, b_files=("notes/claude.md.txt",))
        self.assertEqual(advance(root).returncode, 0)

    def test_own_files_check_ignores_case_and_sees_folders(self):
        for base, mine in (("a.txt", "A.txt"), ("pkg", "pkg/mod.py"), ("pkg2/mod.py", "pkg2")):
            root = world(self, base_files=(base,), b_files=(mine,))
            r = advance(root)
            self.assertNotEqual(r.returncode, 0, (base, mine, out(r)))
            self.assertIn("advance start: not allowed: ", out(r))
            self.assertEqual(board(root)["tasks"]["T-b"]["status"], "open")
        root = world(self, base_files=("pkg2/mod.py",), b_files=("pkg/x.py",))
        self.assertEqual(advance(root).returncode, 0)
