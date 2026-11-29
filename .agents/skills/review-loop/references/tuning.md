# Tuning the review loop

Tune per project first: the overlay travels with the repository and
leaves the skill unchanged.

## Overlay

Put a tab-separated file, `.review-loop.tsv`, at the repository root.
Each row is `axis<TAB>key<TAB>value`, in the format of
`scripts/axes.tsv`.  A row replaces every row in `axes.tsv` with the
same axis and key; an axis new to `axes.tsv` adds a new axis.

| Key | Meaning |
|---|---|
| `weight` | The axis's weight in S; an axis with no weight row weighs 1 |
| `fires` | `always` makes the axis always-on |
| `path` | A POSIX extended regex on the lowercased path |
| `addpath` | A path regex for a file with an added line |
| `add`, `del`, `line` | A regex on an added, a removed, or either line |
| `dirs` | Fires when this many top-level directories change |
| `hunk-loop`, `hunk-io` | Fires when both match added lines of one hunk |
| `focus` | The reviewer's focus line |
| `blocks` | When a finding on the axis is important |
| `run` | With axis `checks`: a check command |
| `max` | With axis `rules`: turns on the bundle's Project rules section and sets its byte cap; with no row, or 0, the section is off |

Examples:

```text
security	path	(auth|billing|middleware|handler)
checks	run	mise run lint
checks	run	cargo test --workspace
```

## Checks

With no `checks run` row, `scope.sh` uses the project's `check`,
`lint`, and `test` tasks from `mise.toml`, else its `typecheck`,
`lint`, and `test` scripts from `package.json`, else its `check`,
`lint`, and `test` targets from a `Makefile`.  Name the checks with
`run` rows when that guess is wrong or a full test run is too slow.

## Dismissed findings

When users dismiss over 10 percent of an axis's findings, tighten that
axis before anything else: narrow its trigger rows so it fires less, or
sharpen its focus line so the reviewer asks a narrower question.  Leave
its weight alone; weights order revisions, and noise is a trigger and
focus problem.

## Weights

Weights are priors, and no measurement backs them.  They only order
revisions for keep-best, since the pass test needs every axis at level
4.  A change that moves one finding's share of S above a third of a
level breaks the one-flip bound that `tests/score.test.mjs` checks.

## Caps and bands

- **Chunks**: `CHUNK_LINES` (200), `MAX_CHUNKS` (3), `MAX_LATER` (3
  bundles for files past the cap, reviewed after round 1's review), and
  `CONTEXT_LINES` (40, the bundle's Context section), and
  `RULES_MAX_BYTES` (0, the bundle's Project rules section) at the top
  of `scripts/scope.sh`.  The section is off by default: off until a
  measured study shows it pays.  Turn it on with the overlay row
  `rules<TAB>max<TAB>8000`, about 2K tokens; the row replaces
  `RULES_MAX_BYTES`.
- **Candidates and margin**: `CAP` (8 important, 2 minor) and `MARGIN`
  (0.4) in the score section.  Edit both copies, in `scripts/score.mjs`
  and `workflow/review-loop.js`, and run the tests: one test fails
  when the copies differ.
- **Rounds**: the `maxRounds` arg; 3 is the ceiling.
- **Bands and effort**: the `bands` and `efforts` args, per role
  (`review`, `verify`, `rescore`, `prep`).  Defaults, measured over
  rounds 3 to 10: review on opus at high, verify and fix on sonnet at
  high (it tied opus and fable as verifier at the lowest cost), re-score
  on opus at medium, prep on haiku at low.  Keep the re-score: it found
  the only round-2 defect in 26 loops.
- **Agent types**: the `agentTypes` arg names a type per role; the
  default is the lean `review-loop-reader` (review, re-score, prep) and
  `review-loop-fixer` (verify and fix), and the workflow falls back to
  the default type when they are not installed.
