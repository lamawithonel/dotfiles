#!/usr/bin/env python3
"""Behavior tests for hooks/log-subagent-stop.py.

Each case runs the hook as a subprocess against a synthetic worker
transcript and reads back the served-events and fallback-alert logs.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hookpath import find_hook

HOOK = find_hook("log-subagent-stop.py")


def setUpModule() -> None:
    if HOOK is None:
        raise unittest.SkipTest("log-subagent-stop.py not found in a hooks dir")


def _turn(model: str, **usage: int) -> dict[str, Any]:
    return {"type": "assistant", "message": {"model": model, "usage": usage}}


class SubagentStopTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "state"
        self.transcript = self.root / "agent-a1.jsonl"

    def write(self, records: list[Any]) -> None:
        self.transcript.write_text("\n".join(json.dumps(r) for r in records))

    def dispatch(self, model: str) -> None:
        self.state.mkdir(exist_ok=True)
        line = json.dumps({"agent_id": "a1", "model": model, "tool": "Agent"})
        (self.state / "dispatches.jsonl").write_text(line + "\n")

    def run_hook(self, **extra: Any) -> subprocess.CompletedProcess[str]:
        payload = {
            "session_id": "s1",
            "hook_event_name": "SubagentStop",
            "agent_id": "a1",
            "agent_transcript_path": str(self.transcript),
            **extra,
        }
        env = {**os.environ, "MODEL_SELECTION_STATE_DIR": str(self.state)}
        proc = subprocess.run(
            [sys.executable, str(HOOK)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "")
        return proc

    def read(self, name: str) -> list[dict[str, Any]]:
        path = self.state / name
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]

    def test_served_model_and_tokens_are_backfilled(self) -> None:
        self.dispatch("haiku")
        self.write(
            [
                _turn("claude-haiku-5-5", input_tokens=10, output_tokens=5),
                _turn("claude-haiku-5-5", cache_read_input_tokens=100),
            ]
        )
        self.run_hook()
        (rec,) = self.read("served-events.jsonl")
        self.assertEqual(rec["served_model"], "claude-haiku-5-5")
        self.assertEqual(rec["requested"], "haiku")
        self.assertEqual(rec["tokens"]["total"], 115)
        self.assertFalse(rec["model_fallback"])
        self.assertEqual(self.read("fallback-alerts.jsonl"), [])

    def test_model_fallback_event_flags_and_alerts(self) -> None:
        self.dispatch("claude-opus-5-5")
        self.write(
            [
                _turn("claude-opus-5-5", output_tokens=1),
                {"type": "system", "subtype": "model_fallback", "content": "x"},
                _turn("claude-sonnet-5-5", output_tokens=2),
            ]
        )
        proc = self.run_hook()
        (rec,) = self.read("served-events.jsonl")
        self.assertTrue(rec["model_fallback"])
        self.assertEqual(rec["served_model"], "claude-sonnet-5-5")
        (alert,) = self.read("fallback-alerts.jsonl")
        self.assertEqual(alert["alert"], "model_fallback")
        self.assertIn("served", proc.stderr)

    def test_served_differs_from_request_without_event_flags(self) -> None:
        self.dispatch("opus")
        self.write([_turn("claude-sonnet-5-5", output_tokens=2)])
        self.run_hook()
        (rec,) = self.read("served-events.jsonl")
        self.assertTrue(rec["model_fallback"])

    def test_main_session_stop_is_ignored(self) -> None:
        self.write([_turn("claude-opus-5-5")])
        payload = json.dumps({"session_id": "s1", "hook_event_name": "Stop"})
        env = {**os.environ, "MODEL_SELECTION_STATE_DIR": str(self.state)}
        proc = subprocess.run(
            [sys.executable, str(HOOK)],
            input=payload,
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(self.read("served-events.jsonl"), [])

    def test_missing_transcript_warns_and_exits_zero(self) -> None:
        proc = self.run_hook()
        self.assertIn("warning", proc.stderr)
        self.assertEqual(self.read("served-events.jsonl"), [])


if __name__ == "__main__":
    unittest.main()
