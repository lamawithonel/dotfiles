"""Tests for ~/.local/bin/cos-lifecycle with a stub herdr and temp state."""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(
    os.environ.get(
        "COS_LIFECYCLE",
        Path(__file__).resolve().parents[3] / ".local/bin/cos-lifecycle",
    )
)
NOW = 1_800_000_000
STUB = """#!/bin/sh
echo "$*" >> "$STUB_LOG"
case "$1 $2" in
  "agent list") cat "$STUB_DIR/agents.json" ;;
  "workspace list") cat "$STUB_DIR/workspaces.json" ;;
  "tab list") cat "$STUB_DIR/tabs.json" ;;
  *) echo '{}' ;;
esac
"""
LAUNCH_STUB = '#!/bin/sh\necho "$*" >> "$STUB_LOG"\n'


def agent(name: str, tab: str, status: str = "idle", sid: str | None = "s-1") -> dict:
    out = {
        "agent": "claude",
        "agent_status": status,
        "cwd": "/home/x",
        "pane_id": tab.replace(":t", ":p"),
        "tab_id": tab,
        "terminal_title_stripped": name,
        "workspace_id": tab.split(":")[0],
    }
    if sid:
        out["agent_session"] = {"kind": "id", "value": sid}
    return out


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    stub = tmp_path / "stub"
    state = tmp_path / "state"
    (state / "inbox").mkdir(parents=True)
    stub.mkdir()
    agents = [
        agent("a-executive", "w1:t1", sid="s-exec"),
        agent("model-co", "w1:t2", sid="s-co"),
        agent("jiv-runner-co", "w1:t3", sid="s-run"),
        agent("busy-co", "w1:t4", status="working", sid="s-busy"),
        agent("chief-of-staff", "w2:t1", sid="s-cos"),
    ]
    (stub / "agents.json").write_text(json.dumps({"result": {"agents": agents}}))
    (stub / "workspaces.json").write_text(
        json.dumps(
            {
                "result": {
                    "workspaces": [
                        {
                            "workspace_id": "w1",
                            "label": "one",
                            "active_tab_id": "w1:t1",
                            "focused": True,
                        },
                        {
                            "workspace_id": "w2",
                            "label": "two",
                            "active_tab_id": "w2:t1",
                            "focused": False,
                        },
                    ]
                }
            }
        )
    )
    tabs = [
        {"tab_id": a["tab_id"], "label": a["terminal_title_stripped"], "number": i + 1}
        for i, a in enumerate(agents)
    ]
    (stub / "tabs.json").write_text(json.dumps({"result": {"tabs": tabs}}))
    for name, body in (("herdr", STUB), ("agent-launch", LAUNCH_STUB)):
        path = stub / name
        path.write_text(body)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    proc = tmp_path / "proc"
    proc.mkdir()
    (proc / "meminfo").write_text("MemAvailable: 16777216 kB\n")
    return {
        **os.environ,
        "COS_STATE_DIR": str(state),
        "COS_HERDR": str(stub / "herdr"),
        "COS_AGENT_LAUNCH": str(stub / "agent-launch"),
        "COS_PROC": str(proc),
        "COS_NOW": str(NOW),
        "COS_SELF": "chief-of-staff",
        "STUB_DIR": str(stub),
        "STUB_LOG": str(tmp_path / "stub.log"),
    }


def run(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(SCRIPT), *args], env=env, capture_output=True, text=True, check=False
    )


def records(env: dict[str, str]) -> list[dict]:
    path = Path(env["COS_STATE_DIR"]) / "lifecycle.jsonl"
    return (
        [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
    )


def seed_notice(env: dict[str, str], name: str, age: int) -> None:
    path = Path(env["COS_STATE_DIR"]) / "lifecycle.jsonl"
    ts = __import__("time").strftime(
        "%Y-%m-%dT%H:%M:%SZ", __import__("time").gmtime(NOW - age)
    )
    with path.open("a") as fh:
        fh.write(json.dumps({"ts": ts, "action": "pre-notice", "target": name}) + "\n")


def test_manifest_has_sessions_and_evictable_flags(env: dict[str, str]) -> None:
    assert run(env, "manifest").returncode == 0
    data = json.loads((Path(env["COS_STATE_DIR"]) / "manifest-live.json").read_text())
    rows = {r["session"]: r for r in data["sessions"]}
    assert data["rows"] == data["sessions"]
    assert rows["model-co"]["evictable"] is True
    assert rows["jiv-runner-co"]["evictable"] is False
    assert rows["a-executive"]["cls"] == "executive"
    assert rows["a-executive"]["evictable"] is False


def test_reconcile_clean_then_drift(env: dict[str, str]) -> None:
    run(env, "manifest")
    assert run(env, "reconcile", "--check").returncode == 0
    path = Path(env["STUB_DIR"]) / "agents.json"
    data = json.loads(path.read_text())
    data["result"]["agents"].pop(1)
    path.write_text(json.dumps(data))
    res = run(env, "reconcile", "--check")
    assert res.returncode == 1
    assert "model-co" in res.stdout


def test_stop_refuses_executive_without_user_word(env: dict[str, str]) -> None:
    run(env, "manifest")
    seed_notice(env, "a-executive", 120)
    res = run(env, "stop", "a-executive", "--reason", "x", "--cron-checked")
    assert res.returncode == 3
    assert "user pauses or retires" in res.stderr
    assert "tab close" not in Path(env["STUB_LOG"]).read_text()
    assert records(env)[-1]["action"] == "refused"


def test_stop_executive_with_user_word(env: dict[str, str]) -> None:
    run(env, "manifest")
    seed_notice(env, "a-executive", 120)
    res = run(
        env,
        "stop",
        "a-executive",
        "--reason",
        "pause",
        "--cron-checked",
        "--user-word",
        "pause it",
    )
    assert res.returncode == 0
    assert "tab close w1:t1" in Path(env["STUB_LOG"]).read_text()


def test_planned_stop_needs_notice(env: dict[str, str]) -> None:
    run(env, "manifest")
    res = run(env, "stop", "model-co", "--reason", "x", "--cron-checked")
    assert res.returncode == 3
    assert "no pre-notice" in res.stderr


def test_planned_stop_needs_sixty_seconds(env: dict[str, str]) -> None:
    run(env, "manifest")
    seed_notice(env, "model-co", 30)
    res = run(env, "stop", "model-co", "--reason", "x", "--cron-checked")
    assert res.returncode == 3
    assert "wait 30 s" in res.stderr


def test_planned_stop_needs_cron_check(env: dict[str, str]) -> None:
    run(env, "manifest")
    seed_notice(env, "model-co", 90)
    res = run(env, "stop", "model-co", "--reason", "x")
    assert res.returncode == 3
    assert "--cron-checked" in res.stderr


def test_planned_stop_ok_logs_record(env: dict[str, str]) -> None:
    run(env, "manifest")
    seed_notice(env, "model-co", 90)
    res = run(env, "stop", "model-co", "--reason", "done", "--cron-checked")
    assert res.returncode == 0
    rec = records(env)[-1]
    assert rec["action"] == "stop"
    assert rec["pre_notice_sent"] is True
    assert rec["cron_checked"] is True
    assert rec["evictable"] is True
    assert rec["exit_code"] == 0
    assert set(rec) >= {"ts", "actor", "action", "target", "reason"}


def test_busy_session_is_refused(env: dict[str, str]) -> None:
    run(env, "manifest")
    seed_notice(env, "busy-co", 90)
    res = run(env, "stop", "busy-co", "--reason", "x", "--cron-checked")
    assert res.returncode == 3
    assert "working" in res.stderr


def test_emergency_stops_only_evictable(env: dict[str, str]) -> None:
    run(env, "manifest")
    ok = run(env, "stop", "model-co", "--reason", "OOM", "--emergency")
    assert ok.returncode == 0
    no = run(env, "stop", "jiv-runner-co", "--reason", "OOM", "--emergency")
    assert no.returncode == 3
    assert "evictable false" in no.stderr
    exe = run(env, "stop", "a-executive", "--reason", "OOM", "--emergency")
    assert exe.returncode == 3


def test_own_session_is_never_stopped(env: dict[str, str]) -> None:
    run(env, "manifest")
    seed_notice(env, "chief-of-staff", 90)
    res = run(
        env,
        "stop",
        "chief-of-staff",
        "--reason",
        "x",
        "--cron-checked",
        "--user-word",
        "q",
    )
    assert res.returncode == 3


def test_notice_records_and_prints(env: dict[str, str]) -> None:
    run(env, "manifest")
    res = run(env, "notice", "model-co", "--reason", "quiet fleet")
    assert res.returncode == 0
    assert "60 s" in res.stdout
    assert records(env)[-1]["action"] == "pre-notice"
    assert records(env)[-1]["pre_notice_sent"] is True


def test_start_on_demand_launches_through_agent_launch(env: dict[str, str]) -> None:
    run(env, "manifest")
    res = run(
        env,
        "start",
        "--name",
        "new-co",
        "--reason",
        "work",
        "--on-demand",
        "--",
        "coordinator",
        "new",
        "--resume",
        "abc",
    )
    assert res.returncode == 0
    assert "coordinator new --resume abc" in Path(env["STUB_LOG"]).read_text()
    assert records(env)[-1]["action"] == "start"


def test_start_standing_needs_one_out(env: dict[str, str]) -> None:
    run(env, "manifest")
    res = run(
        env, "start", "--name", "new-co", "--reason", "w", "--", "coordinator", "new"
    )
    assert res.returncode == 3
    assert "one in, one out" in res.stderr


def test_start_standing_with_a_retired_session(env: dict[str, str]) -> None:
    run(env, "manifest")
    seed_notice(env, "model-co", 90)
    run(env, "stop", "model-co", "--reason", "x", "--cron-checked")
    # herdr still lists model-co in the stub, so retire it from the roster.
    path = Path(env["STUB_DIR"]) / "agents.json"
    data = json.loads(path.read_text())
    data["result"]["agents"] = [
        a
        for a in data["result"]["agents"]
        if a["terminal_title_stripped"] != "model-co"
    ]
    path.write_text(json.dumps(data))
    run(env, "manifest")
    res = run(
        env,
        "start",
        "--name",
        "new-co",
        "--reason",
        "w",
        "--retire",
        "model-co",
        "--",
        "coordinator",
        "new",
    )
    assert res.returncode == 0


def test_start_refuses_low_memory(env: dict[str, str]) -> None:
    run(env, "manifest")
    Path(env["COS_PROC"], "meminfo").write_text("MemAvailable: 8650752 kB\n")
    res = run(
        env,
        "start",
        "--name",
        "n-co",
        "--reason",
        "w",
        "--on-demand",
        "--",
        "coordinator",
        "n",
    )
    assert res.returncode == 3
    assert "MemAvailable" in res.stderr


def test_start_refuses_raw_claude(env: dict[str, str]) -> None:
    run(env, "manifest")
    res = run(
        env,
        "start",
        "--name",
        "n-co",
        "--reason",
        "w",
        "--on-demand",
        "--",
        "claude",
        "--resume",
        "x",
    )
    assert res.returncode == 3


def test_digest_caps_at_five_and_flags_overdue(env: dict[str, str]) -> None:
    inbox = Path(env["COS_STATE_DIR"]) / "inbox"
    for i in range(7):
        f = inbox / f"item-{i}.md"
        f.write_text(f"# Item {i}\n")
        age = (60 - i * 10) * 3600
        os.utime(f, (NOW - age, NOW - age))
    res = run(env, "digest")
    assert res.returncode == 0
    numbered = [
        x
        for x in res.stdout.splitlines()
        if x[:2] in ("1.", "2.", "3.", "4.", "5.", "6.")
    ]
    assert len(numbered) == 5
    assert "OVERDUE" in numbered[0]
    assert "2 more" in res.stdout


def test_digest_skips_a_file_that_a_newer_one_replaces(env: dict[str, str]) -> None:
    inbox = Path(env["COS_STATE_DIR"]) / "inbox"
    for name, age_h in (
        ("homelab-2026-11-26.md", 80),
        ("homelab-2026-11-29.md", 3),
        ("k3s-2026-11-24.md", 120),
    ):
        f = inbox / name
        f.write_text(f"# {name}\n")
        os.utime(f, (NOW - age_h * 3600, NOW - age_h * 3600))
    res = run(env, "digest")
    assert res.returncode == 0
    assert "homelab-2026-11-26.md" not in res.stdout
    assert "homelab-2026-11-29.md" in res.stdout
    assert "k3s-2026-11-24.md" in res.stdout
