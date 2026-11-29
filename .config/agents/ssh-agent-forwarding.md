# SSH agent forwarding into the sandbox

Claude Code and Pi sessions reach the GnuPG agent SSH socket
through `SSH_AUTH_SOCK=/run/user/1000/gnupg/S.gpg-agent.ssh`.
`portable.local.json` sets it in the Claude `env` block.
`pi/portable.json` exports it in `shellCommandPrefix`.  The other
GnuPG sockets stay in `denyRead`.

## Pre-push check

Run this before a `git push` or `jj git push` over SSH:

    timeout 15 ssh-add -l

- Exit 0 or 1: the agent answered.  Exit 1 only means it holds no
  key.  Go on with the push.
- Exit 124: the agent is locked or waits for a PIN or a touch.  Do
  not push.  Ask the user to unlock the agent, then run the check
  again.
- Exit 2 or any other code: no agent socket.  Do not push.  Report it.

The 15-second limit keeps a push from waiting on an agent prompt
that nobody sees.  An SSH prompt shows no context, so send a push
notification first, as `AGENTS.local.md` requires.
