---
name: review-loop
description: Review, or review and fix, a diff, branch, or pull request before merge.  Verifies each important finding against the code, fixes only those that hold, and re-reviews each fix in a fresh context until the rubric passes or three rounds end.  Checks, correctness, intent, tests, and maintainability always run; security, data, concurrency, interface, dependency, performance, and deploy axes fire when the diff touches them.
---

# Review loop

Review a change on fixed axes, verify each important finding against
the code, fix only the findings that hold, and re-review each fix in a
fresh agent.  Scripts compute every level and score; no model sees one.
The loop stops at good enough, never at zero findings: false alarms
survive any filter, and chasing them breaks working code.  `<skill>` is
this skill's directory.

## Process

### 1. Pin the change

- **Base**: the merge-base with the default branch, unless the user
  names one.
- **Head**: the working tree, uncommitted edits included (round 0).
- **Mode**: `fix` by default; `review` for another person's branch, or
  when the user asks only for a review.
- **Checkout**: the loop needs the repository checked out at the head.
  With only a diff, give it to one opus agent at high effort with the
  intent and a request for every important defect, and stop there.

### 2. Find the intent

Read the pull request body, its linked issue, and the commit messages
since the base.  When none says what the change must do, ask the user
once.  Write the intent, 150 words at most, to a new file from
`mktemp -p "$TMPDIR" intent.XXXXXX`.

### 3. Scope the change

Run `<skill>/scripts/scope.sh --summary --intent <file>`, with
`--base <ref>` when the user named a base.  It counts semantic lines,
fires the conditional axes, cuts chunk bundles, runs the documented
checks, and prints a plan in JSON.  The plan is all you need; the
bundles are for the reviewers.  The overlay row `rules max N` adds the
base commit's rule files to each bundle (`references/tuning.md`).  When
the plan's `skip` is set, report the skip and the checks, and stop.

### 4. Run the loop

Run the Workflow named `review-loop-run`, else `scriptPath`
`<skill>/workflow/review-loop.js`, with these args:

```json
{"skill": "<skill>", "run": "<plan.run>", "mode": "<mode>", "plan": <plan>}
```

Optional args: `bands` and `efforts` per role (`review`, `verify`,
`rescore`), `maxRounds` (3 at most; 1 means review and verify only; a
fix round needs 2 or more), `tag`, and `preamble` (text after the run
rules in every prompt).  Defaults: review with opus at high (medium on
a `small` plan), verify and fix with sonnet at high, re-score with opus
at medium, each on its lean agent type (`review-loop-reader`,
`review-loop-fixer`).  When the Workflow tool is missing or refuses both
scripts, follow `references/pi.md` with your sub-agent tool.

### 5. Keep the best revision

The result names the best revision and lists, newest first, the round
patches after it.  Run `<skill>/scripts/scope.sh --snapshot <run>` to
save any unsaved loop edit, then reverse each listed patch, in order:
`git -C <repository root> apply -R <patch>`.  The tree stays
uncommitted; the user commits as their workflow requires.

### 6. Report

Lead with the result's `status` and `exit`, then the score, findings by
axis, and the open lists.  Read `references/report.md` for the layout.
A run that leaves an unsure or unverifiable finding is `needs-human`,
never `pass`.

## Rules

- Each review, verify, and re-score is a fresh agent; every agent gets
  `prompts/rules.md` (checks only through `<run>/check-cmds`, no
  network, a refusal is a stop).
- Fix only confirmed, introduced, important findings and introduced
  failing checks.  Minor findings never block and are never fixed.
- Three rounds at most; keep the best revision; the loop stages and
  commits nothing.
- Read `references/rules.md` for severity, the outside guard, escaped
  fixers, and the known limit.

## References

- `references/report.md`: the report layout; read it at step 6.
- `references/rules.md`: severity and the full rules.
- `references/pi.md`: read it only when the Workflow tool is missing.
- `references/tuning.md`: read it to tune triggers, weights, caps,
  checks, bands, or efforts, or when users dismiss over 10 percent of
  an axis's findings.
