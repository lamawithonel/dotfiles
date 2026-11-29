# PACT Use and Reports

Use this file to write or read an agent instruction or a report.

PACT is the XML format for charters, rulings, freezes, escalations,
and worker or cross-domain briefs.  Simple notes inside one domain,
questions, and reports stay plain text.  Its files are
in `~/.agents/schemas/`: `pact-1.0.xsd` (core), `pact-org` (the profile
with the types below), `pact-lint.sh` (the lint script), and `examples/`.
Copy the example of the type you write, then fill it.  PACT is a draft:
the examples are the authority on element names.

## Document types

| Type | Sender to receiver | Use it to | Persona |
| --- | --- | --- | --- |
| charter | executive to coordinator | found a coordinator position | none |
| worker brief | dispatcher to worker | give one work package | none |
| consultation | creator to consultant | state the consultant's domain and purpose | none |
| freeze | supervisor, or a resource executive, to its reports | stop some work for a time | none |
| ruling | executive to several agents | tell all of them one decision | none |
| escalation | any agent to its supervisor | raise a decision or failure above your authority | none |

- Charter: send it as the first prompt (`agent-launch --first-prompt`).
  Name the position, supervisor, milestones, model, and effort.  Point
  to a short onboarding digest.  Never ask the coordinator to read files
  in full.
- Worker brief: send it as the dispatch prompt (`channels.md`).  It
  carries the worker's rules, because a worker has no class file.  The
  dispatcher may name the fields it wants back in `output`.
- Consultation: send it as the consultant's first prompt.
- Question: type plain text with `herdr agent prompt`
  (`consultant-questions.md`).
- Freeze: follow the `roles` skill (reason, scope, end, who lifts it;
  `freezes.json`; 60-minute lapse).  Say "dispatch" in the scope only
  when it covers dispatch.  Name the freeze file in the relay source,
  and run `pact-lint.sh` to check the quote against it.
- Ruling: follow the `roles` skill (one file, one short message to each
  receiver, `<org:supersedes>`, `registry.json`, immutable after
  writing).
- Escalation: state the decision or failure, what you tried, and what
  you need.

## Write a PACT document

- Write a `<persona name="...">` in an agent definition, and in no
  other document (user ruling:
  `~/.local/state/agents/persona-rule-ruling-2026-11-20.pact`).  The
  name is required: not blank, and no `{{` or `}}`.  Leave the persona
  empty (`<persona name="..."/>`) by default.  Persona text, when an
  agent needs it, holds a short identity and working method.  Name no
  people, studios, or works as taste references unless the user
  approves it for that agent.  Give a creative worker its persona
  through an agent definition, never a worker brief.  State the role
  of an agent in the `<role>` element.
- Write in STE: short imperative sentences.  Declare technical names
  and verbs in the glossary (`glossary` and `term`).
- Write `priority="critical"` with `required="true"` for a rule that
  must hold.  Never write `priority="MUST"`.
- Give paths, not file dumps.  Give one runnable verification command.
- Keep a brief under 2,000 tokens.  Put no raw conversation history in
  it.  Give an editing worker one pinned write root and a turn or token
  cap.
- Cover four fields in a worker brief: objective, output format, tool
  and source guidance, and boundaries.  Give each file one writer.
- Give a research worker read-only tools, one named output file as its
  only allowed write, and a cap on its summary.
- Name the model and effort at dispatch.  The brief does not set them.
- At `xhigh`, `max`, or `low` effort, copy the matching worker line
  (rules 7 and 8 of the `model-selection` `references/effort.md`) into
  the brief.
- Lint before you send: `~/.agents/schemas/pact-lint.sh <file>`
  (`xmllint` plus the required elements of the type).  Never reject a
  received message that fails validation.  Read what you can.
- Name the file `*.pact` (MIME `application/pact+xml`).  A PACT body in
  a file that its harness needs under another extension (an agent
  definition `.md`) keeps that extension.

## Reports

Reports are plain text with fixed fields, not PACT.  Workflow agents
return JSON that follows their schema.

### Final report

A worker, coordinator, or executive sends it when its work package or
position ends.  Send only this, with `file:line` references.

- Status: `SUCCESS`, `BLOCKED`, `PARTIAL`, or `REFUSED (<category>)`.
  - `PARTIAL`: list the items declined on policy grounds.
  - `REFUSED (<category>)`: list the declined items.  The category is
    `cyber`, `bio`, `medical`, or `other`.
  - On `PARTIAL` or `REFUSED`, the receiver follows the refusal rules of
    the `model-selection` skill.
- Verification command and its exit code, with the counts of tests
  passed and failed.
- Modified or created files, with `file:line` references.
- Summary of decisions.  A coordinator or executive adds its open
  items and protocols.

### Milestone report

A coordinator sends it to its executive.  An executive sends it to the
user.  After it, the sender goes on to its next stage.

- Position (class and domain), milestone (name from the charter), and
  state: `on track`, `blocked`, or `done`.
- Done since the last report, with paths, and the next stage.
- Decisions needed, or `none`.
- Audit share: the share of dispatches spent on audit against forward
  work.  The executive reports it, computed from the tagged
  `dispatches.jsonl`.
- Level: the level of the ladder, when it dropped (`degradation.md`).
