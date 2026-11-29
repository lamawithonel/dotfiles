"""Tests for ~/.local/bin/gov-registry-sync with temp governance files."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(
    os.environ.get(
        "GOV_REGISTRY_SYNC",
        Path(__file__).resolve().parents[3] / ".local/bin/gov-registry-sync",
    )
)
NS = 'xmlns="urn:pact:taxonomy:1.0" xmlns:org="urn:pact:org:1.0" version="1.0"'
HOUR = 3600


def ruling(extra: str = "") -> str:
    return (
        f"<org:ruling {NS}><org:issuer>user</org:issuer>"
        f"{extra}<org:decision>d</org:decision><org:applies-to>a</org:applies-to>"
        "<org:reason>r</org:reason></org:ruling>"
    )


def freeze(end: str, extra: str = "") -> str:
    return (
        f"<org:freeze {NS}><org:issuer>boss</org:issuer><org:reason>r</org:reason>"
        f"<org:scope>s</org:scope><org:end>{end}</org:end>{extra}"
        "<org:covers-dispatch>true</org:covers-dispatch></org:freeze>"
    )


@pytest.fixture
def state(tmp_path: Path) -> Path:
    d = tmp_path / "state"
    d.mkdir()
    return d


def put(d: Path, name: str, body: str, age_s: int = 0) -> None:
    path = d / name
    path.write_text(body)
    stamp = time.time() - age_s
    os.utime(path, (stamp, stamp))


def sync(d: Path, out: Path | None = None, *args: str):
    env = {**os.environ, "GOV_NOW": str(int(time.time()))}
    cmd = [str(SCRIPT), "--scan", str(d), "--out", str(out or d), *args]
    return subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)


def load(d: Path, name: str):
    return json.loads((d / name).read_text())


def test_writes_all_three_files(state: Path, tmp_path: Path) -> None:
    put(state, "a-ruling-2026-11-01.pact", ruling())
    out = tmp_path / "out"
    assert sync(state, out).returncode == 0
    assert {p.name for p in out.iterdir()} == {
        "registry.json",
        "freezes.json",
        "breaches.tsv",
    }
    entry = load(out, "registry.json")[0]
    assert entry["id"] == "a-ruling-2026-11-01"
    assert entry["type"] == "ruling"
    assert entry["status"] == "active"
    assert entry["issued_at"] == "2026-11-01"
    assert entry["issuer"] == "user"


def test_supersedes_marks_the_old_file(state: Path) -> None:
    put(state, "old-ruling-2026-11-01.pact", ruling())
    put(
        state,
        "new-ruling-2026-11-02.pact",
        ruling(
            "<org:supersedes>~/x/old-ruling-2026-11-01.pact, in part</org:supersedes>"
        ),
    )
    sync(state)
    reg = {e["id"]: e for e in load(state, "registry.json")}
    assert reg["old-ruling-2026-11-01"]["status"] == "superseded"
    assert reg["old-ruling-2026-11-01"]["superseded_by"] == ["new-ruling-2026-11-02"]
    assert reg["new-ruling-2026-11-02"]["supersedes"] == ["old-ruling-2026-11-01"]
    assert reg["new-ruling-2026-11-02"]["status"] == "active"


def test_override_glob_archives(state: Path) -> None:
    put(state, "persona-eval-ruling-2026-11-20.pact", ruling())
    put(state, "keep-ruling-2026-11-20.pact", ruling())
    (state / "registry-overrides.json").write_text('{"archived": ["*persona*.pact"]}')
    sync(state)
    reg = {e["id"]: e["status"] for e in load(state, "registry.json")}
    assert reg["persona-eval-ruling-2026-11-20"] == "archived"
    assert reg["keep-ruling-2026-11-20"] == "active"


def test_open_ended_freeze_lapses_after_sixty_minutes(state: Path) -> None:
    put(
        state, "x-freeze-2026-11-23.pact", freeze("until the engagement ends"), 2 * HOUR
    )
    put(state, "y-freeze-2026-11-23.pact", freeze("until the engagement ends"), 600)
    sync(state)
    fr = {f["id"]: f for f in load(state, "freezes.json")}
    assert fr["x-freeze-2026-11-23"]["lapsed"] is True
    assert fr["x-freeze-2026-11-23"]["status"] == "lapsed"
    assert fr["y-freeze-2026-11-23"]["lapsed"] is False
    assert fr["y-freeze-2026-11-23"]["status"] == "active"
    assert fr["y-freeze-2026-11-23"]["covers_dispatch"] is True


def test_dated_future_end_does_not_lapse(state: Path) -> None:
    end = time.strftime("%Y-%m-%d %H:%M", time.gmtime(time.time() + 5 * HOUR))
    put(state, "z-freeze-2026-11-23.pact", freeze(f"until {end}"), 3 * HOUR)
    sync(state)
    fr = load(state, "freezes.json")[0]
    assert fr["lapsed"] is False
    assert fr["expires_at"] is not None


def test_lifted_freeze_is_archived(state: Path) -> None:
    put(
        state,
        "l-freeze-2026-11-24.pact",
        freeze("only my word", "<org:lifted>LIFTED by the user</org:lifted>"),
        5 * HOUR,
    )
    sync(state)
    assert load(state, "freezes.json")[0]["status"] == "lifted"
    assert load(state, "registry.json")[0]["status"] == "archived"


def test_no_active_lapsed_freeze_ever(state: Path) -> None:
    put(state, "x-freeze-2026-11-23.pact", freeze("open"), 9 * HOUR)
    sync(state)
    assert [
        f
        for f in load(state, "freezes.json")
        if f["status"] == "active" and f["lapsed"]
    ] == []


def test_breaches_keeps_rows_and_adds_seed(state: Path) -> None:
    head = "date\tdomain\tmaker\tdispatcher\trule\tdetection_mode\tstatus"
    (state / "breaches.tsv").write_text(f"{head}\nR1\n")
    (state / "breaches-seed.tsv").write_text("R2\n")
    sync(state)
    lines = (state / "breaches.tsv").read_text().splitlines()
    assert lines == [head, "R1", "R2"]
    sync(state)
    assert (state / "breaches.tsv").read_text().splitlines() == lines


def test_breaches_header_only_without_seed(state: Path) -> None:
    sync(state)
    assert (
        (state / "breaches.tsv").read_text().splitlines()[0].startswith("date\tdomain")
    )
    assert len((state / "breaches.tsv").read_text().splitlines()) == 1


def test_check_passes_after_sync_and_fails_on_drift(state: Path) -> None:
    put(state, "a-ruling-2026-11-01.pact", ruling())
    assert sync(state, None, "--check").returncode == 1
    sync(state)
    assert sync(state, None, "--check").returncode == 0
    put(state, "b-ruling-2026-11-02.pact", ruling())
    res = sync(state, None, "--check")
    assert res.returncode == 1
    assert "out of date" in res.stdout


def test_check_flags_a_file_that_does_not_parse(state: Path) -> None:
    put(state, "bad-ruling-2026-11-01.pact", "<org:ruling")
    sync(state)
    res = sync(state, None, "--check")
    assert res.returncode == 1
    assert "does not parse" in res.stdout
