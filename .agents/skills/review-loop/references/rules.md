# Severity and rules

Why one reviewer and a verifier: at equal tokens, several agents match
or trail one agent with a focus line per axis.  Raw findings are often
wrong, and fixes built on them break working code; a quoting verifier
and a re-reviewer that runs the checks give each round an outside
signal.  The workflow falls back to the default agent type when a lean
type is not installed.  A diff-only change gets one opus pass because
that found more defects, with fewer false alarms, than the loop's
reviewer.

## Severity

- **Important**: the axis's "Important when" rule holds: a named input
  reaches a wrong result, a crash, data loss, an exposure, a broken
  build or test, or a broken caller.
- **Minor**: anything else.  It never blocks and is never fixed.
- **Introduced or pre-existing**: only introduced findings gate.
- **Unsure**: neither confirmed nor refuted; it goes to a person.

## Rules

- **Fresh context**: each review, verify, and re-score is a new agent.
- **Blind re-review**: the re-reviewer runs the checks itself and
  receives the intent, the fix, its call sites, and the prior claims,
  stripped of every score, level, round, verdict, and fixer note.
- **Verify before fix**: the verifier receives a quote, a trigger, and
  a neutral question; the reviewer's severity and reasoning stay out.
- **Run rules**: every agent the loop starts receives
  `prompts/rules.md`: checks only through `<run>/check-cmds`, no
  network, a refusal is a stop, reads inside the root.  The `preamble`
  arg adds to those rules.
- **Outside guard**: it watches the directories the intent names,
  minus `/`, `/tmp` itself, and `/run`, `TMPDIR`, `/proc`, `/sys`, and
  `/dev` with everything beneath them.  A jj workspace or a directory
  under `/tmp` that the intent names stays watched.  The plan's `busy`
  lists the watched directories that another session may be writing.
- **Replace an escaped fixer**: a fixer that edits outside the
  repository root is replaced once per round by a fresh agent, and its
  in-root edits are undone; a second escape in the round ends the loop
  as `needs-human` with no fix from that round kept.
- **Fix only what holds**: confirmed, introduced, important findings,
  and introduced failing checks.
- **Three rounds**: round 1 reviews; rounds 2 and 3 re-review the fix;
  round 3 verifies without fixing.
- **Keep the best**: a later revision must beat the best one with fewer
  failing checks, then fewer confirmed findings, then S higher by 0.4.
- **Working tree only**: the loop stages and commits nothing.
- **Known limit**: only the prompt keeps a fixer from editing an item it
  marked unverifiable; the loop keeps any in-root edit.
