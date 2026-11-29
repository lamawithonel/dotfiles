# Run rules

These rules bind every command you run and every file you read, whatever
else your task says.  ROOT is {ROOT}, RUN is {RUN}, and the skill folder
is {SKILL}.

- **Checks**: run a test, lint, type check, or build only as a line of
  {RUN}/check-cmds, exactly as written there, unwrapped, from {ROOT}:
  GIT_OPTIONAL_LOCKS=0 PYTHONDONTWRITEBYTECODE=1 env -C {ROOT} LINE.
  Exit 75 means memory is short: stop and report it.  The re-scorer
  runs its checks through the scope.sh command its task names.
- **Directories**: name every path absolutely, or use env -C {ROOT} or a
  tool's own directory flag (git -C DIR).  Never use cd, pushd, or popd
  in a command.
- **Other commands**: besides the command your task names and the check
  lines, run only read-only commands that finish in seconds (git diff,
  git log, cat, sed -n, grep), and only inside {ROOT}, {RUN}, and the
  files the task names.  Give each the same two variables, and write no
  file (no pytest cache, no .pyc).
- **Reads**: read and search only inside {ROOT}, {RUN}, {SKILL}, and the
  files the task names.
- **Network**: use none.  Fetch nothing (curl, wget, pip, git fetch, or
  a web tool) and answer from the repository and the files the task
  names.
- **Refusal**: a refused or denied command is a stop.  Report the command
  and the refusal in your reply, and try no other command for the same
  result.
- **Timeout**: in this rule you are the agent: if an agent's command
  times out and keeps running in the background, that counts as running.
  The agent reports it, and nothing new starts until it has ended.
