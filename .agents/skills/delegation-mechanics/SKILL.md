---
name: delegation-mechanics
description: >-
  Start agents and talk to them: channels per harness, Herdr and tmux
  layout, `agent-launch`, the degradation ladder, consultant questions,
  and PACT use.  Use before any Agent, Workflow, subagent, Herdr pane,
  tmux window, or `agent-launch` start; before a question to a
  consultant; before a PACT charter, brief, freeze, ruling, or
  escalation; and before a final or milestone report.
license: Apache-2.0
compatibility: >-
  Claude Code and Pi.  Herdr (`HERDR_ENV=1`) is the first choice.  tmux
  is the fallback.  Works with no multiplexer at a lower level.
metadata:
  owner: agents-config-executive
  design: delegation-revamp
  status: active
allowed-tools: Bash(herdr agent list:*) Bash(herdr agent read:*) Bash(herdr pane read:*) Bash(herdr tab list:*) Bash(herdr pane list:*) Bash(tmux list-windows:*) Bash(tmux capture-pane:*)
---

# Delegation Mechanics

This skill tells you how to start each kind of agent and how to reach
it.  The `roles` skill holds the class duties.  The `model-selection`
skill holds `score.py`.

## Always

- Name `model` and `effort` on every dispatch.  Take both from
  `score.py --pick` (`model-selection` skill), or from the model the
  user named.
- Start every other session (executive, coordinator, consultant, or
  other harness) only through `agent-launch`, except a `claude -p` that
  sends one message (`references/channels.md`).
- `agent-launch --in-pane` starts a session in the current pane.
  `agent-launch restore` restores sessions from `manifest-live.json`.
  A charter keeps the tool allowlist of its position.
- Start workers with the channel in `references/channels.md`, not
  `agent-launch`.  Use the in-process tool on the host's own harness.
  Never run the host's own CLI through Bash.
- Send a charter, ruling, freeze, escalation, and each worker or
  cross-domain brief as PACT.  Send a simple note inside one domain, a
  question, and every report as plain text (reports use fixed fields).
- Probe your level before you start an agent (below).  Use the highest
  level that works.
- Report a drop in level to your supervisor.

## Level probe

```sh
test "${HERDR_ENV:-}" = 1 && herdr agent list >/dev/null   # level 1
test -n "${TMUX:-}" && tmux list-windows >/dev/null        # level 2
```

Exit 0 on line 1: use Herdr.  Exit 0 on line 2: use tmux.  Both fail:
work at level 3 (`references/degradation.md`).

## Pointers

| Need | Read |
| --- | --- |
| Start a worker: Agent, Workflow, `subagent`, other harness | `references/channels.md` |
| Start an executive, coordinator, or consultant | `references/agent-launch.md` |
| Place and name tabs, panes, and windows | `references/layout.md` |
| Work without Herdr or without a multiplexer | `references/degradation.md` |
| Ask a consultant a question | `references/consultant-questions.md` |
| Write or read a charter, brief, freeze, ruling, or report | `references/pact-use.md` |
