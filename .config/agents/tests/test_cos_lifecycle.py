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


# --- restart in place (item C3R) ------------------------------------------

RESTART_STUB = '''#!/usr/bin/env python3
"""Stateful herdr stub: /exit or /quit clears the pane's agent."""
import json
import os
import sys

d = os.environ["STUB_DIR"]
args = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a") as fh:
    fh.write(" ".join(args) + "\\n")


def load(name):
    with open(os.path.join(d, name)) as fh:
        return json.load(fh)


def save(name, data):
    with open(os.path.join(d, name), "w") as fh:
        json.dump(data, fh)


def pane_file(pane):
    return os.path.join(d, "pane-" + pane.replace(":", "_") + ".txt")


def exists(name):
    return os.path.exists(os.path.join(d, name))


if args[:1] == ["__relaunch"]:
    pane = args[args.index("--in-pane") + 1]
    gone = load("gone.json")
    entry = gone.pop(pane)
    save("gone.json", gone)
    if exists("trust-prompt"):
        entry["agent_status"] = "working"
        entry["agent_session"] = entry.get("agent_session")
        with open(pane_file(pane), "w") as fh:
            fh.write("Do you trust the files in this folder?\\n")
        data = load("agents.json")
        data["result"]["agents"].append(entry)
        save("agents.json", data)
        sys.exit(0)
    if exists("no-resume"):
        sys.exit(0)
    if exists("new-id"):
        entry["agent_session"]["value"] = "s-other"
    data = load("agents.json")
    data["result"]["agents"].append(entry)
    save("agents.json", data)
    with open(pane_file(pane), "w") as fh:
        fh.write("| > %s |\\n" % entry["terminal_title_stripped"])
    sys.exit(0)

key = " ".join(args[:2])
if key == "agent list":
    sys.stdout.write(open(os.path.join(d, "agents.json")).read())
elif key == "workspace list":
    sys.stdout.write(open(os.path.join(d, "workspaces.json")).read())
elif key == "tab list":
    sys.stdout.write(open(os.path.join(d, "tabs.json")).read())
elif key == "pane run" and args[3] in ("/exit", "/quit"):
    pane = args[2]
    if not exists("no-clear"):
        data = load("agents.json")
        gone = load("gone.json") if exists("gone.json") else {}
        keep = []
        for a in data["result"]["agents"]:
            if a["pane_id"] == pane:
                gone[pane] = a
                sid = (a.get("agent_session") or {}).get("value") or ""
                if not sid and exists("panel-sid.txt"):
                    sid = open(os.path.join(d, "panel-sid.txt")).read().strip()
            else:
                keep.append(a)
        data["result"]["agents"] = keep
        save("agents.json", data)
        save("gone.json", gone)
        printed = open(os.path.join(d, "printed.txt")).read().strip() or sid
        flag = "--session" if a["agent"] == "pi" else "--resume"
        with open(pane_file(pane), "w") as fh:
            fh.write("Resume this session with:\\nx %s %s\\n" % (flag, printed))
    print("{}")
elif key == "pane run" and args[3] == "/status":
    pane = args[2]
    a = [x for x in load("agents.json")["result"]["agents"] if x["pane_id"] == pane][0]
    cwd = "/wrong" if exists("bad-cwd") else a["cwd"]
    model = open(os.path.join(d, "model.txt")).read().strip()
    sid = (a.get("agent_session") or {}).get("value")
    if exists("panel-sid.txt"):
        sid = open(os.path.join(d, "panel-sid.txt")).read().strip()
    panel = "Session ID: %s\\ncwd: %s\\nModel: %s\\n" % (sid, cwd, model)
    with open(os.path.join(d, "panel.txt"), "w") as fh:
        fh.write(panel)
    open(os.path.join(d, "panel-reads"), "w").write("0")
    print("{}")
elif key == "pane process-info":
    sys.stdout.write(open(os.path.join(d, "process-info.json")).read()
                     if exists("process-info.json") else "{}")
elif key == "pane read":
    if exists("panel.txt"):
        n = int(open(os.path.join(d, "panel-reads")).read()) + 1
        open(os.path.join(d, "panel-reads"), "w").write(str(n))
        if n >= (3 if exists("slow-panel") else 1):
            with open(pane_file(args[2]), "a") as fh:
                fh.write(open(os.path.join(d, "panel.txt")).read())
            os.remove(os.path.join(d, "panel.txt"))
    p = pane_file(args[2])
    sys.stdout.write(open(p).read() if os.path.exists(p) else "")
else:
    print("{}")
'''
RELAUNCH_STUB = (
    '#!/bin/sh\necho "$*" >> "$STUB_LOG"\nexec "$STUB_DIR/herdr" __relaunch "$@"\n'
)


@pytest.fixture
def renv(env: dict[str, str]) -> dict[str, str]:
    """The env fixture with a stateful herdr and a relaunching agent-launch."""
    stub = Path(env["STUB_DIR"])
    for name, body in (("herdr", RESTART_STUB), ("agent-launch", RELAUNCH_STUB)):
        (stub / name).write_text(body)
    (stub / "printed.txt").write_text("")
    (stub / "model.txt").write_text("claude-opus-5-5")
    return {**env, "COS_WAIT_S": "1", "COS_POLL_S": "0"}


def add_agent(
    env: dict[str, str], name: str, tab: str, harness: str = "claude", **kw: str
) -> None:
    """Add a session in a new tab (and workspace when it is new)."""
    stub = Path(env["STUB_DIR"])
    entry = agent(name, tab, sid=kw.get("sid", "s-" + name))
    entry["agent"] = harness
    if harness == "pi":
        entry["agent_session"] = {
            "kind": "path",
            "value": f"/h/.pi/agent/sessions/x/2026-11-29T06-40_{entry['agent_session']['value']}.jsonl",
        }
    for fname, key, row in (
        ("agents.json", "agents", entry),
        ("tabs.json", "tabs", {"tab_id": tab, "label": name, "number": 1}),
    ):
        data = json.loads((stub / fname).read_text())
        data["result"][key].append(row)
        (stub / fname).write_text(json.dumps(data))
    data = json.loads((stub / "workspaces.json").read_text())
    ws = tab.split(":")[0]
    if ws not in {w["workspace_id"] for w in data["result"]["workspaces"]}:
        data["result"]["workspaces"].append(
            {"workspace_id": ws, "label": ws, "active_tab_id": tab, "focused": False}
        )
        (stub / "workspaces.json").write_text(json.dumps(data))


def set_row(env: dict[str, str], name: str, **fields: object) -> None:
    path = Path(env["COS_STATE_DIR"]) / "manifest-live.json"
    data = json.loads(path.read_text())
    for row in data["sessions"]:
        if row["session"] == name:
            row.update(fields)
    data["rows"] = data["sessions"]
    path.write_text(json.dumps(data))


def restart(
    env: dict[str, str], name: str, *extra: str
) -> subprocess.CompletedProcess[str]:
    seed_notice(env, name, 120)
    return run(env, "restart", name, "--reason", "reboot", "--cron-checked", *extra)


def stub_log(env: dict[str, str]) -> str:
    path = Path(env["STUB_LOG"])
    return path.read_text() if path.exists() else ""


def test_restart_executive_resumes_in_its_own_pane(renv: dict[str, str]) -> None:
    run(renv, "manifest")
    set_row(renv, "a-executive", model="opus", effort="high")
    res = restart(renv, "a-executive", "--user-word", "restart it")
    assert res.returncode == 0, res.stderr
    log = stub_log(renv)
    assert "pane run w1:p1 /exit" in log
    assert (
        "executive a --harness claude --model opus --effort high "
        "--resume s-exec --in-pane w1:p1"
    ) in log
    assert "tab close" not in log
    assert "pane run w1:p1 /status" in log
    assert "pane send-keys w1:p1 enter" in log
    assert log.rindex("send-keys w1:p1 esc") > log.index("send-keys w1:p1 enter")
    acts = [r["action"] for r in records(renv)]
    assert acts[-1] == "restart"
    assert records(renv)[-1]["exit_code"] == 0
    assert "verify" in acts


def test_restart_executive_still_needs_the_users_word(renv: dict[str, str]) -> None:
    run(renv, "manifest")
    set_row(renv, "a-executive", model="opus", effort="high")
    res = restart(renv, "a-executive")
    assert res.returncode == 3
    assert "pane run" not in stub_log(renv)
    assert records(renv)[-1]["action"] == "refused"


def test_restart_coordinator_keeps_its_name(renv: dict[str, str]) -> None:
    run(renv, "manifest")
    Path(renv["STUB_DIR"], "model.txt").write_text("claude-sonnet-5-5")
    set_row(renv, "model-co", model="sonnet", effort="medium")
    res = restart(renv, "model-co")
    assert res.returncode == 0, res.stderr
    assert (
        "coordinator model --harness claude --model sonnet --effort medium "
        "--name model-co --resume s-co --in-pane w1:p2"
    ) in stub_log(renv)


def test_restart_standalone_runs_where_it_used_to_be_printed(
    renv: dict[str, str],
) -> None:
    add_agent(renv, "me-os-9e", "w3:t1")
    run(renv, "manifest")
    set_row(renv, "me-os-9e", model="claude-opus-5-5", effort="medium")
    res = restart(renv, "me-os-9e")
    assert res.returncode == 0, res.stderr
    assert (
        "standalone me-os-9e --harness claude --model claude-opus-5-5 "
        "--effort medium --resume s-me-os-9e --in-pane w3:p1"
    ) in stub_log(renv)


def test_restart_pi_row_quits_and_resumes_with_session(renv: dict[str, str]) -> None:
    add_agent(renv, "pi-executive", "w4:t1", harness="pi")
    run(renv, "manifest")
    set_row(renv, "pi-executive", model="m1", effort="high")
    res = restart(renv, "pi-executive", "--user-word", "go")
    assert res.returncode == 0, res.stderr
    log = stub_log(renv)
    assert "pane run w4:p1 /quit" in log
    assert "/exit" not in log
    assert "executive pi --harness pi --model m1 --effort high" in log
    assert "--resume s-pi-executive --in-pane w4:p1" in log
    assert "/status" not in log


def test_restart_sole_tab_in_workspace_is_never_closed(renv: dict[str, str]) -> None:
    add_agent(renv, "solo-co", "w5:t1")
    run(renv, "manifest")
    Path(renv["STUB_DIR"], "model.txt").write_text("claude-sonnet-5-5")
    set_row(renv, "solo-co", model="sonnet", effort="medium")
    res = restart(renv, "solo-co")
    assert res.returncode == 0, res.stderr
    assert "tab close" not in stub_log(renv)
    assert "--in-pane w5:p1" in stub_log(renv)


def test_restart_refuses_a_printed_id_that_differs(renv: dict[str, str]) -> None:
    run(renv, "manifest")
    set_row(renv, "model-co", model="sonnet", effort="medium")
    Path(renv["STUB_DIR"], "printed.txt").write_text("s-someone-else")
    res = restart(renv, "model-co")
    assert res.returncode == 3
    assert "s-someone-else" in res.stderr
    assert "--in-pane" not in stub_log(renv)
    assert records(renv)[-1]["action"] == "refused"


def test_restart_refuses_a_working_session(renv: dict[str, str]) -> None:
    run(renv, "manifest")
    set_row(renv, "busy-co", model="sonnet", effort="medium")
    res = restart(renv, "busy-co")
    assert res.returncode == 3
    assert "pane run" not in stub_log(renv)


def test_restart_refuses_when_herdr_says_working_now(renv: dict[str, str]) -> None:
    run(renv, "manifest")
    set_row(renv, "model-co", model="sonnet", effort="medium")
    path = Path(renv["STUB_DIR"]) / "agents.json"
    data = json.loads(path.read_text())
    for a in data["result"]["agents"]:
        if a["terminal_title_stripped"] == "model-co":
            a["agent_status"] = "working"
    path.write_text(json.dumps(data))
    res = restart(renv, "model-co")
    assert res.returncode == 3
    assert "pane run" not in stub_log(renv)


def test_restart_never_restarts_its_own_session(renv: dict[str, str]) -> None:
    run(renv, "manifest")
    res = restart(renv, "chief-of-staff", "--user-word", "q")
    assert res.returncode == 3
    assert "pane run" not in stub_log(renv)


def test_restart_without_a_recorded_model_is_refused(renv: dict[str, str]) -> None:
    run(renv, "manifest")
    res = restart(renv, "model-co")
    assert res.returncode == 3
    assert "model" in res.stderr
    assert "pane run" not in stub_log(renv)


def test_restart_fails_when_the_agent_never_leaves_the_pane(
    renv: dict[str, str],
) -> None:
    run(renv, "manifest")
    set_row(renv, "model-co", model="sonnet", effort="medium")
    Path(renv["STUB_DIR"], "no-clear").write_text("")
    res = restart(renv, "model-co")
    assert res.returncode == 4
    assert "--in-pane" not in stub_log(renv)
    assert records(renv)[-1]["exit_code"] == 4


def test_restart_fails_verify_when_the_session_id_changes(
    renv: dict[str, str],
) -> None:
    run(renv, "manifest")
    set_row(renv, "model-co", model="sonnet", effort="medium")
    Path(renv["STUB_DIR"], "new-id").write_text("")
    res = restart(renv, "model-co")
    assert res.returncode == 4
    assert "s-other" in res.stderr
    assert records(renv)[-1]["action"] == "restart"
    assert records(renv)[-1]["exit_code"] == 4


def test_restart_fails_verify_when_the_agent_does_not_return(
    renv: dict[str, str],
) -> None:
    run(renv, "manifest")
    set_row(renv, "model-co", model="sonnet", effort="medium")
    Path(renv["STUB_DIR"], "no-resume").write_text("")
    res = restart(renv, "model-co")
    assert res.returncode == 4


def test_restart_fails_verify_when_status_shows_another_model(
    renv: dict[str, str],
) -> None:
    run(renv, "manifest")
    set_row(renv, "model-co", model="sonnet", effort="medium")
    res = restart(renv, "model-co")
    assert res.returncode == 4
    assert "model" in res.stderr


def test_restart_flags_fill_a_row_without_model(renv: dict[str, str]) -> None:
    Path(renv["STUB_DIR"], "model.txt").write_text("claude-sonnet-5-5")
    run(renv, "manifest")
    res = restart(renv, "model-co", "--model", "sonnet", "--effort", "medium")
    assert res.returncode == 0, res.stderr
    assert "--model sonnet --effort medium" in stub_log(renv)
    launch = next(r for r in records(renv) if r["action"] == "restart-launch")
    assert launch["model_from"] == "flag"
    assert launch["effort_from"] == "flag"


def test_restart_flag_that_differs_from_the_row_is_refused(
    renv: dict[str, str],
) -> None:
    run(renv, "manifest")
    set_row(renv, "model-co", model="sonnet", effort="medium")
    res = restart(renv, "model-co", "--model", "opus")
    assert res.returncode == 2
    assert "differs" in res.stderr
    assert "pane run" not in stub_log(renv)


def test_restart_standalone_with_model_flag_and_no_effort(
    renv: dict[str, str],
) -> None:
    add_agent(renv, "reformer-x", "w6:t1")
    run(renv, "manifest")
    res = restart(renv, "reformer-x", "--model", "claude-opus-5-5")
    assert res.returncode == 0, res.stderr
    log = stub_log(renv)
    assert (
        "standalone reformer-x --harness claude --model claude-opus-5-5 --resume" in log
    )
    assert "--effort" not in log.split("standalone")[1]


def test_restart_waits_for_the_status_panel(renv: dict[str, str]) -> None:
    Path(renv["STUB_DIR"], "model.txt").write_text("claude-sonnet-5-5")
    Path(renv["STUB_DIR"], "slow-panel").write_text("")
    run(renv, "manifest")
    set_row(renv, "model-co", model="sonnet", effort="medium")
    res = restart(renv, "model-co")
    assert res.returncode == 0, res.stderr
    assert int(Path(renv["STUB_DIR"], "panel-reads").read_text()) >= 3
    assert "send-keys w1:p2 esc" in stub_log(renv)


def test_restart_fails_verify_when_the_panel_shows_another_cwd(
    renv: dict[str, str],
) -> None:
    Path(renv["STUB_DIR"], "model.txt").write_text("claude-sonnet-5-5")
    Path(renv["STUB_DIR"], "bad-cwd").write_text("")
    run(renv, "manifest")
    set_row(renv, "model-co", model="sonnet", effort="medium")
    res = restart(renv, "model-co")
    assert res.returncode == 4
    assert "cwd" in res.stderr
    assert "send-keys w1:p2 esc" in stub_log(renv)


def registry(env: dict[str, str], *entries: dict) -> None:
    """Write synthetic Claude Code registry files and point the tool at them."""
    reg = Path(env["STUB_DIR"]) / "sessions"
    reg.mkdir(exist_ok=True)
    for i, entry in enumerate(entries):
        (reg / f"{entry.get('pid', i)}.json").write_text(json.dumps(entry))
    env["COS_CLAUDE_SESSIONS_DIR"] = str(reg)


def null_session(env: dict[str, str], name: str) -> None:
    path = Path(env["STUB_DIR"]) / "agents.json"
    data = json.loads(path.read_text())
    for a in data["result"]["agents"]:
        if a["terminal_title_stripped"] == name:
            a.pop("agent_session", None)
    path.write_text(json.dumps(data))


def reg_entry(name: str, sid: str, pid: int = 100) -> dict:
    return {"pid": pid, "sessionId": sid, "name": name, "cwd": "/home/x"}


def solo(env: dict[str, str], name: str = "solo-9e") -> None:
    add_agent(env, name, "w7:t1")
    null_session(env, name)
    run(env, "manifest")
    set_row(env, name, model="claude-opus-5-5", effort="medium")
    Path(env["STUB_DIR"], "panel-sid.txt").write_text("reg-id-1")


def test_restart_falls_back_to_the_session_registry(renv: dict[str, str]) -> None:
    solo(renv)
    registry(renv, reg_entry("solo-9e", "reg-id-1"), reg_entry("other", "x", 101))
    res = restart(renv, "solo-9e")
    assert res.returncode == 0, res.stderr
    assert "--resume reg-id-1 --in-pane w7:p1" in stub_log(renv)
    launch = next(r for r in records(renv) if r["action"] == "restart-exit")
    assert launch["session_id_from"] == "claude-sessions"


def test_restart_registry_with_no_match_is_refused(renv: dict[str, str]) -> None:
    solo(renv)
    registry(renv, reg_entry("other", "x"))
    res = restart(renv, "solo-9e")
    assert res.returncode == 3
    assert "no session id" in res.stderr
    assert "pane run" not in stub_log(renv)


def test_restart_registry_with_two_matches_is_refused(renv: dict[str, str]) -> None:
    solo(renv)
    registry(renv, reg_entry("solo-9e", "a", 100), reg_entry("solo-9e", "b", 101))
    res = restart(renv, "solo-9e")
    assert res.returncode == 3
    assert "2 " in res.stderr
    assert "pane run" not in stub_log(renv)


def test_restart_registry_two_names_narrowed_by_the_pane_pid(
    renv: dict[str, str],
) -> None:
    solo(renv)
    registry(
        renv, reg_entry("solo-9e", "old", 100), reg_entry("solo-9e", "reg-id-1", 101)
    )
    info = {
        "result": {
            "process_info": {"foreground_processes": [{"name": "claude", "pid": 101}]}
        }
    }
    Path(renv["STUB_DIR"], "process-info.json").write_text(json.dumps(info))
    res = restart(renv, "solo-9e")
    assert res.returncode == 0, res.stderr
    assert "--resume reg-id-1" in stub_log(renv)


def test_restart_does_not_read_the_registry_when_herdr_has_the_id(
    renv: dict[str, str],
) -> None:
    Path(renv["STUB_DIR"], "model.txt").write_text("claude-sonnet-5-5")
    run(renv, "manifest")
    set_row(renv, "model-co", model="sonnet", effort="medium")
    registry(renv, reg_entry("model-co", "wrong-id"))
    res = restart(renv, "model-co")
    assert res.returncode == 0, res.stderr
    assert "--resume s-co " in stub_log(renv)
    exit_rec = next(r for r in records(renv) if r["action"] == "restart-exit")
    assert "session_id_from" not in exit_rec


def test_restart_stops_at_a_trust_prompt(renv: dict[str, str]) -> None:
    Path(renv["STUB_DIR"], "trust-prompt").write_text("")
    run(renv, "manifest")
    set_row(renv, "model-co", model="sonnet", effort="medium")
    res = restart(renv, "model-co")
    assert res.returncode == 5
    assert "needs the user: trust prompt in w1:p2" in res.stderr
    assert "send-keys" not in stub_log(renv)
    assert "/status" not in stub_log(renv)
    assert records(renv)[-1]["exit_code"] == 5
