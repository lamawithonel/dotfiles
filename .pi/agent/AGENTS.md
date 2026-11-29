# Global Instructions

Pi loads this file on every run but does not follow imports, so read
these files yourself, with your read tool, before doing anything else:

- Read `~/.pi/agent/AGENTS.local.md` first if it is available.
- Read `~/.agents/AGENTS.md` second.  Also read each file that it
  names with an `@` prefix.

## Execution Channels (Pi)

The delegation guardrails in `~/.agents/AGENTS.md` apply in full.  Pi
specifics:

- Pi runs in the same sandbox as Claude Code.  `allowUnsandboxedCommands`
  is false, and `DBUS_SESSION_BUS_ADDRESS` (Desktop Bus) names the
  filtered agents-dbus socket.  `harness-settings-apply` writes both
  from one source in `~/.config/agents/`.  Never run a command outside
  the sandbox.
- Pi has no skill-load tool.  To load a skill, read its `SKILL.md` at
  the path in your skill catalog.  The `roles`, `delegation-mechanics`,
  and `model-selection` skills sit in `~/.agents/skills/`.
- Start a worker with `subagent`.  Name its `model` and its thinking
  level on every call.  Take the `model_ref` and `effort` from
  `model-selection`, or use the model the user named.
- Run a `mythos`-band model only when the user names it, or when a
  user ruling (`.pact`) authorizes it for that work.  Cite the ruling
  file in the dispatch.
- Start Pi from a shell only through `~/.local/bin/pi-dispatch`.  It
  needs `--model` and `--thinking` on every call, and it fails closed
  on a mythos or fable model with no cited ruling.
- Pi is the offload route: OpenRouter ZDR models (profile `pi-zdr`) run
  autoresearch, eval loops, multi-round reviews, and overflow workers.
  `model-selection` picks the model.  Local llama-swap models take
  bulk work.
- Never run `pi` through a shell to start a worker.  Use `subagent`.
- Send one message to a Claude Code session with this command:
  ```sh
  claude --model claude-haiku-5-5 --effort low --name <sender-session-name> --allowedTools "SendMessage ListAgents" -p 'Use the SendMessage tool to send this exact text to the session named <target-session-name>, then print only the tool result: "<message>"'
  ```
- A Pi session may use this form to send ONE message to a Claude Code
  session.  Use it only to communicate, never to do work.  The class
  rules on who may message whom still apply.
- Set `--name` to your own session name so the receiver sees who sent it.
- Never add `--safe-mode` or `--bare`.  Reason: the failed test used
  `--safe-mode`.
- The route is one way: a reply goes to the `-p` session and is lost when
  it exits.  For an answer, use the Herdr route
  (`delegation-mechanics/references/consultant-questions.md`) or ask through your supervisor.
- A message that contains a single quote breaks the inline form.  Write
  the text to a file, add `Read` to `--allowedTools`, and tell the `-p`
  session to send the file's exact contents.  Verified form (use the
  same `--model`, `--effort`, and `--name` flags as above):
  ```sh
  claude --model claude-haiku-5-5 --effort low --name <sender-session-name> --allowedTools "Read SendMessage ListAgents" -p "Read the file \"<path>\".  Use the SendMessage tool to send its exact contents, unchanged, to the session named <target-session-name>.  Then print only the tool result."
  ```
- Put the worker rules in the PACT worker brief.  Reason: a Pi child
  does not see `~/.agents/AGENTS.md` unless the brief carries it or
  tells the child to read it.
