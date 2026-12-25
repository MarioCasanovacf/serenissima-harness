---
name: live-lane
description: Build something in one sitting while a person watches or a clock runs. One agent, the visible part first, one closing check, no board. Use when the user says live, demo, interview exercise, timed test or "en vivo", or gives a deadline of about an hour or less.
---

# Live lane

The rule behind this recipe is `ORCHESTRATION.md` section 9 (Size first).

1. **Name the first visible thing.** Say in one line what the person will see or hear first. Ask
   at most one question, and only if the answer changes that first thing.
2. **First lap: only that.** Build the shortest path to it, run it, show it, and save that version
   (a commit, or a copy of the folder if there is no git). From here on there is always something
   that works.
3. **Second lap: the rest.** Complete the request with its tests. Build next to the saved version:
   in the trial, one demo stopped working for 48 seconds in the middle of this lap. Show the new
   version only when it does everything the first one did.
4. **At half of the time,** say what is done and what is left, and propose what to drop.
5. **Closing check.** One different agent runs the tests, reads the code once against the request,
   and tries the three things most likely to break. If there is no time for it, say so.
6. **Close** with three lines: what works, what is missing, how to start it.

Do not open the board, write a plan file, run the blindspot interview or split the job, unless two
parts touch different files and each needs more than a sitting. Red files (`ORCHESTRATION.md`
section 8) never go through this lane. The human gates in `state.json` still apply.
