#!/usr/bin/env python3
"""PostToolUse hook: append one line per real model dispatch to a log.

A dispatch is an `Agent` call that names a model, or a Bash command that
runs `pi --model M --thinking T` or `claude --model M --effort E` as a
command word (after `;`, `&&`, `|`, `$(`, a wrapper such as `env` or
`nice`, or a Herdr `--`).  The command is split with `shlex`, so a quoted
string such as "pi --model foo" is one word and never a dispatch.  A model
or effort that is not a literal in the allowlists (a `$var`, `{e}`, or an
unknown effort) drops the row.  Each one
becomes a JSON line {ts, session_id, tool, harness, model, model_canonical,
effort} in
$MODEL_SELECTION_DISPATCH_LOG, else
$XDG_STATE_HOME/agents/model-selection/dispatches.jsonl.  `score.py --mix`
reads the log and assigns bands at report time.

`model` is the alias that was requested.  A fallback model can answer
instead.  An `Agent` line therefore also holds `agent_id` and
`agent_transcript` (the worker's transcript), and `served_model` (the
model that answered, from that transcript) when the transcript already
has an answer.  A background worker is still running when this hook
fires, so `score.py --mix` reads `agent_transcript` later.

`harness` is `claude-code`, `pi`, or `local`.  `model_canonical` folds the
requested alias or ID to one spelling (`haiku` becomes the roster's newest
haiku), so an alias is never counted as a mismatch.  An Agent line may carry
`domain` and `purpose` (`audit` or `forward`) from the tool input or from a
`purpose:` or `domain:` line of the prompt.  A Workflow call logs one line
with tool `Workflow`; its agents are not counted: PostToolUse fires once per
Workflow call.

The hook never blocks: it prints nothing on stdout and exits 0 always.
Malformed input and write errors print a warning on stderr.
"""

import json
import os
import re
import shlex
import sys
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Final

EFFORT_FLAG: Final = {"pi": "thinking", "claude": "effort"}
HARNESS: Final = {"pi": "pi", "claude": "claude-code"}
HARNESS_NAMES: Final = {
    "claude": "claude-code",
    "claude-code": "claude-code",
    "claude_code": "claude-code",
    "pi": "pi",
    "local": "local",
}
EFFORTS: Final = frozenset(
    ("off", "minimal", "low", "medium", "high", "xhigh", "max", "single")
)
MODEL_OK: Final = re.compile(r"[A-Za-z0-9~][A-Za-z0-9._:/@+~\[\]-]*")
DOMAIN_OK: Final = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
PURPOSES: Final = frozenset(("audit", "forward"))
TAG_LINE: Final = re.compile(
    r"^[ \t]*(purpose|domain)[ \t]*[:=][ \t]*([\w-]+)", re.IGNORECASE | re.MULTILINE
)
AGENT_ID: Final = re.compile(r"[A-Za-z0-9_-]+")
OPERATORS: Final = frozenset((";", "&", "&&", "|", "||", "(", ")", ";;", "|&"))
WRAPPERS: Final = frozenset(
    ("env", "nice", "choom", "timeout", "exec", "command", "time", "sudo", "setsid")
)
ASSIGN: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
ALIAS_DASH: Final = re.compile(r"\[[^\]]*\]$")
REGISTRY: Final = "~/.agents/model-benchmarks.json"


def _warn(text: str) -> None:
    print(f"log-dispatch: warning: {text}", file=sys.stderr)


def log_path(env: Mapping[str, str]) -> str:
    if env.get("MODEL_SELECTION_DISPATCH_LOG"):
        return env["MODEL_SELECTION_DISPATCH_LOG"]
    state = env.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(state, "agents", "model-selection", "dispatches.jsonl")


def canonical_harness(name: object) -> str | None:
    """`claude-code`, `pi`, or `local`; any other spelling is not a harness."""
    return HARNESS_NAMES.get(name.lower()) if isinstance(name, str) else None


def _version_key(model_id: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", model_id))


def canonical_model(model: str, env: Mapping[str, str]) -> str:
    """The spelling score.py counts: provider and `[1m]` dropped, dots dashed.

    A bare alias (`haiku`) names the newest roster model whose
    `model_param` is that alias, so it matches the model that answers.
    """
    name = ALIAS_DASH.sub("", model.strip().lower())
    if "/" not in name:
        path = env.get("MODEL_SELECTION_REGISTRY") or os.path.expanduser(REGISTRY)
        try:
            with open(path, encoding="utf-8") as f:
                hosts = json.load(f).get("hosts", {})
        except (OSError, ValueError, AttributeError):
            hosts = {}
        found = [
            mid
            for host in hosts.values()
            for mid, entry in host.get("roster", {}).items()
            if isinstance(entry, dict) and entry.get("model_param") == name
        ]
        if found:
            name = ALIAS_DASH.sub("", max(found, key=_version_key).lower())
    for prefix in ("openrouter/", "anthropic/"):
        name = name.removeprefix(prefix)
    return name.replace(".", "-")


def _command_start(words: Sequence[str]) -> Iterator[int]:
    """Indexes where a pi or claude command word starts in one segment."""
    ok = True
    for i, word in enumerate(words):
        base = word.rsplit("/", 1)[-1]
        if ok and base in HARNESS:
            yield i
            return
        if word == "--":
            ok = True
        elif ASSIGN.match(word) or base in WRAPPERS or word.startswith("-") or word.isdigit():
            continue
        else:
            ok = False


def _option(words: Sequence[str], name: str) -> str | None:
    """The value of `--name V` or `--name=V`; the last one wins."""
    value = None
    for i, word in enumerate(words):
        if word == f"--{name}" and i + 1 < len(words):
            value = words[i + 1]
        elif word.startswith(f"--{name}="):
            value = word.split("=", 1)[1]
    return value


def _segment_dispatch(words: Sequence[str]) -> dict[str, Any] | None:
    for start in _command_start(words):
        binary = words[start].rsplit("/", 1)[-1]
        rest = words[start + 1 :]
        model = _option(rest, "model")
        effort = _option(rest, EFFORT_FLAG[binary])
        if model is None or not MODEL_OK.fullmatch(model):
            return None
        if effort is not None and effort not in EFFORTS:
            return None
        local = model.startswith(("llama-swap/", "strata/"))
        return {
            "harness": "local" if local else HARNESS[binary],
            "model": model,
            "effort": effort,
        }
    return None


def shell_dispatches(command: str) -> Iterator[dict[str, Any]]:
    """Dispatches in a shell command; a quoted string is one word, never a command."""
    lex = shlex.shlex(command.replace("`", " ; "), posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    try:
        words = list(lex)
    except ValueError:  # an unbalanced quote: not a command we can trust
        return
    segment: list[str] = []
    for word in [*words, ";"]:
        if word not in OPERATORS:
            segment.append(word)
            continue
        found = _segment_dispatch(segment)
        if found:
            yield found
        elif segment[:1] == ["herdr"] and "--" in segment:
            tail = segment[segment.index("--") + 1 :]
            if len(tail) == 1 and " " in tail[0]:
                yield from shell_dispatches(tail[0])
        segment = []


def _tags(tool_input: Mapping[str, Any]) -> dict[str, str]:
    """Optional `domain` and `purpose` tags for the audit-share count."""
    found: dict[str, str] = {}
    prompt = tool_input.get("prompt")
    if isinstance(prompt, str):
        found = {k.lower(): v.lower() for k, v in TAG_LINE.findall(prompt[:4000])}
    for key in ("domain", "purpose"):
        if isinstance(tool_input.get(key), str):
            found[key] = tool_input[key].strip().lower()
    out: dict[str, str] = {}
    if found.get("purpose") in PURPOSES:
        out["purpose"] = found["purpose"]
    if DOMAIN_OK.fullmatch(found.get("domain", "")):
        out["domain"] = found["domain"]
    return out


def dispatches(tool: str, tool_input: Mapping[str, Any]) -> list[dict[str, Any]]:
    if tool == "Workflow":
        return [{"harness": "claude-code", "model": "workflow", "effort": None}]
    if tool == "Agent":
        model = tool_input.get("model")
        if tool_input.get("subagent_type") == "fork" or not isinstance(model, str):
            return []
        if not model.strip():
            return []
        effort = tool_input.get("effort")
        return [
            {
                "harness": "claude-code",
                "model": model,
                "effort": effort,
                **_tags(tool_input),
            }
        ]
    command = tool_input.get("command")
    if tool == "Bash" and isinstance(command, str):
        return list(shell_dispatches(command))
    return []


def served_model(path: str) -> str | None:
    """The model of the last assistant turn in a transcript, if any.

    Keep in step with `served_model` in score.py.
    """
    found = None
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    msg = json.loads(line).get("message")
                except (ValueError, AttributeError):
                    continue
                model = msg.get("model") if isinstance(msg, dict) else None
                if isinstance(model, str) and model != "<synthetic>":
                    found = model
    except OSError:
        return None
    return found


def agent_fields(data: Mapping[str, Any]) -> dict[str, Any]:
    """`agent_id`, `agent_transcript`, and `served_model` for an Agent call."""
    response = data.get("tool_response")
    agent = response.get("agentId") if isinstance(response, dict) else None
    if not isinstance(agent, str) or not AGENT_ID.fullmatch(agent):
        return {}
    fields: dict[str, Any] = {"agent_id": agent}
    session = data.get("transcript_path")
    if isinstance(session, str) and session.endswith(".jsonl"):
        path = os.path.join(session[:-6], "subagents", f"agent-{agent}.jsonl")
        fields["agent_transcript"] = path
        served = served_model(path)
        if served:
            fields["served_model"] = served
    return fields


def _canon(row: Mapping[str, Any], env: Mapping[str, str]) -> dict[str, str]:
    model = row["model"]
    if model == "workflow":
        return {}
    return {"model_canonical": canonical_model(model, env)}


def append(path: str, lines: list[str]) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        for line in lines:
            os.write(fd, line.encode())  # one short O_APPEND write per line
    finally:
        os.close(fd)


def main() -> int:
    try:
        data = json.loads(sys.stdin.read())
    except ValueError as err:
        _warn(f"input is not JSON: {err}")
        return 0
    if not isinstance(data, dict) or not isinstance(data.get("tool_input"), dict):
        _warn("input is not a hook object with a tool_input object")
        return 0
    found = dispatches(str(data.get("tool_name")), data["tool_input"])
    if not found:
        return 0
    ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    base = {"ts": ts, "session_id": data.get("session_id"), "tool": data["tool_name"]}
    extra = agent_fields(data) if data["tool_name"] == "Agent" else {}
    lines = [
        json.dumps({**base, **d, **_canon(d, os.environ), **extra}) + "\n"
        for d in found
    ]
    try:
        append(log_path(os.environ), lines)
    except OSError as err:
        _warn(f"cannot append to the dispatch log: {err}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
