# Review loop without the Workflow tool

Use this recipe on a harness with no Workflow tool, such as Pi, or when
the Workflow tool cannot load the script (Claude Code: the Agent tool
starts each fresh agent, with `review-loop-reader` for review and
re-score and `review-loop-fixer` for verify and fix, when installed).
`scripts/score.mjs` holds the same gate as the Workflow script, so both
paths stop and keep the best revision the same way.  `<skill>` is the
skill's directory and `<run>` is the plan's `run`.

1. Run SKILL.md steps 1 to 3.  Stop there when the plan says `skip`.
2. Run `node <skill>/scripts/score.mjs <run> <mode>`, where `<mode>` is
   `fix` or `review`.  It prints either:
   - a step (`review`, `verify`, or `rescore`): the prompt for a fresh
     agent and the file to save its reply in; or
   - the exit, in JavaScript Object Notation (JSON): the same result
     the Workflow returns.
3. For a step, start each agent it names as a sub-agent with an empty
   history, through the harness's in-process sub-agent tool.  Give it
   the printed prompt word for word, and save its reply, JSON only, in
   the named file.  Each prompt sends the agent to
   `<skill>/prompts/rules.md` first, so the agent needs read access to
   the skill folder.  A `review` step names one agent per chunk; they may
   run in parallel.
   A `contain` step is no agent: run its command yourself and save the
   JSON it prints, unchanged, in the named file.  When it reports an
   escape, `score.mjs` asks for a fresh verify agent; its reply file
   ends in `-2`.
4. Run step 2 again.  `score.mjs` replays every saved reply each time,
   so a crash or a pause loses nothing.
5. On the exit, continue with SKILL.md steps 5 and 6.

## Rules

- **Paths, not content**: each prompt names files, and `score.mjs`
  writes the task files blind, free of any score, level, verdict, round,
  or fixer note.  Pass the prompt on unchanged.
- **Same mode every run**: pass the same `<mode>` to every `score.mjs`
  run.
- **Bands**: map opus to the strongest model the harness's model
  selector offers, sonnet to the mid band, and haiku to the cheap band.
  Review on the strongest at high effort, re-score on the strongest at
  medium, and verify and fix on the mid band at high.  Measured: sonnet
  tied opus and fable as verifier at the lowest cost.  A verifier or
  reviewer from another model family is optional; among third-party
  reviewers, glm-5.3 at high was the cheapest, with no false alarm on
  the security set.
- **No fresh-context sub-agent**: when the harness cannot start one,
  run only the review step, in `review` mode, and report the result
  without fixing.  A re-review in the same context would grade its own
  work.
- **Malformed reply**: when `score.mjs` says a reply is not JSON, start
  a fresh agent with the same prompt and save its reply over the old
  one.  Expect it from third-party verifiers: one of ten Pi verifier
  outputs did not parse.
