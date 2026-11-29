#!/usr/bin/env python3
"""Behavior tests for bin/quota-burn-check: pricing, statuses, and speed."""

import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

BIN = Path(__file__).resolve().parents[5] / ".local" / "bin" / "quota-burn-check"
NOW = "2026-11-29T20:00:00Z"
REG = {
    "models": {
        "anthropic/claude-opus-5.5": {"pricing": {"input": 10.0, "output": 50.0}}
    },
    "policy": {"quota": {"warn_usd_per_day": 500, "overflow_zdr_usd_per_day": 650}},
}


def setUpModule() -> None:
    if not BIN.is_file():
        raise unittest.SkipTest("quota-burn-check not found next to the staged tree")


def _compact(rec: dict[str, Any]) -> str:
    """One line the way Claude Code writes it: no spaces after separators."""
    return json.dumps(rec, separators=(",", ":"))


def _turn(ident: str, day: str, **usage: int) -> str:
    msg = {"id": ident, "model": "claude-opus-5-5", "usage": usage}
    rec = {"type": "assistant", "timestamp": f"{day}T10:00:00.000Z", "message": msg}
    return _compact(rec)


class BurnCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "projects" / "p").mkdir(parents=True)
        self.registry = self.root / "reg.json"
        self.registry.write_text(json.dumps(REG))
        self.state = self.root / "state" / "quota-state.json"

    def session(self, *lines: str, name: str = "s.jsonl") -> None:
        path = self.root / "projects" / "p" / name
        path.write_text("\n".join(lines) + "\n")

    def check(self, *extra: str) -> dict[str, Any]:
        proc = subprocess.run(
            [
                sys.executable,
                str(BIN),
                "--now",
                NOW,
                "--projects",
                str(self.root / "projects"),
                "--registry",
                str(self.registry),
                "--state",
                str(self.state),
                "--cache",
                str(self.root / "cache.json"),
                *extra,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def burn(self, million_output: float) -> str:
        """A turn whose output tokens cost this many dollars at $50/M."""
        return _turn(
            "msg_1", "2026-11-29", output_tokens=int(million_output * 1e6 / 50)
        )


class StatusTests(BurnCase):
    def test_below_warn_is_ok(self) -> None:
        self.session(self.burn(100))
        out = self.check()
        self.assertEqual((out["status"], out["daily_api_eq_usd"]), ("ok", 100.0))

    def test_warn_at_500(self) -> None:
        self.session(self.burn(500))
        self.assertEqual(self.check()["status"], "warn")

    def test_overflow_zdr_at_650(self) -> None:
        self.session(self.burn(650))
        out = self.check()
        self.assertEqual(out["status"], "overflow-zdr")
        self.assertEqual(out["route_workers_to"], "pi-zdr")

    def test_recent_synthetic_limit_error_is_rate_limited(self) -> None:
        limit = {
            "type": "assistant",
            "isApiErrorMessage": True,
            "timestamp": "2026-11-29T18:30:00.000Z",
            "message": {"model": "<synthetic>", "content": "You hit your weekly limit"},
        }
        self.session(self.burn(10), _compact(limit))
        self.assertEqual(self.check()["status"], "rate-limited")

    def test_old_limit_error_is_ignored(self) -> None:
        limit = {
            "type": "assistant",
            "isApiErrorMessage": True,
            "timestamp": "2026-11-28T01:00:00.000Z",
            "message": {"model": "<synthetic>", "content": "weekly limit"},
        }
        self.session(self.burn(10), _compact(limit))
        self.assertEqual(self.check()["status"], "ok")

    def test_text_that_only_mentions_a_limit_is_not_a_hit(self) -> None:
        note = _turn("msg_2", "2026-11-29", output_tokens=1).replace(
            '"usage"', '"text": "the weekly limit", "usage"'
        )
        self.session(note)
        self.assertEqual(self.check()["status"], "ok")


class PricingTests(BurnCase):
    def test_cache_multipliers(self) -> None:
        self.session(
            _turn(
                "msg_1",
                "2026-11-29",
                cache_read_input_tokens=1_000_000,
                cache_creation_input_tokens=1_000_000,
            )
        )
        # 1M read at 0.1 x $10 plus 1M write at 1.25 x $10 = $13.50.
        self.assertEqual(self.check()["daily_api_eq_usd"], 13.5)

    def test_streamed_repeats_of_one_message_count_once(self) -> None:
        self.session(
            _turn("msg_1", "2026-11-29", output_tokens=1_000_000),
            _turn("msg_1", "2026-11-29", output_tokens=2_000_000),
        )
        self.assertEqual(self.check()["daily_api_eq_usd"], 100.0)

    def test_yesterday_is_weekly_not_daily(self) -> None:
        self.session(_turn("msg_1", "2026-11-28", output_tokens=1_000_000))
        out = self.check()
        self.assertEqual(
            (out["daily_api_eq_usd"], out["weekly_api_eq_usd"]), (0.0, 50.0)
        )

    def test_unknown_model_is_counted_unpriced(self) -> None:
        line = _turn("msg_1", "2026-11-29", output_tokens=7).replace(
            "opus-5-5", "mystery-1"
        )
        self.session(line)
        self.assertEqual(self.check()["unpriced_tokens"], 7)


class RunTests(BurnCase):
    def test_dry_run_writes_no_state(self) -> None:
        self.session(self.burn(10))
        self.check("--dry-run")
        self.assertFalse(self.state.exists())

    def test_normal_run_writes_state(self) -> None:
        self.session(self.burn(10))
        self.check()
        self.assertEqual(json.loads(self.state.read_text())["status"], "ok")

    def test_second_run_reads_only_new_bytes(self) -> None:
        self.session(self.burn(10))
        self.check()
        path = self.root / "projects" / "p" / "s.jsonl"
        with path.open("a") as f:
            f.write(_turn("msg_9", "2026-11-29", output_tokens=1_000_000) + "\n")
        self.assertEqual(self.check()["daily_api_eq_usd"], 60.0)

    def test_run_is_fast_and_valid_json(self) -> None:
        self.session(
            *[_turn(f"msg_{n}", "2026-11-29", output_tokens=1) for n in range(2000)]
        )
        began = time.monotonic()
        out = self.check("--dry-run")
        self.assertLess(time.monotonic() - began, 2.0)
        self.assertIn("daily_api_eq_usd", out)
        self.assertFalse(out["partial"])


if __name__ == "__main__":
    unittest.main()
