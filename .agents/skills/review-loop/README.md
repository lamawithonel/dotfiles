# review-loop

Usage notes for people.  No agent loads this file.

## Use

- Run it before every merge: "review and fix this branch."  On another
  person's branch, ask for a review only; review mode edits nothing.
- The loop never commits.  It edits the working tree, saves each fix
  round as a patch in the run directory, and has the caller reverse the
  rounds after the best revision.  Commit what remains as your workflow
  requires.
- `pass` means good enough to merge, not flawless: minor,
  pre-existing, and unsure findings may remain.  `needs-human` names
  the findings the verifier could neither confirm nor refute, or marked
  unverifiable.
  `blocked` is review mode's verdict on a confirmed important finding.
  `unconverged` hands the open findings to you.
- Run `simplify` before the loop.  If you run it after, run the loop
  again, since its edits are unreviewed.
- Tune triggers, weights, and checks per project in `.review-loop.tsv`
  at the repository root; see `references/tuning.md`.
- Expect 1.2 to 2 times the tokens of a single review, and 3 to 4 times
  when the loop runs all three rounds.

## Files

| Path | Role |
|---|---|
| `SKILL.md` | The caller's steps; loaded when the skill fires |
| `scripts/scope.sh` | Base, triggers, chunks, checks, evidence, and snapshots |
| `scripts/axes.tsv` | Triggers, focus lines, and weights; read by `scope.sh` |
| `scripts/score.mjs` | The gate for harnesses without the Workflow tool |
| `prompts/*.md` | Read by the review, verify-fix, and re-score agents |
| `agents/*.md` | The lean `review-loop-reader` and `review-loop-fixer` agent types |
| `workflow/review-loop.js` | The loop as a Claude Code Workflow |
| `references/pi.md` | The recipe without the Workflow tool |
| `references/tuning.md` | Overlay format, checks, weights, and caps |
| `references/report.md` | The report layout for step 6 |
| `references/rules.md` | Severity and the full loop rules |

`scripts/score.mjs` and `workflow/review-loop.js` share the code between
`// BEGIN score` and `// END score`; keep the two copies identical.

## Tests

From any directory:

```sh
bats <skill>/tests/scope.bats
node --test <skill>/tests/score.test.mjs
```

The shell tests build throwaway git repositories under a private
`HOME`, and use `node` to read the plan.
