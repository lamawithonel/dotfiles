#!/usr/bin/env python3
"""Tests for the quota and routing rules: the mythos wildcard, fail-closed
ZDR picks, cache-weighted ranking, the local harness, and the token mix."""

import copy
import importlib.util
import json
import os
import unittest
from pathlib import Path
from typing import Any

import registry
from test_score import GLM, Result, ScoreCase, _model, _pi_entry, make_registry

HERE = Path(__file__).resolve().parent
FIXTURE = HERE.parent.parent / "assets" / "fixtures" / "openrouter_zdr.json"
ASTRA = "openai/gpt-6.2-astra"
CARBON = "google/gemini-4-carbon"
PI_ZDR = {"MODEL_SELECTION_PROFILE": "pi-zdr"}
LOCAL = "llama-swap/tiny-bulk"


def _refresh() -> Any:
    spec = importlib.util.spec_from_file_location(
        "refresh_benchmarks", HERE.parent / "refresh-benchmarks.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class MythosWildcardTests(unittest.TestCase):
    ENTRIES = ("openai/gpt-6*astra*", "anthropic/claude-fable-*")

    def test_dotted_astra_is_mythos(self) -> None:
        for mid in (ASTRA, "openai/gpt-6-astra", "openai/gpt-6.3-astra-pro"):
            self.assertTrue(registry.is_mythos(mid, self.ENTRIES), mid)

    def test_other_models_are_not(self) -> None:
        for mid in ("openai/gpt-5.6-sol", "google/gemini-4-carbon"):
            self.assertFalse(registry.is_mythos(mid, self.ENTRIES), mid)


class QuotaCase(ScoreCase):
    def setUp(self) -> None:
        super().setUp()
        pol = self.reg["policy"]
        pol["zdr"] = {"fresh_days": 7}
        pol["cost"]["cache_weights"] = {"read": 0.9, "write": 0.08, "output": 0.02}
        pol["cost"]["cache_cap_per_mtok"] = 2.0
        pol["bands"]["mythos"].append("openai/gpt-6*astra*")
        self.reg["models"][GLM].update(
            zdr_verified=True, zdr_checked_at="2026-11-08T00:00:00Z"
        )

    def add_pi(self, mid: str, price: dict[str, float], **extra: Any) -> None:
        self.reg["models"][mid] = {
            **_model({"high": {"aai": 42.0, "index_cost_usd": 500}}, price),
            **extra,
        }
        self.reg["hosts"]["h1"]["roster"][mid] = {
            **_pi_entry(mid, ["pi-zdr", "pi-enabled"]),
            "price": dict(price),
        }


class ZdrGateTests(QuotaCase):
    def test_unverified_model_is_never_picked(self) -> None:
        self.reg["models"][GLM]["zdr_verified"] = False
        res = self.pick("--band", "bulk", env=PI_ZDR)
        self.assertNotEqual((res.data["pick"] or {}).get("id"), GLM)
        self.assertTrue(self.warned(res, f"skipped {GLM}"))

    def test_stale_check_is_never_picked(self) -> None:
        self.reg["models"][GLM]["zdr_checked_at"] = "2026-10-01T00:00:00Z"
        res = self.pick("--band", "bulk", env=PI_ZDR)
        self.assertNotEqual((res.data["pick"] or {}).get("id"), GLM)

    def test_missing_check_fails_closed(self) -> None:
        del self.reg["models"][GLM]["zdr_checked_at"]
        res = self.pick("--band", "bulk", env=PI_ZDR)
        self.assertNotEqual((res.data["pick"] or {}).get("id"), GLM)

    def test_verified_pick_reports_zdr_verified_true(self) -> None:
        res = self.pick("--band", "bulk", env=PI_ZDR)
        self.assertEqual(res.data["pick"]["id"], GLM)
        self.assertIs(res.data["pick"]["zdr_verified"], True)

    def test_claude_code_harness_has_no_zdr_gate(self) -> None:
        res = self.pick("--band", "sonnet")
        self.assertEqual(res.code, 0)


class CacheWeightedTests(QuotaCase):
    def test_cache_weighted_price_formula(self) -> None:
        pol = self.reg["policy"]
        got = registry.cache_weighted(
            {"input": 2, "output": 10}, {"read": 0.1, "write": 0.1875}, pol
        )
        self.assertAlmostEqual(got or 0, 0.9 * 0.1 + 0.08 * 0.1875 + 0.02 * 10)

    def test_default_cache_prices_follow_input(self) -> None:
        pol = self.reg["policy"]
        got = registry.cache_weighted({"input": 4, "output": 20}, None, pol)
        self.assertAlmostEqual(got or 0, 0.9 * 0.4 + 0.08 * 5 + 0.02 * 20)

    def test_cheaper_cache_price_beats_dearer_blended_price(self) -> None:
        self.add_pi(
            CARBON,
            {"input": 2.0, "output": 10.0},
            zdr_verified=True,
            zdr_checked_at="2026-11-08T00:00:00Z",
            cache_pricing={"read": 0.1, "write": 0.1875},
        )
        res = self.pick("--band", "sonnet", env=PI_ZDR)
        self.assertEqual(res.data["pick"]["id"], CARBON)

    def test_price_over_the_cap_is_skipped(self) -> None:
        self.add_pi(
            "openai/pricey",
            {"input": 8.0, "output": 40.0},
            zdr_verified=True,
            zdr_checked_at="2026-11-08T00:00:00Z",
        )
        res = self.pick("--band", "sonnet", env=PI_ZDR)
        self.assertNotEqual((res.data["pick"] or {}).get("id"), "openai/pricey")
        self.assertTrue(self.warned(res, "cache_cap_per_mtok"))

    def test_astra_is_not_auto_picked_but_a_named_pick_works(self) -> None:
        self.add_pi(
            ASTRA,
            {"input": 0.1, "output": 0.1},
            zdr_verified=True,
            zdr_checked_at="2026-11-08T00:00:00Z",
        )
        for band in ("sonnet", "opus", "bulk"):
            res = self.pick("--band", band, env=PI_ZDR)
            self.assertNotEqual((res.data["pick"] or {}).get("id"), ASTRA, band)
        named = self.pick(
            "--band", "mythos", "--user-named", "--model", ASTRA, env=PI_ZDR
        )
        self.assertEqual(named.data["pick"]["id"], ASTRA)

    def test_mythos_band_exits_3_without_user_named(self) -> None:
        self.assertEqual(self.pick("--band", "mythos", env=PI_ZDR).code, 3)


class ZdrFeedTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rb = _refresh()
        self.data = json.loads(FIXTURE.read_text())

    def test_parse_zdr_groups_endpoints_by_model(self) -> None:
        rows = self.rb.parse_zdr(self.data, min_rows=1)
        self.assertIn(CARBON, rows)
        base = [e for e in rows[CARBON] if e["input"] == 2.0]
        self.assertEqual(len(base), 1)
        self.assertAlmostEqual(base[0]["write"] or 0, 0.1875, places=4)

    def test_too_few_rows_raises(self) -> None:
        with self.assertRaises(self.rb.FeedMinRowsError):
            self.rb.parse_zdr(self.data, min_rows=100)

    def test_verdict_and_cache_price_are_recorded(self) -> None:
        reg = make_registry()
        for mid in (CARBON, "openai/not-zdr"):
            reg["models"][mid] = {
                "variants": {},
                "match": {"openrouter": mid},
                "pricing": {"input": 2.0, "output": 10.0},
                "last_seen": {},
                "boards": {},
            }
        endpoints = self.rb.parse_zdr(self.data, min_rows=1)
        result = self.rb.FeedResult(values=self.rb.zdr_values(reg, endpoints), rows=4)
        self.rb.apply_feed(reg, "openrouter_zdr", result, "2026-11-29", "h1")
        self.assertIs(reg["models"][CARBON]["zdr_verified"], True)
        self.assertIs(reg["models"]["openai/not-zdr"]["zdr_verified"], False)
        self.assertEqual(reg["models"][CARBON]["cache_pricing"]["read"], 0.1)
        self.assertRegex(reg["models"][CARBON]["zdr_checked_at"], r"^\d{4}-\d\d-\d\dT")

    def test_local_models_get_no_zdr_verdict(self) -> None:
        reg = make_registry()
        reg["models"][LOCAL] = {
            "provider": "llama-swap",
            "match": {"openrouter": LOCAL},
            "variants": {},
        }
        self.assertNotIn(LOCAL, self.rb.zdr_values(reg, {}))

    def test_local_harness_survives_a_host_refresh(self) -> None:
        old = copy.deepcopy(make_registry()["hosts"]["h1"])
        old["harnesses"]["local"] = {
            "healthy": True,
            "health_url": "http://localhost:8080/health",
        }
        host = self.rb.build_host(
            old,
            pi_available=True,
            pi_entries=None,
            pi_meta=None,
            claude_available=True,
            claude_results=None,
            now="2026-11-29T00:00:00Z",
        )
        self.assertEqual(
            host["harnesses"]["local"]["health_url"], "http://localhost:8080/health"
        )


class LocalHarnessTests(QuotaCase):
    def setUp(self) -> None:
        super().setUp()
        pol = self.reg["policy"]
        pol["harnesses"]["local"] = dict(pol["harnesses"]["pi"])
        pol["profiles"]["claude-code"]["harnesses"]["local"] = {"billing": "metered"}
        self.reg["hosts"]["h1"]["harnesses"]["local"] = {
            "healthy": True,
            "health_url": "http://localhost:8080/health",
        }
        self.reg["models"][LOCAL] = {
            "provider": "llama-swap",
            "variants": {},
            "pricing": {"input": 0, "output": 0},
            "boards": {},
        }
        self.reg["overrides"][LOCAL] = {
            "placements": {
                "low": {
                    "aai": 22.0,
                    "confidence": "low",
                    "source": "t",
                    "date": "2026-11-29",
                }
            }
        }
        self.reg["hosts"]["h1"]["roster"][LOCAL] = {
            "harness": "local",
            "enabled": True,
            "model_ref": f"{LOCAL}",
            "model_param": None,
            "rosters": [],
            "pi_levels": ["off", "low", "high"],
            "price": {"input": 0, "output": 0},
        }

    def bulk(self, state: str) -> Result:
        return self.pick("--band", "bulk", env={"MODEL_SELECTION_LOCAL": state})

    def test_healthy_local_server_gets_the_bulk_pick_at_zero_cost(self) -> None:
        res = self.bulk("up")
        self.assertEqual(res.data["pick"]["id"], LOCAL)
        self.assertEqual(res.data["pick"]["harness"], "local")
        self.assertEqual(res.data["pick"]["cost_usd"], 0.0)
        self.assertIn("--model " + LOCAL, res.data["pick"]["command"])

    def test_down_server_falls_back_with_a_warning(self) -> None:
        res = self.bulk("down")
        self.assertNotEqual(res.data["pick"]["id"], LOCAL)
        self.assertTrue(self.warned(res, "harness local is down"))

    def test_unreachable_health_url_counts_as_down(self) -> None:
        self.reg["hosts"]["h1"]["harnesses"]["local"]["health_url"] = (
            "http://localhost:9/health"
        )
        res = self.pick("--band", "bulk")
        self.assertNotEqual((res.data["pick"] or {}).get("id"), LOCAL)

    def test_local_models_never_enter_other_bands(self) -> None:
        res = self.pick("--band", "sonnet", env={"MODEL_SELECTION_LOCAL": "up"})
        self.assertNotEqual(res.data["pick"]["id"], LOCAL)


class TokenMixTests(QuotaCase):
    def setUp(self) -> None:
        super().setUp()
        self.reg["policy"]["mix"] = {
            "haiku_or_below": 0.16,
            "sonnet": 0.64,
            "opus_or_above": 0.20,
        }

    def log(self, *recs: dict[str, Any]) -> str:
        path = os.path.join(os.path.dirname(self.path), "dispatches.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            f.writelines(json.dumps(r) + "\n" for r in recs)
        return path

    def rec(self, model: str, effort: str, agent: str, **extra: Any) -> dict[str, Any]:
        return {
            "ts": "2026-11-09T12:00:00Z",
            "tool": "Agent",
            "harness": "claude-code",
            "model": model,
            "effort": effort,
            "agent_id": agent,
            **extra,
        }

    def test_band_mix_is_weighted_by_backfilled_tokens(self) -> None:
        path = self.log(
            self.rec("haiku", "high", "a1"),
            self.rec("sonnet", "medium", "a2"),
            {"ts": "2026-11-09T12:00:00Z", "tool": "Workflow", "model": "workflow"},
        )
        served = os.path.join(os.path.dirname(path), "served-events.jsonl")
        with open(served, "w", encoding="utf-8") as f:
            f.write(json.dumps({"agent_id": "a1", "tokens": {"total": 100}}) + "\n")
            f.write(json.dumps({"agent_id": "a2", "tokens": {"total": 900}}) + "\n")
        res = self.call("--mix", "--log", path)
        tok = res.data["tokens"]
        self.assertEqual(res.code, 0, res.err)
        self.assertEqual(tok["bands"]["haiku"], 100)
        self.assertEqual(tok["bands"]["sonnet"], 900)
        self.assertEqual(tok["mix"]["sonnet"]["share"], 0.9)
        self.assertEqual(tok["workflow"]["dispatches"], 1)
        self.assertEqual(tok["mythos"], {"dispatches": 0, "tokens": 0})
        self.assertEqual(res.data["bands"]["haiku"], 1)

    def test_rows_without_tokens_are_counted_not_guessed(self) -> None:
        res = self.call("--mix", "--log", self.log(self.rec("haiku", "high", "a9")))
        self.assertEqual(res.data["tokens"]["unmeasured_dispatches"], 1)
        self.assertEqual(res.data["tokens"]["basis"], 0)


if __name__ == "__main__":
    unittest.main()
