"""T-514 (card 15) and T-495: claim takes the write locks of a task's declared files,
every exit of the claim releases them, and `update --status done` honours the cascade.

Each test drives the real CLIs by subprocess over a throwaway tree (the fixture style of
test_dispatch_token_wiring.py): nothing here touches the live board, locks or events.

Numbered rules from the T-514 brief are named in the test docstrings:
  1 --file on add-task/claim, outside-root refused, no files = unchanged
  2 claim from open locks all or none; busy refuses with nothing changed
  3 claim from review (a verifier) takes no locks
  4 the lock's ttl_seconds equals the lease
  5 handoff releases this task's locks held by the handing-off agent, never another's
  6 done/failed/open/blocked release (T-518: resuming a blocked task re-takes); lease expiry frees; renewing re-takes or is refused
  7 a claim refused for a busy file does not consume the dispatch-token nonce
  8 lock_acquired / lock_released events per file, same fields as lock.py
"""
import json
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

from test_dispatch_token_wiring import (  # noqa: E402
    scratch_tree, task, run, enroll, mint_required_set)

BB = "blackboard.py"
FMT = "%Y-%m-%dT%H:%M:%SZ"


def board(root):
    return json.loads((root / ".harness" / "blackboard.json").read_text())


def save_board(root, bb):
    (root / ".harness" / "blackboard.json").write_text(json.dumps(bb))


def lock_files(root):
    return sorted((root / ".harness" / "locks").glob("*.lock"))


def live_locks(root):
    """{path: payload} for every lock that has not expired."""
    out = {}
    now = datetime.now(timezone.utc)
    for lp in lock_files(root):
        d = json.loads(lp.read_text())
        acquired = datetime.strptime(d["acquired_at"], FMT).replace(tzinfo=timezone.utc)
        if (now - acquired).total_seconds() <= float(d["ttl_seconds"]):
            out[d["path"]] = d
    return out


def events(root, kind):
    p = root / ".harness" / "logs" / "events.jsonl"
    if not p.exists():
        return []
    return [e for e in (json.loads(x) for x in p.read_text().splitlines() if x.strip())
            if e.get("event") == kind]


def out(r):
    return r.stdout + r.stderr


def claim(root, tid, agent, *extra):
    return run(root, BB, "claim", tid, "--agent", agent, *extra)


def with_files(root, tid, *files, **fields):
    bb = board(root)
    bb["tasks"][tid]["files"] = list(files)
    bb["tasks"][tid].update(fields)
    save_board(root, bb)


class DeclaringFiles(unittest.TestCase):
    def test_rule1_add_task_stores_repeatable_files(self):
        root = scratch_tree(self, {})
        r = run(root, BB, "add-task", "--id", "T-001", "--title", "x", "--agent", "a",
                "--file", "src/a.py", "--file", "./src/b.py", "--file", "src/a.py")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertEqual(board(root)["tasks"]["T-001"]["files"], ["src/a.py", "src/b.py"])

    def test_the_event_of_a_new_task_names_the_agent_that_added_it(self):
        """The console and a plain read of the log say who added a task, not `main`."""
        root = scratch_tree(self, {})
        r = run(root, BB, "add-task", "--id", "T-001", "--title", "x", "--agent", "alice")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertEqual([(e["task"], e["agent"], e["by"]) for e in events(root, "task_added")],
                         [("T-001", "alice", "alice")])

    def test_rule1_add_task_refuses_a_path_outside_the_workspace(self):
        root = scratch_tree(self, {})
        r = run(root, BB, "add-task", "--id", "T-001", "--title", "x", "--agent", "a",
                "--file", "../elsewhere.py")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("outside the workspace", out(r))
        self.assertNotIn("T-001", board(root)["tasks"])

    def test_t516_a_directory_is_refused_in_add_task_and_claim(self):
        root = scratch_tree(self, {"T-1": task("e")})
        (root / "src").mkdir()
        r = run(root, BB, "add-task", "--id", "T-009", "--title", "x", "--agent", "a",
                "--file", ".")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("directory", out(r))
        self.assertNotIn("T-009", board(root)["tasks"])
        r = claim(root, "T-1", "w", "--file", "src")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("directory", out(r))
        self.assertEqual(board(root)["tasks"]["T-1"]["status"], "open")
        self.assertEqual(lock_files(root), [])

    def test_rule1_claim_adds_files_and_refuses_outside_paths(self):
        root = scratch_tree(self, {"T-1": task("e")})
        r = claim(root, "T-1", "w", "--file", "/etc/hosts")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("outside the workspace", out(r))
        self.assertEqual(board(root)["tasks"]["T-1"]["status"], "open")
        r = claim(root, "T-1", "w", "--file", "src/a.py", "--file", "src/b.py")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertEqual(board(root)["tasks"]["T-1"]["files"], ["src/a.py", "src/b.py"])
        self.assertEqual(sorted(live_locks(root)), ["src/a.py", "src/b.py"])

    def test_rule1_task_without_files_is_unchanged(self):
        root = scratch_tree(self, {"T-1": task("e")})
        r = claim(root, "T-1", "w")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertIn("next steps: acquire locks (lock.py acquire <path> --holder w --task T-1)",
                      r.stdout)
        self.assertNotIn("files", board(root)["tasks"]["T-1"])
        self.assertEqual(lock_files(root), [])
        self.assertEqual(events(root, "lock_acquired"), [])
        r = run(root, BB, "handoff", "T-1", "--agent", "w", "--to-role", "verifier",
                "--note", "n")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertEqual(events(root, "lock_released"), [])


class ClaimTakesLocks(unittest.TestCase):
    def test_rule2_claim_locks_every_declared_file(self):
        root = scratch_tree(self, {"T-1": task("e")})
        with_files(root, "T-1", "src/a.py", "src/b.py")
        r = claim(root, "T-1", "w")
        self.assertEqual(r.returncode, 0, out(r))
        locks = live_locks(root)
        self.assertEqual(sorted(locks), ["src/a.py", "src/b.py"])
        for d in locks.values():
            self.assertEqual((d["holder"], d["task_id"]), ("w", "T-1"))

    def test_rule2_busy_file_refuses_all_and_changes_nothing(self):
        root = scratch_tree(self, {"T-1": task("e"), "T-2": task("e")})
        with_files(root, "T-1", "src/a.py")
        with_files(root, "T-2", "src/c.py", "src/a.py")
        self.assertEqual(claim(root, "T-1", "first").returncode, 0)
        before_board = (root / ".harness" / "blackboard.json").read_text()
        before_locks = {p.name: p.read_text() for p in lock_files(root)}
        r = claim(root, "T-2", "second")
        self.assertNotEqual(r.returncode, 0)
        text = out(r)
        self.assertIn("src/a.py", text)
        self.assertIn("'first'", text)
        self.assertIn("until 20", text)  # the expiry, an ISO timestamp
        self.assertEqual((root / ".harness" / "blackboard.json").read_text(), before_board)
        self.assertEqual({p.name: p.read_text() for p in lock_files(root)}, before_locks)
        self.assertNotIn("src/c.py", live_locks(root))
        busy = events(root, "lock_busy")
        self.assertEqual(len(busy), 1)
        self.assertEqual((busy[0]["path"], busy[0]["holder"], busy[0]["requester"],
                          busy[0]["task"]), ("src/a.py", "first", "second", "T-2"))

    def test_rule2_own_live_lock_is_refreshed_not_busy(self):
        root = scratch_tree(self, {"T-1": task("e")})
        with_files(root, "T-1", "src/a.py")
        r = run(root, "lock.py", "acquire", "src/a.py", "--holder", "w", "--task", "T-1")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertEqual(claim(root, "T-1", "w").returncode, 0)
        self.assertTrue(events(root, "lock_acquired")[-1]["refreshed"])

    def test_rule2_expired_lock_of_another_is_taken_over(self):
        root = scratch_tree(self, {"T-1": task("e")})
        with_files(root, "T-1", "src/a.py")
        run(root, "lock.py", "acquire", "src/a.py", "--holder", "ghost", "--task", "T-9",
            "--ttl", "0")
        # ttl 0 expires once the clock moves past the acquisition second
        lp = lock_files(root)[0]
        d = json.loads(lp.read_text())
        d["acquired_at"] = "2020-01-01T00:00:00Z"
        lp.write_text(json.dumps(d))
        self.assertEqual(claim(root, "T-1", "w").returncode, 0)
        self.assertTrue(events(root, "lock_acquired")[-1]["stole_expired"])
        self.assertEqual(live_locks(root)["src/a.py"]["holder"], "w")

    def test_rule3_verifier_claim_from_review_takes_no_locks(self):
        root = scratch_tree(self, {"T-1": task("e", role="verifier", status="review")})
        with_files(root, "T-1", "src/a.py")
        r = claim(root, "T-1", "v")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertEqual(lock_files(root), [])
        r = claim(root, "T-1", "v2", "--file", "src/b.py")  # already claimed: refused, no locks
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(lock_files(root), [])

    def test_rule3_verifier_is_not_blocked_by_the_producers_live_lock(self):
        root = scratch_tree(self, {"T-1": task("e")})
        with_files(root, "T-1", "src/a.py")
        self.assertEqual(claim(root, "T-1", "w").returncode, 0)
        bb = board(root)  # simulate a review state while the producer still holds the lock
        bb["tasks"]["T-1"].update(status="review", claimed_by=None, claim_expires_at=None,
                                  handoff={"to_role": "verifier", "from": "w", "note": "n",
                                           "ts": "2026-01-01T00:00:00Z"})
        save_board(root, bb)
        self.assertEqual(claim(root, "T-1", "v").returncode, 0)
        self.assertEqual(live_locks(root)["src/a.py"]["holder"], "w")

    def test_rule4_lock_ttl_equals_the_lease(self):
        root = scratch_tree(self, {"T-1": task("e")})
        with_files(root, "T-1", "src/a.py")
        self.assertEqual(claim(root, "T-1", "w", "--lease", "7200").returncode, 0)
        self.assertEqual(live_locks(root)["src/a.py"]["ttl_seconds"], 7200)

    def test_rule4_default_lease_is_longer_than_the_default_lock_ttl(self):
        root = scratch_tree(self, {"T-1": task("e")})
        with_files(root, "T-1", "src/a.py")
        self.assertEqual(claim(root, "T-1", "w").returncode, 0)
        ttl = live_locks(root)["src/a.py"]["ttl_seconds"]
        self.assertGreater(ttl, 900)
        exp = datetime.strptime(board(root)["tasks"]["T-1"]["claim_expires_at"], FMT)
        acq = datetime.strptime(live_locks(root)["src/a.py"]["acquired_at"], FMT)
        self.assertLessEqual(abs((exp - acq).total_seconds() - ttl), 2)

    def test_rule8_lock_acquired_event_fields_match_lock_py(self):
        root = scratch_tree(self, {"T-1": task("e")})
        with_files(root, "T-1", "src/a.py")
        claim(root, "T-1", "w", "--lease", "600")
        run(root, "lock.py", "acquire", "other.py", "--holder", "w", "--task", "T-1")
        ev = events(root, "lock_acquired")
        self.assertEqual(len(ev), 2)
        by_claim, by_lock = ev
        self.assertEqual(set(by_claim), set(by_lock))
        self.assertEqual((by_claim["path"], by_claim["holder"], by_claim["task"],
                          by_claim["ttl_seconds"], by_claim["stole_expired"],
                          by_claim["refreshed"]), ("src/a.py", "w", "T-1", 600, False, False))


class ExitsRelease(unittest.TestCase):
    def claimed(self, *files, extra=None):
        tasks = {"T-1": task("e")}
        tasks.update(extra or {})
        root = scratch_tree(self, tasks)
        with_files(root, "T-1", *files)
        self.assertEqual(claim(root, "T-1", "w").returncode, 0)
        return root

    def test_rule5_handoff_releases_declared_and_hand_taken_locks(self):
        root = self.claimed("src/a.py")
        r = run(root, "lock.py", "acquire", "src/late.py", "--holder", "w", "--task", "T-1")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertEqual(sorted(live_locks(root)), ["src/a.py", "src/late.py"])
        r = run(root, BB, "handoff", "T-1", "--agent", "w", "--to-role", "verifier",
                "--note", "n")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertEqual(live_locks(root), {})
        rel = events(root, "lock_released")
        self.assertEqual(sorted(e["path"] for e in rel), ["src/a.py", "src/late.py"])
        self.assertEqual({(e["holder"], e["forced"]) for e in rel}, {("w", False)})

    def test_rule5_a_lock_held_by_someone_else_is_never_released(self):
        root = self.claimed("src/a.py")
        run(root, "lock.py", "acquire", "src/other.py", "--holder", "stranger", "--task", "T-1")
        run(root, "lock.py", "acquire", "src/unrelated.py", "--holder", "w", "--task", "T-7")
        r = run(root, BB, "handoff", "T-1", "--agent", "w", "--to-role", "verifier",
                "--note", "n")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertEqual(sorted(live_locks(root)), ["src/other.py", "src/unrelated.py"])

    def test_rule5_released_file_can_be_locked_by_another_agent(self):
        root = self.claimed("src/a.py")
        run(root, BB, "handoff", "T-1", "--agent", "w", "--to-role", "verifier", "--note", "n")
        r = run(root, "lock.py", "acquire", "src/a.py", "--holder", "z", "--task", "T-2")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertIn("acquired", r.stdout)

    def test_rule6_failed_and_open_release(self):
        for status in ("failed", "open"):
            with self.subTest(status=status):
                root = self.claimed("src/a.py")
                r = run(root, BB, "update", "T-1", "--agent", "w", "--status", status,
                        "--note", "x")
                self.assertEqual(r.returncode, 0, out(r))
                self.assertEqual(live_locks(root), {})
                self.assertEqual(len(events(root, "lock_released")), 1)

    def test_t516_every_exit_leaves_no_lock_file_and_no_stolen_flag(self):
        """A released lock is gone, not rewritten as expired: the next claim by another
        agent logs stole_expired=false, one lock_released per file, a foreign lock stays."""
        exits = {
            "handoff": lambda root: run(root, BB, "handoff", "T-1", "--agent", "w",
                                        "--to-role", "verifier", "--note", "n"),
            "failed": lambda root: run(root, BB, "update", "T-1", "--agent", "w",
                                       "--status", "failed", "--note", "x"),
            "open": lambda root: run(root, BB, "update", "T-1", "--agent", "w",
                                     "--status", "open", "--note", "x"),
            "done": lambda root: run(root, BB, "update", "T-1", "--agent", "judge",
                                     "--status", "done"),
        }
        for name, leave in exits.items():
            with self.subTest(exit=name):
                root = self.claimed("src/a.py", extra={"T-2": task("e")})
                with_files(root, "T-2", "src/a.py")
                if name == "done":
                    bb = board(root)
                    bb["tasks"]["T-1"]["role"] = "verifier"
                    save_board(root, bb)
                run(root, "lock.py", "acquire", "src/late.py", "--holder", "w", "--task", "T-1")
                run(root, "lock.py", "acquire", "src/other.py", "--holder", "stranger",
                    "--task", "T-1")
                r = leave(root)
                self.assertEqual(r.returncode, 0, out(r))
                self.assertEqual([p.name for p in lock_files(root)],
                                 [p.name for p in lock_files(root) if "other" in p.name])
                self.assertEqual(sorted(live_locks(root)), ["src/other.py"])
                rel = events(root, "lock_released")
                self.assertEqual(sorted(e["path"] for e in rel), ["src/a.py", "src/late.py"])
                self.assertEqual(claim(root, "T-2", "z").returncode, 0)
                self.assertFalse(events(root, "lock_acquired")[-1]["stole_expired"])

    def test_rule6_done_releases_the_claimants_locks(self):
        root = self.claimed("src/a.py")
        bb = board(root)  # a verifier-role task the creator did not author goes straight to done
        bb["tasks"]["T-1"]["role"] = "verifier"
        save_board(root, bb)
        r = run(root, BB, "update", "T-1", "--agent", "judge", "--status", "done")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertEqual(live_locks(root), {})

    def test_rule6_an_expired_lease_takes_its_locks_with_it(self):
        root = self.claimed("src/a.py")
        bb = board(root)
        bb["tasks"]["T-1"]["claim_expires_at"] = "2020-01-01T00:00:00Z"
        save_board(root, bb)
        lp = lock_files(root)[0]
        d = json.loads(lp.read_text())
        d["acquired_at"] = "2020-01-01T00:00:00Z"
        lp.write_text(json.dumps(d))
        r = run(root, "lock.py", "acquire", "src/a.py", "--holder", "z", "--task", "T-2")
        self.assertEqual(r.returncode, 0, out(r))

    def test_rule6_renewing_an_expired_lease_takes_the_files_again(self):
        root = self.claimed("src/a.py")
        bb = board(root)
        bb["tasks"]["T-1"]["claim_expires_at"] = "2020-01-01T00:00:00Z"
        save_board(root, bb)
        lp = lock_files(root)[0]
        d = json.loads(lp.read_text())
        d["acquired_at"] = "2020-01-01T00:00:00Z"
        lp.write_text(json.dumps(d))
        r = run(root, BB, "update", "T-1", "--agent", "w", "--status", "in_progress",
                "--note", "back")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertEqual(live_locks(root)["src/a.py"]["holder"], "w")
        self.assertGreater(live_locks(root)["src/a.py"]["ttl_seconds"], 900)

    def test_rule6_renewal_is_refused_when_a_declared_file_is_busy(self):
        root = self.claimed("src/a.py", "src/b.py")
        bb = board(root)
        bb["tasks"]["T-1"]["claim_expires_at"] = "2020-01-01T00:00:00Z"
        save_board(root, bb)
        for lp in lock_files(root):
            d = json.loads(lp.read_text())
            d["acquired_at"] = "2020-01-01T00:00:00Z"
            lp.write_text(json.dumps(d))
        run(root, "lock.py", "acquire", "src/b.py", "--holder", "z", "--task", "T-2")
        r = run(root, BB, "update", "T-1", "--agent", "w", "--status", "in_progress",
                "--note", "back")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("src/b.py", out(r))
        self.assertIn("'z'", out(r))
        self.assertEqual(sorted(live_locks(root)), ["src/b.py"])
        self.assertNotEqual(board(root)["tasks"]["T-1"]["status"], "in_progress")


    def block(self, root):
        return run(root, BB, "update", "T-1", "--agent", "w", "--status", "blocked",
                   "--note", "waiting")

    def test_t518_blocked_leaves_no_lock_file_of_the_task(self):
        root = self.claimed("src/a.py", "src/b.py")
        run(root, "lock.py", "acquire", "src/other.py", "--holder", "stranger", "--task", "T-1")
        r = self.block(root)
        self.assertEqual(r.returncode, 0, out(r))
        self.assertEqual(sorted(live_locks(root)), ["src/other.py"])
        self.assertEqual(len(lock_files(root)), 1)
        self.assertEqual(board(root)["tasks"]["T-1"]["claimed_by"], "w")

    def test_t518_resuming_a_blocked_task_takes_the_files_with_a_live_lease(self):
        root = self.claimed("src/a.py", "src/b.py")
        self.assertEqual(self.block(root).returncode, 0)
        r = run(root, BB, "update", "T-1", "--agent", "w", "--status", "in_progress",
                "--note", "back")
        self.assertEqual(r.returncode, 0, out(r))
        live = live_locks(root)
        self.assertEqual(sorted(live), ["src/a.py", "src/b.py"])
        self.assertEqual({d["holder"] for d in live.values()}, {"w"})
        self.assertGreater(live["src/a.py"]["ttl_seconds"], 900)

    def test_t518_resuming_is_refused_and_nothing_changes_when_a_file_is_busy(self):
        root = self.claimed("src/a.py", "src/b.py")
        self.assertEqual(self.block(root).returncode, 0)
        run(root, "lock.py", "acquire", "src/b.py", "--holder", "z", "--task", "T-2")
        before = board(root)
        r = run(root, BB, "update", "T-1", "--agent", "w", "--status", "in_progress",
                "--note", "back")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("src/b.py", out(r))
        self.assertEqual(board(root), before)
        self.assertEqual(board(root)["tasks"]["T-1"]["status"], "blocked")
        self.assertEqual(sorted(live_locks(root)), ["src/b.py"])

    def test_t518_a_task_with_no_declared_files_blocks_and_resumes_as_before(self):
        root = self.claimed()
        self.assertEqual(self.block(root).returncode, 0)
        r = run(root, BB, "update", "T-1", "--agent", "w", "--status", "in_progress")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertEqual(live_locks(root), {})
        self.assertEqual(board(root)["tasks"]["T-1"]["status"], "in_progress")


class TokenNonce(unittest.TestCase):
    def test_rule7_a_busy_refusal_does_not_consume_the_nonce(self):
        root = scratch_tree(self, {"T-1": task("e-req")})
        with_files(root, "T-1", "src/a.py")
        root_key = enroll(root)
        tok = mint_required_set(root, root_key, "e-req", "worker-b:T-1:worker")
        tf = root / "tok.json"
        tf.write_text(json.dumps(tok))
        r = run(root, "lock.py", "acquire", "src/a.py", "--holder", "squatter", "--task", "T-9")
        self.assertEqual(r.returncode, 0, out(r))
        r = claim(root, "T-1", "worker-b", "--token-file", str(tf))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("src/a.py", out(r))
        self.assertEqual(board(root).get("used_dispatch_nonces", []), [])
        # the squatter lets go; the very same token now works
        run(root, "lock.py", "release", "src/a.py", "--holder", "squatter")
        r = claim(root, "T-1", "worker-b", "--token-file", str(tf))
        self.assertEqual(r.returncode, 0, out(r))
        self.assertEqual(len(board(root)["used_dispatch_nonces"]), 1)


class RaceForASharedFile(unittest.TestCase):
    def test_two_processes_claiming_tasks_that_share_a_file_one_wins_clean(self):
        for attempt in range(3):
            with self.subTest(attempt=attempt):
                root = scratch_tree(self, {"T-1": task("e"), "T-2": task("e")})
                with_files(root, "T-1", "src/own1.py", "src/shared.py")
                with_files(root, "T-2", "src/own2.py", "src/shared.py")
                exe = str(root / ".harness" / "bin" / BB)
                procs = [subprocess.Popen(
                    [sys.executable, exe, "claim", tid, "--agent", ag],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(root))
                    for tid, ag in (("T-1", "a1"), ("T-2", "a2"))]
                codes = []
                for p in procs:
                    p.communicate(timeout=60)
                    codes.append(p.returncode)
                self.assertEqual(sorted(c == 0 for c in codes), [False, True], codes)
                winner, loser = ("T-1", "T-2") if codes[0] == 0 else ("T-2", "T-1")
                holders = {d["holder"] for d in live_locks(root).values()}
                self.assertEqual(holders, {"a1" if winner == "T-1" else "a2"})
                self.assertEqual(len(live_locks(root)), 2)
                self.assertEqual(board(root)["tasks"][loser]["status"], "open")
                self.assertEqual(board(root)["tasks"][winner]["status"], "claimed")
                own_loser = "src/own2.py" if loser == "T-2" else "src/own1.py"
                self.assertNotIn(own_loser, live_locks(root))


class DoneRespectsTheCascade(unittest.TestCase):
    def two(self, dep_status="open", role="worker", **handoff_fields):
        dep = task("e", status=dep_status)
        t2 = task("e", role=role, status="review")
        t2["depends_on"] = ["T-1"]
        t2["handoff"] = {"to_role": "verifier", "from": "producer", "note": "n",
                         "ts": "2026-01-01T00:00:00Z"}
        return scratch_tree(self, {"T-1": dep, "T-2": t2})

    def test_t495_done_is_refused_while_a_dependency_is_not_done(self):
        root = self.two()
        r = run(root, BB, "update", "T-2", "--agent", "judge", "--status", "done")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("refused (cascade gate): T-2 depends on unfinished task(s): T-1", out(r))
        self.assertEqual(board(root)["tasks"]["T-2"]["status"], "review")
        self.assertEqual(len(events(root, "cascade_gate_refused")), 1)

    def test_t495_wording_matches_what_claim_says(self):
        root = scratch_tree(self, {"T-1": task("e"), "T-2": dict(task("e"), depends_on=["T-1"])})
        c = claim(root, "T-2", "judge")
        root2 = self.two()
        u = run(root2, BB, "update", "T-2", "--agent", "judge", "--status", "done")
        self.assertEqual(out(c).strip(), out(u).strip())

    def test_t495_the_override_flag_does_not_bypass_it(self):
        root = self.two()
        r = run(root, BB, "update", "T-2", "--agent", "producer", "--status", "done",
                "--override-producer-check", "--note", "force")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cascade gate", out(r))
        self.assertEqual(board(root)["tasks"]["T-2"]["status"], "review")

    def test_t495_the_verifier_execute_path_is_gated_too(self):
        t1 = task("e")
        t2 = task("e", role="verifier")
        t2["depends_on"] = ["T-1"]
        root = scratch_tree(self, {"T-1": t1, "T-2": t2})
        r = run(root, BB, "update", "T-2", "--agent", "judge", "--status", "done")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cascade gate", out(r))
        self.assertEqual(events(root, "verifier_execute_done"), [])
        self.assertEqual(board(root)["tasks"]["T-2"]["status"], "open")

    def test_t495_done_goes_through_once_the_dependency_is_done(self):
        root = self.two(dep_status="done")
        r = run(root, BB, "update", "T-2", "--agent", "judge", "--status", "done")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertEqual(board(root)["tasks"]["T-2"]["status"], "done")

    def test_t495_verifier_execute_done_works_with_dependencies_done(self):
        t1 = task("e", status="done")
        t2 = task("e", role="verifier")
        t2["depends_on"] = ["T-1"]
        root = scratch_tree(self, {"T-1": t1, "T-2": t2})
        r = run(root, BB, "update", "T-2", "--agent", "judge", "--status", "done")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertEqual(len(events(root, "verifier_execute_done")), 1)

    def test_t495_other_statuses_are_not_gated(self):
        root = self.two()
        r = run(root, BB, "update", "T-2", "--agent", "judge", "--status", "failed")
        self.assertEqual(r.returncode, 0, out(r))


if __name__ == "__main__":
    unittest.main()
