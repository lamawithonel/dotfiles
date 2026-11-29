#!/usr/bin/env python3
"""Checks on the staged registry's local llama-swap models (item B5)."""

import json
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import registry

REGISTRY = Path(__file__).resolve().parents[5] / ".agents" / "model-benchmarks.json"
HOST = "lama-pc-01"


def setUpModule() -> None:
    if not REGISTRY.is_file():
        raise unittest.SkipTest("staged model-benchmarks.json not found")


class LocalRegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.reg: dict[str, Any] = json.loads(REGISTRY.read_text())
        self.host = self.reg["hosts"][HOST]
        self.local = {
            mid: e for mid, e in self.host["roster"].items() if e["harness"] == "local"
        }

    def test_registry_validates(self) -> None:
        self.assertEqual(registry.validate(self.reg), [])

    def test_three_to_five_local_models_cost_nothing(self) -> None:
        self.assertTrue(3 <= len(self.local) <= 5, sorted(self.local))
        for mid, entry in self.local.items():
            self.assertEqual(entry["price"], {"input": 0, "output": 0}, mid)
            self.assertTrue(entry["model_ref"].startswith("llama-swap/"), mid)

    def test_local_models_sit_in_the_bulk_and_haiku_bands(self) -> None:
        for mid in self.local:
            placed = self.reg["overrides"][mid]["placements"]
            for effort, spot in placed.items():
                band = registry.band_of(spot["aai"], mid, self.reg["policy"])
                self.assertIn(band, ("bulk", "haiku"), f"{mid} {effort}")
        bands = {
            registry.band_of(
                next(iter(self.reg["overrides"][m]["placements"].values()))["aai"],
                m,
                self.reg["policy"],
            )
            for m in self.local
        }
        self.assertEqual(bands, {"bulk", "haiku"})

    def test_local_harness_has_a_health_check_and_a_profile(self) -> None:
        state = self.host["harnesses"]["local"]
        self.assertTrue(state["health_url"].startswith("http://localhost"))
        profile = self.reg["policy"]["profiles"]["claude-code"]["harnesses"]
        self.assertIn("local", profile)
        self.assertIn("local", self.reg["policy"]["harnesses"])

    def test_local_models_are_never_zdr_checked(self) -> None:
        for mid in self.local:
            self.assertNotIn("zdr_verified", self.reg["models"][mid])


if __name__ == "__main__":
    unittest.main()
