#!/usr/bin/env python3
"""Stop and SubagentStop hook: record the model that answered a worker.

At worker exit the hook reads the worker transcript (JSONL) and appends one
line to `served-events.jsonl`, next to the dispatch log:
{ts, session_id, agent_id, requested, served_model, model_fallback, tokens}.
`requested` is the model the dispatch line for that `agent_id` asked for.
`tokens` sums input, output, cache-read, and cache-creation tokens, which
`score.py --mix` uses to weight the band mix.

A transcript record of type `system` and subtype `model_fallback` means a
fallback model answered.  The hook then sets `model_fallback` and appends one
alert line to `fallback-alerts.jsonl` and prints a warning on stderr.  The
same flag is set when the served model differs from the requested one after
canonicalization, so an alias is never flagged.

Directory: $MODEL_SELECTION_STATE_DIR, else
$XDG_STATE_HOME/agents/model-selection.  The dispatch log keeps its own
override, $MODEL_SELECTION_DISPATCH_LOG.

The hook never blocks: it prints nothing on stdout and exits 0 always.
"""

import json
import os
import re
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final

AGENT_ID: Final = re.compile(r"[A-Za-z0-9_-]+")
TOKEN_KEYS: Final = (
    "input_tokens",
    "output_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
)
TAIL_BYTES: Final = 4_000_000


def _warn(text: str) -> None:
    print(f"log-subagent-stop: warning: {text}", file=sys.stderr)


def state_dir(env: Mapping[str, str]) -> str:
    if env.get("MODEL_SELECTION_STATE_DIR"):
        return env["MODEL_SELECTION_STATE_DIR"]
    if env.get("MODEL_SELECTION_DISPATCH_LOG"):
        return os.path.dirname(env["MODEL_SELECTION_DISPATCH_LOG"]) or "."
    state = env.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(state, "agents", "model-selection")


def canonical(model: str) -> str:
    """Fold a model name to one spelling: provider and `[1m]` dropped."""
    name = re.sub(r"\[[^\]]*\]$", "", model.strip().lower())
    for prefix in ("openrouter/", "anthropic/"):
        name = name.removeprefix(prefix)
    return name.replace(".", "-")


def read_transcript(path: str) -> dict[str, Any]:
    """Served model, summed tokens, and fallback events from a transcript."""
    served: str | None = None
    tokens = dict.fromkeys(TOKEN_KEYS, 0)
    fallbacks = 0
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            if rec.get("type") == "system" and rec.get("subtype") == "model_fallback":
                fallbacks += 1
            msg = rec.get("message")
            if not isinstance(msg, dict):
                continue
            model = msg.get("model")
            if isinstance(model, str) and model != "<synthetic>":
                served = model
            usage = msg.get("usage")
            if isinstance(usage, dict):
                for key in TOKEN_KEYS:
                    if isinstance(usage.get(key), int):
                        tokens[key] += usage[key]
    return {
        "served_model": served,
        "tokens": {**tokens, "total": sum(tokens.values())},
        "fallback_events": fallbacks,
    }


def requested_model(dispatch_log: str, agent_id: str) -> str | None:
    """The model the dispatch line for this agent asked for, if logged."""
    try:
        with open(dispatch_log, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - TAIL_BYTES))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("agent_id") == agent_id:
            model = rec.get("model")
            return model if isinstance(model, str) else None
    return None


def transcript_path(data: Mapping[str, Any], agent_id: str) -> str | None:
    direct = data.get("agent_transcript_path")
    if isinstance(direct, str):
        return direct
    session = data.get("transcript_path")
    if isinstance(session, str) and session.endswith(".jsonl"):
        return os.path.join(session[:-6], "subagents", f"agent-{agent_id}.jsonl")
    return None


def append(path: str, record: Mapping[str, Any]) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, (json.dumps(record) + "\n").encode())
    finally:
        os.close(fd)


def build_record(
    data: Mapping[str, Any], env: Mapping[str, str]
) -> dict[str, Any] | None:
    agent_id = data.get("agent_id")
    if not isinstance(agent_id, str) or not AGENT_ID.fullmatch(agent_id):
        return None  # a Stop for the main session, not a worker
    path = transcript_path(data, agent_id)
    if path is None:
        return None
    try:
        found = read_transcript(path)
    except OSError as err:
        _warn(f"cannot read the worker transcript: {err}")
        return None
    folder = state_dir(env)
    dispatch_log = env.get("MODEL_SELECTION_DISPATCH_LOG") or os.path.join(
        folder, "dispatches.jsonl"
    )
    requested = requested_model(dispatch_log, agent_id)
    served = found["served_model"]
    # An alias such as `haiku` is not a mismatch: it is inside the served name.
    differs = bool(
        requested
        and served
        and canonical(requested) != canonical(served)
        and canonical(requested) not in canonical(served)
    )
    return {
        "ts": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "session_id": data.get("session_id"),
        "agent_id": agent_id,
        "agent_type": data.get("agent_type"),
        "requested": requested,
        "served_model": served,
        "model_fallback": found["fallback_events"] > 0 or differs,
        "fallback_events": found["fallback_events"],
        "tokens": found["tokens"],
    }


def main() -> int:
    try:
        data = json.loads(sys.stdin.read())
    except ValueError as err:
        _warn(f"input is not JSON: {err}")
        return 0
    if not isinstance(data, dict):
        _warn("input is not a hook object")
        return 0
    record = build_record(data, os.environ)
    if record is None:
        return 0
    folder = state_dir(os.environ)
    try:
        append(os.path.join(folder, "served-events.jsonl"), record)
        if record["model_fallback"]:
            alert = {**record, "alert": "model_fallback"}
            append(os.path.join(folder, "fallback-alerts.jsonl"), alert)
            _warn(
                f"agent {record['agent_id']} asked for {record['requested']} "
                f"and was served {record['served_model']}"
            )
    except OSError as err:
        _warn(f"cannot append to the served-model log: {err}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
