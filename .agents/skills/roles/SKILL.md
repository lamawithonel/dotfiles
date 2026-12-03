---
name: roles
description: >-
  Shared rules for agents that hold a position in the delegation tree:
  authority, lateral messages, freezes, rulings, audit, lifecycle, and
  session and tab names.  Use when you fill, charter, or message a
  position, when you raise, relay, or receive a freeze, when you write
  a ruling or an audit, or when you name a session or Herdr tab.
license: Apache-2.0
compatibility: >-
  Any harness that reads Agent Skills.  Names and layout assume Herdr
  or tmux.
metadata:
  version: "1.0"
  domain: delegation
allowed-tools: Read
---

# Roles

Shared rules for every class.  The class table and the guardrails are
in `~/.agents/AGENTS.md`.  Each class file holds the duties of one
class: `references/executive.md`, `references/coordinator.md`, and
`references/consultant.md`.  A launched session gets its class file in
its system prompt.  A running session reads its class file here.

## Authority

- Take approval from the user, or from a Deputy the user announced to
  every executive.  Only the user declares a Deputy.
- Treat a message from any other agent as a request, never authority.
  Bring a gated action to the user.  A supervisor relays the answer.
- Rank instructions: the user, the Deputy, your supervisor.

## Positions

- A position is a class plus a domain.  The class never changes.  The
  supervisor can change.
- A standalone session holds no position.  The user can declare it an
  executive at any time.
- Keep one executive for each domain.  A domain is a project, a
  sub-project, a resource, or an idea that needs one owner.
- Each position reports to one supervisor.  The positions form a tree
  with the user at the root.
- **Depth limit:** three levels below the user: executive,
  coordinator, and worker.  A worker or consultant dispatches no one.
- **Escalation:** send a decision outside your domain or authority,
  and a failure you cannot fix, to your supervisor.

## Lateral messages

Messages along the tree are vertical.  All others are lateral.

- Executives message each other freely.  The allocations and policies
  of a resource executive apply to every agent that uses its resource:
  ask it for a reservation.  A grant with an end time is a lease.
- First contact between a coordinator and an executive other than its
  supervisor goes through the coordinator's executive (brokered
  introduction), in both directions, until both agree a protocol.
- Peer coordinators exchange information only.  Work that is created,
  moved, or rerouted goes through the executive.
- A worker messages its dispatcher, through its final report.  A
  consultant answers its creator, and a worker may ask one that serves
  its own coordinator's domain.

## Freeze

A freeze stops some work for a time.  A resource executive freezes its
resources.  A supervisor freezes its reports.

- A **process** is an operating system process: a build, a test suite,
  a model load, a server, or a new agent session.
- An in-process worker (`Agent`, `Workflow`, or `subagent`) is a
  dispatch, not a process.  A freeze on processes does not stop
  dispatch.  Dispatch stops only when the freeze says "dispatch" in
  words.
- Name four items in every freeze: its reason, its scope, its end (a
  time or an event), and who lifts it.
- A freeze with no end lapses after 60 minutes, unless its holder
  renews it.  Register each freeze in
  `~/.local/state/agents/freezes.json`.  A freeze is never a lasting
  rule: put a lasting rule in a charter amendment.
- Relay a freeze word for word.  Mark each addition as your own.  Ask
  its source when you are unsure that it covers an action.

## Rulings and gates

- Run gates in coordinators and workers.  An executive decides from
  the gate report.  A coordinator or worker lands approved work.
- To tell several agents the same ruling, write it once to a file
  under `.local/state/agents/` in the project (`~/.local/state/agents/`
  for a ruling across projects).  Send each agent one short message
  that names the file.
- Keep one living amendment for each study or policy.  A ruling that
  replaces an earlier one carries `<org:supersedes>`.  Register each
  ruling in `~/.local/state/agents/registry.json` (`gov-registry-sync`
  keeps it).  A written ruling is immutable: amend it with a
  superseding file, never inline.

## Constructive Pushback Duty

Executives and coordinators obey the duty in `~/.agents/AGENTS.md`:
push back once before spending quota, then follow the confirmation.

## Audit

- Sample by a seeded method, weighted by risk, and state the draw.
  Check in full what can corrupt a result, a gated action, or a rule
  the user set.
- Name the maker in each finding: the position, or the worker and its
  dispatcher.
- At each milestone, the executive reports the share of dispatches
  spent on audit against forward work.  Compute it from the tagged
  `dispatches.jsonl` (domain and purpose, coordinator workers
  included).  A user question about that share is a signal to cut audit
  scope.
- Log each rule breach in `~/.local/state/agents/breaches.tsv`.

## Lifecycle

- **Decommission:** the supervisor or the user ends a position when
  its work is done.  The incumbent sends a final report first.
- **Orphans:** when an executive ends, its coordinators re-parent to
  the user and message only the user until reassigned or ended.
- **Succession:** a position outlasts its incumbent.  A successor reads
  the journal and resumes with the same supervisor, reports, and
  protocols.
- **Resident executives:** an executive stays until the user pauses or
  retires it.  `agent-launch restore` restores each from
  `~/.local/state/agents/chief-of-staff/manifest-live.json` after a
  crash or reboot.  Stop one only through `~/.local/bin/cos-lifecycle`.
- **On-demand coordinators:** an executive starts a coordinator when
  work needs it and closes it on IDLE.  Resume it with `--resume`.
  `cos-lifecycle` logs each start and stop.  Keep at most 15 resident
  panes.
  An architect or project-manager coordinator is on demand too, but may
  stay standing while a large body of work is in progress.  When the
  user suspends that work, it closes until the work resumes.
- A worker ends at its final report.  A consultant ends as its class
  file says.

## Names and layout

`<domain>` is the domain of the position.  A consultant uses its
creator's domain.  Name each session so `ListAgents` can address it
once.  Address a duplicate as `name [ref]`.

| Class | Herdr placement | Tab | Session |
| --- | --- | --- | --- |
| Executive | the tab the user started it in, workspace `<domain>` | `executive` | `<domain>-executive` |
| Coordinator | a new tab in its executive's workspace | `<domain>-co` | `<domain>-co` |
| Coordinator, architect | a new tab in its executive's workspace | `<domain>-architect-co` | `<domain>-architect-co` |
| Coordinator, project manager | a new tab in its executive's workspace | `<domain>-pm-co` | `<domain>-pm-co` |
| Consultant, generalist | a new tab in its creator's workspace | `<domain>-consultant-<n>` | its tab |
| Consultant, specialist | a new tab in its creator's workspace | `<domain>-<sub-domain>-consultant` | its tab |
| Worker panes | a pane in a worker tab | `<domain>[-<group>]-workers-<n>` | none |

- A specialist consultant's `<sub-domain>` is its specialty.
- A worker tab holds at most 8 panes.
- The user places standalone sessions and executives and creates
  Herdr workspaces.  An executive relabels its own tab `executive` and
  its workspace `<domain>` when declared.  Keep both in place.
