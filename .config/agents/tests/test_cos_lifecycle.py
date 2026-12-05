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
    out: dict = {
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
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8")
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


def text_of(name):
    with open(os.path.join(d, name), encoding="utf-8") as fh:
        return fh.read()


def put(name, text, mode="w"):
    with open(os.path.join(d, name), mode, encoding="utf-8") as fh:
        fh.write(text)


def put_pane(pane, text):
    with open(pane_file(pane), "w", encoding="utf-8") as fh:
        fh.write(text)


def scr_name(pane):
    return "scr-" + pane.replace(":", "_") + ".json"


def render(scr):
    lines = list(scr["head"])
    for i, opt in enumerate(scr["options"]):
        sel = scr.get("sel_mark", "\\u276f ")
        lines.append((sel if i == scr["shown"] else scr.get("other_mark", "  ")) + opt)
    return "\\n".join(lines + scr.get("tail", [])) + "\\n"


def begin_screens(pane, phase, pre):
    """Show the queued screens of `phase`, one at a time, in `pane`."""
    queue = load(phase + "-screens.json")
    for s in queue:
        s["shown"] = s["sel"]
    save(scr_name(pane), {"phase": phase, "queue": queue, "pre": pre})


def set_status(pane, status):
    data = load("agents.json")
    for a in data["result"]["agents"]:
        if a["pane_id"] == pane:
            a["agent_status"] = status
    save("agents.json", data)


def ready_text(entry):
    """What the pane shows once the agent is idle."""
    if entry["agent"] == "pi":
        stem = "footer-%s.txt" % entry["pane_id"].replace(":", "_")
        after = "footer-after-" + stem[len("footer-"):]
        return text_of(after if exists(after) else stem)
    return "| > %s |\\n" % entry["terminal_title_stripped"]


def entry_of(pane):
    return [a for a in load("agents.json")["result"]["agents"] if a["pane_id"] == pane][0]


def do_exit(pane, prefix=""):
    """The agent leaves: herdr forgets it and the shell prints the resume line."""
    data = load("agents.json")
    gone = load("gone.json") if exists("gone.json") else {}
    keep = []
    sid = ""
    flag = "--resume"
    for a in data["result"]["agents"]:
        if a["pane_id"] == pane:
            gone[pane] = a
            sid = (a.get("agent_session") or {}).get("value") or ""
            if not sid and exists("panel-sid.txt"):
                sid = text_of("panel-sid.txt").strip()
            flag = "--session" if a["agent"] == "pi" else "--resume"
        else:
            keep.append(a)
    data["result"]["agents"] = keep
    save("agents.json", data)
    save("gone.json", gone)
    printed = text_of("printed.txt").strip() or sid
    resume = "Resume this session with:\\nx %s %s\\n" % (flag, printed)
    if exists("stale-exit"):
        put("stale-left", text_of("stale-exit").strip())
        put("stale-after.txt", prefix + resume + "$ \\n")
        put_pane(pane, text_of("stale-dialog.txt"))
    else:
        put_pane(pane, prefix + resume)


def answer_key(pane, key):
    """Apply one key to the screen shown in `pane`."""
    scr = load(scr_name(pane))
    cur = scr["queue"][0]
    if key in ("down", "up"):
        step = 1 if key == "down" else -1
        cur["sel"] = max(0, min(len(cur["options"]) - 1, cur["sel"] + step))
        if not cur.get("lag"):
            cur["shown"] = cur["sel"]
        save(scr_name(pane), scr)
        return
    if key != "enter":
        return
    put("answers.txt", cur["options"][cur["sel"]] + "\\n", "a")
    scr["queue"].pop(0)
    if scr["queue"]:
        save(scr_name(pane), scr)
        return
    os.remove(os.path.join(d, scr_name(pane)))
    if scr["phase"] == "exit":
        do_exit(pane, "Worktree kept. Your work is saved at x\\n")
    else:
        set_status(pane, "idle")
        put_pane(pane, ready_text(entry_of(pane)))


if args[:1] == ["__relaunch"]:
    pane = args[args.index("--in-pane") + 1]
    gone = load("gone.json")
    entry = gone.pop(pane)
    save("gone.json", gone)
    if os.path.exists(pane_file(pane)):
        with open(pane_file(pane), encoding="utf-8") as fh:
            if "Exiting worktree session" in fh.read():
                put("typed-into-dialog", "")
    put("relaunched", "")
    lands = entry["cwd"]
    if "--worktree" in args and not exists("ignore-worktree") and exists("status-cwd.txt"):
        lands = text_of("status-cwd.txt").strip()
    put("lands.txt", lands)
    if exists("worktree-trust-error"):
        put_pane(
            pane,
            "Error creating worktree: Workspace trust not yet accepted. Run "
            "`claude` once in this directory and accept the trust dialog, "
            "then retry with --worktree.\\n$ \\n",
        )
        sys.exit(0)
    if exists("pi-fork"):
        put_pane(
            pane,
            "Session found in different project: /other\\n"
            "Fork this session into current directory? [y/N] ",
        )
        sys.exit(0)
    if exists("start-text.txt"):
        put_pane(pane, text_of("start-text.txt"))
        entry["agent_status"] = "working"
        data = load("agents.json")
        data["result"]["agents"].append(entry)
        save("agents.json", data)
        sys.exit(0)
    if exists("start-screens.json"):
        entry["agent_status"] = "working"
        data = load("agents.json")
        data["result"]["agents"].append(entry)
        save("agents.json", data)
        begin_screens(pane, "start", "$ claude --resume x\\n")
        sys.exit(0)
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
    notice = text_of("notice.txt") if exists("notice.txt") else ""
    put_pane(pane, notice + ready_text(entry))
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
    if exists("exit-hook"):
        subprocess.run(["sh", os.path.join(d, "exit-hook")], check=True)
    if exists("exit-screens.json"):
        begin_screens(pane, "exit", "")
    elif not exists("no-clear"):
        do_exit(pane)
    print("{}")
elif key == "pane send-keys" and exists(scr_name(args[2])):
    answer_key(args[2], args[3])
    print("{}")
elif key == "pane run" and args[3] == "/status":
    pane = args[2]
    a = [x for x in load("agents.json")["result"]["agents"] if x["pane_id"] == pane][0]
    cwd = a["cwd"]
    if exists("status-cwd.txt"):
        cwd = text_of("status-cwd.txt").strip()
    if exists("lands.txt"):
        cwd = text_of("lands.txt").strip()
    if exists("bad-cwd") and exists("relaunched"):
        cwd = "/wrong"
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
elif key == "pane read" and exists(scr_name(args[2])):
    scr = load(scr_name(args[2]))
    cur = scr["queue"][0]
    sys.stdout.write(cur.get("pre", scr["pre"]) + render(cur))
    cur["shown"] = cur["sel"]
    save(scr_name(args[2]), scr)
elif key == "pane read" and exists("stale-left"):
    left = int(text_of("stale-left"))
    if left <= 0:
        put_pane(args[2], text_of("stale-after.txt"))
        os.remove(os.path.join(d, "stale-left"))
    else:
        put("stale-left", str(left - 1))
    sys.stdout.write(text_of(os.path.basename(pane_file(args[2]))))
elif key == "pane read":
    if exists("panel.txt"):
        n = int(open(os.path.join(d, "panel-reads")).read()) + 1
        open(os.path.join(d, "panel-reads"), "w").write(str(n))
        if n >= (3 if exists("slow-panel") else 1):
            with open(pane_file(args[2]), "a") as fh:
                fh.write(open(os.path.join(d, "panel.txt")).read())
            os.remove(os.path.join(d, "panel.txt"))
    p = pane_file(args[2])
    sys.stdout.write(text_of(os.path.basename(p)) if os.path.exists(p) else "")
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
    home = stub.parent / "home"
    (home / ".claude").mkdir(parents=True)
    return {
        **env,
        "HOME": str(home),
        "COS_CLAUDE_JSON": str(home / ".claude.json"),
        "COS_PI_DIR": str(home / ".pi/agent"),
        "COS_WAIT_S": "1",
        "COS_POLL_S": "0",
    }


RULE = "\u2500" * 177
HINT = " \u2191\u2193 navigate  enter select  escape/ctrl+c cancel"


def pi_footer(
    cwd: object,
    name: str,
    model: str = "m1",
    thinking: str = "high",
    mcp: int = 5,
    provider: str | None = "openrouter",
    width: int = 177,
) -> str:
    """The Pi footer: two rules, then the three lines of cases/E1.md and A1.md."""
    rule = "\u2500" * width
    shown = f"({provider}) " if provider else ""
    return (
        f"{rule}\n{rule}\n"
        f"{cwd} \u2022 {name}\n"
        f"0.0%/53k (auto)    {shown}{model} \u2022 {thinking}\n"
        f"\U0001f50c MCP: {mcp} servers enabled think:{thinking} "
        "pi-rules: 11 rules \u2713 \U0001f512 Sandbox: 141 domains, 18 write paths\n"
    )


def add_agent(
    env: dict[str, str], name: str, tab: str, harness: str = "claude", **kw: str
) -> None:
    """Add a session in a new tab (and workspace when it is new)."""
    stub = Path(env["STUB_DIR"])
    entry = agent(name, tab, sid=kw.get("sid", "s-" + name))
    entry["agent"] = harness
    entry["cwd"] = kw.get("cwd", entry["cwd"])
    entry["terminal_title_stripped"] = kw.get("title", name)
    if harness == "pi":
        sid = entry["agent_session"]["value"]
        sess = stub / "pi" / f"2026-11-29T06-40_{sid}.jsonl"
        sess.parent.mkdir(exist_ok=True)
        lines = [
            {"type": "session", "version": 3, "id": sid, "cwd": entry["cwd"]},
            {"type": "session_info", "name": name},
            {"type": "model_change", "provider": "openrouter", "modelId": "m1"},
            {"type": "thinking_level_change", "thinkingLevel": "high"},
        ]
        sess.write_text("".join(json.dumps(x) + "\n" for x in lines))
        entry["agent_session"] = {"kind": "path", "value": str(sess)}
        pane = entry["pane_id"].replace(":", "_")
        footer = pi_footer(entry["cwd"], name)
        (stub / f"footer-{pane}.txt").write_text(footer, encoding="utf-8")
        (stub / f"pane-{pane}.txt").write_text(footer, encoding="utf-8")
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
    add_agent(renv, "pi-executive", "w4:t1", harness="pi", cwd=str(pi_cwd(renv)))
    run(renv, "manifest")
    set_row(renv, "pi-executive", model="openrouter/m1", effort="high")
    res = restart(renv, "pi-executive", "--user-word", "go")
    assert res.returncode == 0, res.stderr
    log = stub_log(renv)
    assert "pane run w4:p1 /quit" in log
    assert "/exit" not in log
    assert "executive pi --harness pi --model openrouter/m1 --effort high" in log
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


def test_status_timeout_clears_the_typed_input_before_exit(
    renv: dict[str, str],
) -> None:
    Path(renv["STUB_DIR"], "model.txt").write_text("claude-sonnet-5-5")
    Path(renv["STUB_DIR"], "panel-sid.txt").write_text("another-session")
    run(renv, "manifest")
    set_row(renv, "model-co", model="sonnet", effort="medium")
    res = restart(renv, "model-co")
    assert res.returncode == 4
    assert "timed out waiting for the /status panel" in res.stderr
    log = stub_log(renv)
    typed = log.index("pane run w1:p2 /status")
    assert "send-keys w1:p2 " + " ".join(["Backspace"] * 7) in log[typed:]
    assert "pane run w1:p2 /exit" not in log
    assert "agent-launch" not in log
    assert records(renv)[-1]["exit_code"] == 4


def test_status_panel_that_opens_does_not_clear_the_input(
    renv: dict[str, str],
) -> None:
    Path(renv["STUB_DIR"], "model.txt").write_text("claude-sonnet-5-5")
    run(renv, "manifest")
    set_row(renv, "model-co", model="sonnet", effort="medium")
    res = restart(renv, "model-co")
    assert res.returncode == 0, res.stderr
    assert "Backspace" not in stub_log(renv)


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
    # The state record (C3S) runs /status before the stop; nothing after the launch.
    after = stub_log(renv).split("--in-pane w1:p2", 1)[1]
    assert "send-keys" not in after
    assert "/status" not in after
    assert records(renv)[-1]["exit_code"] == 5


# --- startup and exit screens (item C3S) ------------------------------------

FOOTER = "Enter to confirm · Esc to cancel"


def option_screen(
    head: list[str],
    options: list[str],
    sel: int = 0,
    lag: bool = False,
    tail: list[str] | None = None,
) -> dict:
    return {
        "head": head,
        "options": options,
        "sel": sel,
        "lag": lag,
        "tail": tail if tail is not None else [FOOTER],
    }


def trust_screen(
    path: Path | str, home: bool = False, sel: int = 0, lag: bool = False
) -> dict:
    """The trust dialog, with the exact text of finding W2."""
    head = [
        "Accessing workspace:",
        str(path),
        "",
        "Quick safety check: Is this a project you created or one you trust?",
    ]
    if home:
        head.append("This is your home folder, so Yes lasts for this session only.")
    options = ["No, exit", "Yes, I trust this folder"]
    return option_screen(head + [""], options, sel=sel, lag=lag)


def worktree_exit_screen(name: str, path: Path | str, sel: int = 0) -> dict:
    """The worktree exit dialog, with the exact text of finding W6."""
    head = [
        "Exiting worktree session",
        "A WorktreeCreate hook made this worktree, so Claude Code can't tell",
        f'whether it has unpushed commits. This session was named "{name}".',
        "Keep the worktree to resume it later.",
    ]
    options = [
        f"1. Keep worktree    Stays at {path}",
        "2. Remove worktree  Any unpushed commits in the worktree may be lost.",
    ]
    return option_screen(head, options, sel=sel, tail=[])


def mcp_screen(name: str) -> dict:
    head = [f"New MCP server found in .mcp.json: {name}", ""]
    options = [
        "1. Use this and all future MCP servers in this project",
        "2. Use this MCP server",
        "3. Continue without using this MCP server",
    ]
    return option_screen(head, options, tail=[])


def set_screens(env: dict[str, str], phase: str, *screens: dict) -> None:
    Path(env["STUB_DIR"], f"{phase}-screens.json").write_text(json.dumps(screens))


def set_cwd(env: dict[str, str], name: str, cwd: Path) -> None:
    path = Path(env["STUB_DIR"]) / "agents.json"
    data = json.loads(path.read_text())
    for a in data["result"]["agents"]:
        if a["terminal_title_stripped"] == name:
            a["cwd"] = str(cwd)
    path.write_text(json.dumps(data))


def prep(env: dict[str, str], cwd: Path) -> None:
    """model-co is a sonnet coordinator whose herdr cwd is `cwd`."""
    Path(env["STUB_DIR"], "model.txt").write_text("claude-sonnet-5-5")
    set_cwd(env, "model-co", cwd)
    run(env, "manifest")
    set_row(env, "model-co", model="sonnet", effort="medium")


@pytest.fixture
def proj(renv: dict[str, str]) -> Path:
    path = Path(renv["STUB_DIR"]).parent / "proj"
    path.mkdir()
    return path


def answers(env: dict[str, str]) -> list[str]:
    path = Path(env["STUB_DIR"]) / "answers.txt"
    return path.read_text().splitlines() if path.exists() else []


def after_launch(env: dict[str, str]) -> str:
    """The herdr and agent-launch calls after the resume line was typed."""
    return stub_log(env).split("--in-pane w1:p2", 1)[1]


def after_exit(env: dict[str, str]) -> str:
    """Everything after /exit was typed."""
    return stub_log(env).split("pane run w1:p2 /exit", 1)[1]


def rows(env: dict[str, str], action: str) -> list[dict]:
    return [r for r in records(env) if r["action"] == action]


@pytest.mark.parametrize("home", [False, True])
def test_trust_screen_for_the_recorded_folder_is_answered_yes(
    renv: dict[str, str], proj: Path, home: bool
) -> None:
    """Ruling trust-recorded-path-ruling-2026-12-02: a match is trusted."""
    folder = Path("/home/lucas") if home else proj
    prep(renv, folder)
    set_screens(renv, "start", trust_screen(folder, home=home))
    res = restart(renv, "model-co")
    assert res.returncode == 0, res.stderr
    assert answers(renv) == ["Yes, I trust this folder"]
    assert after_launch(renv).count("send-keys w1:p2 down") == 1
    [ans] = rows(renv, "restart-screen")
    assert ans["screen"] == "trust prompt"
    assert ans["evidence"]["recorded_realpath"] == str(folder.resolve())


def test_trust_stop_names_the_tab_and_the_folder(
    renv: dict[str, str], proj: Path
) -> None:
    other = proj.parent / "other"
    other.mkdir()
    prep(renv, proj)
    set_screens(renv, "start", trust_screen(other))
    res = restart(renv, "model-co")
    assert res.returncode == 5
    assert "tab w1:t2" in res.stderr
    assert f"folder {other}" in res.stderr
    assert "the trust answer is the user's" in res.stderr
    assert "needs the user" in records(renv)[-1]["reason"]


def test_trust_screen_for_another_folder_stops_without_a_key(
    renv: dict[str, str], proj: Path
) -> None:
    other = proj.parent / "other"
    other.mkdir()
    prep(renv, proj)
    set_screens(renv, "start", trust_screen(other))
    res = restart(renv, "model-co")
    assert res.returncode == 5
    assert "needs the user: trust prompt in w1:p2" in res.stderr
    assert "send-keys" not in after_launch(renv)
    assert answers(renv) == []
    assert not rows(renv, "restart-screen")
    assert records(renv)[-1]["exit_code"] == 5


def test_trust_screen_for_a_recreated_folder_stops(
    renv: dict[str, str], proj: Path
) -> None:
    prep(renv, proj)
    hook = Path(renv["STUB_DIR"]) / "exit-hook"
    hook.write_text(f"mv '{proj}' '{proj}.old'\nmkdir '{proj}'\n")
    set_screens(renv, "start", trust_screen(proj))
    res = restart(renv, "model-co")
    assert res.returncode == 5
    assert "needs the user: trust prompt in w1:p2" in res.stderr
    assert "send-keys" not in after_launch(renv)
    assert answers(renv) == []


def test_trust_screen_with_no_recorded_folder_stops(renv: dict[str, str]) -> None:
    prep(renv, Path("/nonexistent/recorded"))
    set_screens(renv, "start", trust_screen("/nonexistent/recorded"))
    res = restart(renv, "model-co")
    assert res.returncode == 5
    assert "send-keys" not in after_launch(renv)


def test_trust_screen_that_does_not_parse_stops(
    renv: dict[str, str], proj: Path
) -> None:
    prep(renv, proj)
    odd = option_screen(["Accessing workspace:"], ["No, exit", "Yes, trust it"])
    set_screens(renv, "start", odd)
    res = restart(renv, "model-co")
    assert res.returncode == 5
    assert "send-keys" not in after_launch(renv)


def make_worktree(root: Path, kind: str) -> tuple[Path, Path]:
    """A repository and a worktree of it, as git or as jj makes them."""
    repo = root / "repo"
    repo.mkdir()
    if kind == "git":
        (repo / ".git" / "worktrees" / "wt").mkdir(parents=True)
        wt = repo / ".claude" / "worktrees" / "wt"
        wt.mkdir(parents=True)
        (wt / ".git").write_text(f"gitdir: {repo}/.git/worktrees/wt\n")
    else:
        (repo / ".jj" / "repo").mkdir(parents=True)
        wt = root / "jj-workspaces" / "repo" / "wt"
        (wt / ".jj").mkdir(parents=True)
        (wt / ".jj" / "repo").write_text(
            os.path.relpath(repo / ".jj" / "repo", wt / ".jj")
        )
    return repo, wt


@pytest.fixture(params=["git", "jj"])
def worktree(renv: dict[str, str], request: pytest.FixtureRequest) -> tuple[Path, Path]:
    """prep() done for a session whose herdr cwd is the repo (W5)."""
    repo, wt = make_worktree(Path(renv["STUB_DIR"]).parent, request.param)
    prep(renv, repo)
    Path(renv["STUB_DIR"], "status-cwd.txt").write_text(str(wt))
    return repo, wt


def test_worktree_session_resumes_into_its_worktree_and_keeps_it(
    renv: dict[str, str], worktree: tuple[Path, Path]
) -> None:
    repo, wt = worktree
    set_screens(renv, "exit", worktree_exit_screen("wt", wt))
    res = restart(renv, "model-co")
    assert res.returncode == 0, res.stderr
    assert (
        "--model sonnet --effort medium --name model-co --resume s-co "
        "--in-pane w1:p2 -- --worktree wt"
    ) in stub_log(renv)
    assert answers(renv) == [f"1. Keep worktree    Stays at {wt}"]
    [rec] = rows(renv, "restart-record")
    state = rec["state"]
    assert state["cwd"] == str(wt)
    assert state["worktree"] == "wt"
    assert state["worktree_kind"] in ("git", "jj")
    assert state["repo_root"] == str(repo.resolve())
    [ans] = rows(renv, "restart-screen")
    assert ans["screen"] == "worktree exit prompt"
    assert ans["option"].startswith("1. Keep worktree")
    assert ans["evidence"]["recorded_worktree"] == "wt"
    assert ans["evidence"]["stays_at"] == str(wt)


def test_worktree_exit_screen_is_never_answered_with_remove(
    renv: dict[str, str], worktree: tuple[Path, Path]
) -> None:
    _, wt = worktree
    set_screens(renv, "exit", worktree_exit_screen("wt", wt, sel=1))
    res = restart(renv, "model-co")
    assert res.returncode == 0, res.stderr
    assert answers(renv) == [f"1. Keep worktree    Stays at {wt}"]
    assert after_exit(renv).count("send-keys w1:p2 up") == 1


def test_worktree_session_that_lands_in_the_repo_fails(
    renv: dict[str, str], worktree: tuple[Path, Path]
) -> None:
    Path(renv["STUB_DIR"], "ignore-worktree").write_text("")
    res = restart(renv, "model-co")
    assert res.returncode == 4
    assert "cwd" in res.stderr
    assert "-- --worktree wt" in stub_log(renv)


def test_worktree_exit_screen_without_a_recorded_worktree_stops(
    renv: dict[str, str], proj: Path
) -> None:
    prep(renv, proj)
    set_screens(renv, "exit", worktree_exit_screen("wt", proj))
    res = restart(renv, "model-co")
    assert res.returncode == 5
    assert "needs the user: worktree exit prompt in w1:p2" in res.stderr
    assert "send-keys" not in after_exit(renv)
    assert "--in-pane" not in stub_log(renv)


def test_worktree_exit_screen_for_another_path_stops(
    renv: dict[str, str], worktree: tuple[Path, Path]
) -> None:
    repo, _ = worktree
    set_screens(renv, "exit", worktree_exit_screen("wt", repo / "elsewhere"))
    res = restart(renv, "model-co")
    assert res.returncode == 5
    assert "send-keys" not in after_exit(renv)
    assert answers(renv) == []


def test_stale_exit_text_is_waited_out_before_the_resume_line(
    renv: dict[str, str], proj: Path
) -> None:
    prep(renv, proj)
    stub = Path(renv["STUB_DIR"])
    stale = worktree_exit_screen("wt", proj)
    dialog = "\n".join(stale["head"]) + "\n❯ " + stale["options"][0] + "\n"
    (stub / "stale-dialog.txt").write_text(dialog + "  " + stale["options"][1] + "\n")
    (stub / "stale-exit").write_text("3")
    res = restart(renv, "model-co")
    assert res.returncode == 0, res.stderr
    assert not (stub / "typed-into-dialog").exists()
    assert "--in-pane w1:p2" in stub_log(renv)


def test_unknown_screen_stops_without_a_key(renv: dict[str, str], proj: Path) -> None:
    prep(renv, proj)
    odd = option_screen(["A new question needs an answer", ""], ["1. Allow", "2. Deny"])
    set_screens(renv, "start", odd)
    res = restart(renv, "model-co")
    assert res.returncode == 5
    assert "needs the user: unknown screen in w1:p2" in res.stderr
    assert "send-keys" not in after_launch(renv)
    assert answers(renv) == []


def mcp_files(env: dict[str, str], proj: Path, enabled: list[str]) -> None:
    servers = {n: {"command": "x"} for n in ("known", "extra")}
    (proj / ".mcp.json").write_text(json.dumps({"mcpServers": servers}))
    key = str(proj.resolve())
    state = {"projects": {key: {"enabledMcpjsonServers": enabled}}}
    Path(env["COS_CLAUDE_JSON"]).write_text(json.dumps(state))


def test_mcp_approval_for_a_server_enabled_before_the_stop_is_approved(
    renv: dict[str, str], proj: Path
) -> None:
    mcp_files(renv, proj, ["known"])
    prep(renv, proj)
    set_screens(renv, "start", mcp_screen("known"))
    res = restart(renv, "model-co")
    assert res.returncode == 0, res.stderr
    assert answers(renv) == ["2. Use this MCP server"]
    assert after_launch(renv).count("send-keys w1:p2 down") == 1
    [ans] = rows(renv, "restart-screen")
    assert ans["screen"] == "MCP approval prompt"
    assert ans["evidence"]["servers"] == ["known"]
    assert ans["evidence"]["enabled_before"] == ["known"]


@pytest.mark.parametrize(
    "hook",
    [
        "echo '{}' > '{p}/.mcp.json'\n",
        "rm -f '{p}/.mcp.json'\n",
    ],
)
def test_mcp_approval_stops_when_mcp_json_changed_after_the_record(
    renv: dict[str, str], proj: Path, hook: str
) -> None:
    mcp_files(renv, proj, ["known"])
    prep(renv, proj)
    Path(renv["STUB_DIR"], "exit-hook").write_text(hook.replace("{p}", str(proj)))
    set_screens(renv, "start", mcp_screen("known"))
    res = restart(renv, "model-co")
    assert res.returncode == 5
    assert "needs the user: MCP approval prompt in w1:p2" in res.stderr
    assert ".mcp.json" in res.stderr
    assert "send-keys" not in after_launch(renv)
    assert answers(renv) == []


def test_mcp_approval_stops_when_mcp_json_appeared_after_the_record(
    renv: dict[str, str], proj: Path
) -> None:
    mcp_files(renv, proj, ["known"])
    (proj / ".mcp.json").unlink()
    prep(renv, proj)
    hook = "echo '{\"mcpServers\":{}}' > '{p}/.mcp.json'\n"
    Path(renv["STUB_DIR"], "exit-hook").write_text(hook.replace("{p}", str(proj)))
    set_screens(renv, "start", mcp_screen("known"))
    res = restart(renv, "model-co")
    assert res.returncode == 5
    assert ".mcp.json" in res.stderr
    assert "send-keys" not in after_launch(renv)
    assert answers(renv) == []


@pytest.mark.parametrize("name", ["extra", "evil"])
def test_mcp_approval_for_a_new_server_stops(
    renv: dict[str, str], proj: Path, name: str
) -> None:
    mcp_files(renv, proj, ["known"])
    prep(renv, proj)
    set_screens(renv, "start", mcp_screen(name))
    res = restart(renv, "model-co")
    assert res.returncode == 5
    assert "needs the user: MCP approval prompt in w1:p2" in res.stderr
    assert "send-keys" not in after_launch(renv)
    assert answers(renv) == []


def test_resume_prompt_is_answered_with_resume(
    renv: dict[str, str], proj: Path
) -> None:
    prep(renv, proj)
    screen = option_screen(
        ["Resume this conversation?", ""],
        ["1. Resume", "2. Start a new conversation"],
        sel=1,
    )
    set_screens(renv, "start", screen)
    res = restart(renv, "model-co")
    assert res.returncode == 0, res.stderr
    assert answers(renv) == ["1. Resume"]
    assert after_launch(renv).count("send-keys w1:p2 up") == 1
    [ans] = rows(renv, "restart-screen")
    assert ans["screen"] == "resume prompt"
    assert ans["evidence"]["recorded_session_id"] == "s-co"


def test_two_screens_in_a_row_are_each_answered_and_logged(
    renv: dict[str, str], proj: Path
) -> None:
    mcp_files(renv, proj, ["known"])
    prep(renv, proj)
    resume = option_screen(
        ["Resume this conversation?", ""], ["1. Resume", "2. Start a new conversation"]
    )
    set_screens(renv, "start", resume, mcp_screen("known"))
    res = restart(renv, "model-co")
    assert res.returncode == 0, res.stderr
    assert answers(renv) == ["1. Resume", "2. Use this MCP server"]
    assert [r["screen"] for r in rows(renv, "restart-screen")] == [
        "resume prompt",
        "MCP approval prompt",
    ]


@pytest.mark.parametrize(
    "text",
    [
        "Your worktree /x/wt no longer exists",
        "Could not verify your worktree /x/wt this time",
        "Did not re-enter your worktree /x/wt",
        "Could not re-enter your worktree /x/wt",
        "No conversation found with session ID: s-co",
        "This conversation is already open in another running Claude session",
    ],
)
def test_worktree_notice_or_resume_error_fails_the_restart(
    renv: dict[str, str], proj: Path, text: str
) -> None:
    prep(renv, proj)
    Path(renv["STUB_DIR"], "notice.txt").write_text(text + "\n")
    res = restart(renv, "model-co")
    assert res.returncode == 4
    assert text in res.stderr
    assert records(renv)[-1]["exit_code"] == 4


def test_worktree_trust_error_stops_for_the_user(
    renv: dict[str, str], worktree: tuple[Path, Path]
) -> None:
    Path(renv["STUB_DIR"], "worktree-trust-error").write_text("")
    res = restart(renv, "model-co")
    assert res.returncode == 5
    assert "needs the user: worktree trust error in w1:p2" in res.stderr
    assert "send-keys" not in after_launch(renv)


@pytest.mark.parametrize(
    ("hook", "changed"),
    [
        ("true\n", []),
        ("echo '{\"a\":2}' > '{p}/.claude/settings.json'\n", [".claude/settings.json"]),
        (
            "mkdir -p '{p}/.claude/hooks'\necho x > '{p}/.claude/hooks/h.sh'\n",
            [".claude/hooks"],
        ),
    ],
)
def test_config_fingerprint_change_is_logged_by_file_and_does_not_stop(
    renv: dict[str, str], proj: Path, hook: str, changed: list[str]
) -> None:
    (proj / ".claude").mkdir()
    (proj / ".claude" / "settings.json").write_text('{"a":1}')
    (proj / ".mcp.json").write_text("{}")
    prep(renv, proj)
    Path(renv["STUB_DIR"], "exit-hook").write_text(hook.replace("{p}", str(proj)))
    res = restart(renv, "model-co")
    assert res.returncode == 0, res.stderr
    [rec] = rows(renv, "restart-record")
    assert set(rec["state"]["fingerprint"]) == {".claude/settings.json", ".mcp.json"}
    [fp] = rows(renv, "restart-fingerprint")
    assert fp["changed"] == changed
    assert records(renv)[-1]["exit_code"] == 0


def test_flags_the_resume_does_not_restore_are_passed_again(
    renv: dict[str, str],
) -> None:
    add_agent(renv, "reformer-x", "w6:t1")
    run(renv, "manifest")
    launch = (
        "env -C /x claude --resume i --name reformer-x --model claude-opus-5-5 "
        "--add-dir /a --add-dir /b --fallback-model sonnet --agent foo"
    )
    set_row(renv, "reformer-x", model="claude-opus-5-5", launch=launch)
    res = restart(renv, "reformer-x")
    assert res.returncode == 0, res.stderr
    assert (
        "--resume s-reformer-x --in-pane w6:p1 -- --add-dir /a --add-dir /b "
        "--fallback-model sonnet\n"
    ) in stub_log(renv)


def test_flags_after_the_double_dash_of_an_agent_launch_line_are_passed_again(
    renv: dict[str, str], proj: Path
) -> None:
    prep(renv, proj)
    launch = (
        "env -C /x agent-launch coordinator model --resume s-co --model sonnet "
        "--effort medium -- --add-dir /d1 --settings /s.json --agent foo"
    )
    set_row(renv, "model-co", launch=launch)
    res = restart(renv, "model-co")
    assert res.returncode == 0, res.stderr
    assert "--in-pane w1:p2 -- --add-dir /d1 --settings /s.json --agent foo\n" in (
        stub_log(renv)
    )


def test_brand_executive_keeps_its_agent_flag_after_the_double_dash(
    renv: dict[str, str],
) -> None:
    add_agent(renv, "brand-executive", "w6:t1")
    Path(renv["STUB_DIR"], "model.txt").write_text("claude-fable-1")
    run(renv, "manifest")
    launch = (
        "env -C /home/lucas/me-os agent-launch executive brand --resume "
        "d5fc7baf-5297-4b5a-a22a-bad523e82d9e --model fable --effort xhigh "
        "-- --agent brand-studio"
    )
    set_row(renv, "brand-executive", model="fable", effort="xhigh", launch=launch)
    res = restart(renv, "brand-executive", "--user-word", "restart it")
    assert res.returncode == 0, res.stderr
    assert (
        "executive brand --harness claude --model fable --effort xhigh "
        "--resume s-brand-executive --in-pane w6:p1 -- --agent brand-studio\n"
    ) in stub_log(renv)


def test_flags_agent_launch_builds_or_restart_adds_are_not_doubled(
    renv: dict[str, str], proj: Path
) -> None:
    prep(renv, proj)
    launch = (
        "env -C /x agent-launch coordinator model --resume s-co --model sonnet "
        "--effort medium -- --worktree old --session-dir /d --tools Read "
        "--allowedTools Bash --add-dir /d1 --agent foo"
    )
    set_row(renv, "model-co", launch=launch)
    res = restart(renv, "model-co")
    assert res.returncode == 0, res.stderr
    tail = after_launch(renv).splitlines()[0]
    assert tail.endswith(" -- --tools Read --add-dir /d1 --agent foo"), tail


# --- Pi sessions (item C3S, Pi addendum) ------------------------------------

PI_PANE = "w4:p1"


def pi_cwd(env: dict[str, str]) -> Path:
    """A real folder for a Pi session to run in."""
    path = Path(env["STUB_DIR"]).parent / "pcwd"
    path.mkdir(exist_ok=True)
    return path


def pi_session(
    env: dict[str, str], cwd: Path | str | None = None, name: str = "pi-executive"
) -> None:
    """A Pi executive in w4:t1 that runs in `cwd`, on openrouter/m1 at thinking high."""
    add_agent(env, name, "w4:t1", harness="pi", cwd=str(cwd or pi_cwd(env)))
    run(env, "manifest")
    set_row(env, name, model="openrouter/m1", effort="high")


def pi_trust(env: dict[str, str], root: Path | str, value: bool = True) -> None:
    """A trust.json entry in the Pi directory the tool reads."""
    pi_dir = Path(env["COS_PI_DIR"])
    pi_dir.mkdir(parents=True, exist_ok=True)
    path = pi_dir / "trust.json"
    data = json.loads(path.read_text()) if path.exists() else {}
    data[str(root)] = value
    path.write_text(json.dumps(data))


def pi_restart(env: dict[str, str], *extra: str) -> subprocess.CompletedProcess[str]:
    return restart(env, "pi-executive", "--user-word", "go", *extra)


def pi_after_launch(env: dict[str, str]) -> str:
    return stub_log(env).split(f"--in-pane {PI_PANE}", 1)[1]


def pi_selector(
    head: list[str],
    options: list[str],
    sel: int = 0,
    lag: bool = False,
    below: list[str] | None = None,
) -> dict:
    """A Pi selector as the pane shows it (cases/E1.md and E5.md): old shell text
    above, a rule, a one-space title, ` \u2192 ` on the selected row, the hint,
    a rule, and for the MCP prompt the live footer below."""
    pre = (
        "~/.cache/agents/pi-restart-test/a \u2022 pit-a1\n"
        "0.0%/53k (auto)    (llama-swap) orca-q8 \u2022 low\n"
        "[23:14:40-0500]\n"
        "\u2026/agents/pi-restart-test/a $ cd /x && pi --model m --name pit-e1\n"
        f"{RULE}\n"
    )
    return {
        "head": [" " + h for h in head],
        "options": options,
        "sel": sel,
        "lag": lag,
        "sel_mark": " \u2192 ",
        "other_mark": "   ",
        "tail": [HINT, RULE, *(below or [])],
        "pre": pre,
    }


def pi_trust_screen(path: Path | str, sel: int = 0, lag: bool = False) -> dict:
    """Pi's trust dialog, verbatim from cases/E1.md."""
    head = [
        "Trust project folder?",
        str(path),
        (
            "This allows pi to load .pi settings and resources, install missing "
            "project packages, and execute project extensions."
        ),
    ]
    options = [
        "Trust",
        f"Trust parent folder ({Path(str(path)).parent})",
        "Trust (this session only)",
        "Do not trust",
        "Do not trust (this session only)",
    ]
    return pi_selector(head, options, sel, lag)


def pi_mcp_screen(name: str, endpoint: str = '"cat"') -> dict:
    """pi-mcp-adapter's project-server dialog and the footer under it, from E5.md."""
    head = [
        f"Allow project MCP server \u201c{name}\u201d?",
        "Project config: /home/lucas/.cache/agents/pi-restart-test/mcp/.pi/mcp.json",
        f"Endpoint: {endpoint}",
        (
            "This server can run local commands or make network requests with "
            "your user permissions."
        ),
    ]
    below = [
        "~/.cache/agents/pi-restart-test/mcp \u2022 pit-e5",
        "0.0%/53k (auto)" + " " * 60 + "orca-q8 \u2022 low",
        "think:low pi-rules: 0 rules \u2713 \U0001f512 Sandbox: 141 domains, 18 write paths",
    ]
    return pi_selector(head, ["Don't allow", "Allow"], below=below)


def pi_approvals(env: dict[str, str], root: Path, names: list[str]) -> None:
    pi_dir = Path(env["COS_PI_DIR"])
    pi_dir.mkdir(parents=True, exist_ok=True)
    rows = [{"projectRoot": str(root), "serverName": n} for n in names]
    (pi_dir / "mcp-project-approvals.json").write_text(
        json.dumps({"version": 1, "approvals": rows})
    )


def test_pi_row_is_named_from_its_session_file_and_classed_by_name(
    renv: dict[str, str],
) -> None:
    add_agent(
        renv,
        "cos-pi-test-executive",
        "w4:t1",
        "pi",
        title="π - cos-pi-test-executive - me-os",
    )
    run(renv, "manifest")
    data = json.loads((Path(renv["COS_STATE_DIR"]) / "manifest-live.json").read_text())
    row = next(r for r in data["sessions"] if r["pane_id"] == PI_PANE)
    assert row["session"] == "cos-pi-test-executive"
    assert row["cls"] == "executive"
    assert row["harness"] == "pi"
    assert row["model"] == "openrouter/m1"
    assert row["effort"] == "high"


def test_pi_row_without_a_session_file_is_named_by_stripping_its_title(
    renv: dict[str, str],
) -> None:
    add_agent(renv, "x", "w4:t1", "pi", title="π - side-co - some-repo")
    (Path(renv["STUB_DIR"]) / "pi" / "2026-11-29T06-40_s-x.jsonl").unlink()
    run(renv, "manifest")
    data = json.loads((Path(renv["COS_STATE_DIR"]) / "manifest-live.json").read_text())
    row = next(r for r in data["sessions"] if r["pane_id"] == PI_PANE)
    assert (row["session"], row["cls"]) == ("side-co", "coordinator")


def test_pi_executive_keeps_the_user_word_gate(renv: dict[str, str]) -> None:
    add_agent(renv, "pi-executive", "w4:t1", "pi", title="π - pi-executive - me-os")
    run(renv, "manifest")
    set_row(renv, "pi-executive", model="m1", effort="high")
    seed_notice(renv, "pi-executive", 120)
    stop = run(renv, "stop", "pi-executive", "--reason", "x", "--cron-checked")
    assert stop.returncode == 3
    assert "user pauses or retires" in stop.stderr
    res = restart(renv, "pi-executive")
    assert res.returncode == 3
    log = stub_log(renv)
    assert "tab close" not in log
    assert "pane run" not in log
    assert records(renv)[-1]["action"] == "refused"


def test_pi_row_with_no_name_is_never_stopped_without_the_user_word(
    renv: dict[str, str],
) -> None:
    add_agent(renv, "x", "w4:t1", "pi", title="")
    (Path(renv["STUB_DIR"]) / "pi" / "2026-11-29T06-40_s-x.jsonl").unlink()
    run(renv, "manifest")
    seed_notice(renv, PI_PANE, 120)
    res = run(renv, "stop", PI_PANE, "--reason", "x", "--cron-checked")
    assert res.returncode == 3
    assert "tab close" not in stub_log(renv)


def test_pi_restart_reads_only_the_visible_screen_and_records_the_footer(
    renv: dict[str, str],
) -> None:
    pi_session(renv)
    res = pi_restart(renv)
    assert res.returncode == 0, res.stderr
    log = stub_log(renv)
    assert f"pane read {PI_PANE} --source visible" in log
    assert f"pane read {PI_PANE} --lines" not in log.split("/quit", 1)[0]
    assert "executive pi --harness pi --model openrouter/m1 --effort high" in log
    assert f"--resume s-pi-executive --in-pane {PI_PANE}" in log
    [rec] = rows(renv, "restart-record")
    footer = rec["state"]["footer"]
    assert footer["name"] == "pi-executive"
    assert footer["model"] == "m1"
    assert footer["thinking"] == "high"
    assert footer["mcp"] == "5"
    assert footer["sandbox"] == "141 domains, 18 write paths"
    assert rec["state"]["session_file"].endswith("_s-pi-executive.jsonl")


@pytest.mark.parametrize(
    ("field", "after"),
    [
        ("model", {"model": "other"}),
        ("thinking", {"thinking": "low"}),
        ("name", {"name": "other-name"}),
        ("cwd", {"cwd": "/elsewhere"}),
        ("provider", {"provider": "huggingface"}),
        ("provider", {"provider": None}),
    ],
)
def test_pi_restart_fails_when_the_footer_changes(
    renv: dict[str, str], after: dict, field: str
) -> None:
    cwd = pi_cwd(renv)
    pi_session(renv)
    kw = {"cwd": cwd, "name": "pi-executive", **after}
    Path(renv["STUB_DIR"], "footer-after-w4_p1.txt").write_text(
        pi_footer(**kw), encoding="utf-8"
    )
    res = pi_restart(renv)
    assert res.returncode == 4
    assert "footer" in res.stderr
    assert field in res.stderr


def test_pi_restart_refuses_a_footer_cwd_that_is_not_the_session_cwd(
    renv: dict[str, str],
) -> None:
    pi_session(renv)
    Path(renv["STUB_DIR"], "pane-w4_p1.txt").write_text(
        pi_footer("/elsewhere", "pi-executive"), encoding="utf-8"
    )
    res = pi_restart(renv)
    assert res.returncode == 3
    assert "pane run" not in stub_log(renv)


def test_pi_restart_types_the_session_cwd_so_the_fork_prompt_cannot_come(
    renv: dict[str, str],
) -> None:
    pi_session(renv)
    set_cwd(renv, "pi-executive", Path("/home/other"))
    res = pi_restart(renv)
    assert res.returncode == 0, res.stderr
    assert f"--cwd {pi_cwd(renv).resolve()}" in stub_log(renv)


def test_pi_trust_prompt_for_the_recorded_folder_is_answered_session_only(
    renv: dict[str, str], proj: Path
) -> None:
    pi_session(renv, proj)
    pi_trust(renv, proj)
    set_screens(renv, "start", pi_trust_screen(proj))
    res = pi_restart(renv)
    assert res.returncode == 0, res.stderr
    assert answers(renv) == ["Trust (this session only)"]
    assert pi_after_launch(renv).count(f"send-keys {PI_PANE} down") == 2
    [ans] = rows(renv, "restart-screen")
    assert ans["screen"] == "pi trust prompt"


def test_pi_trust_prompt_for_the_home_folder_is_answered(
    renv: dict[str, str],
) -> None:
    pi_session(renv, Path("/home/lucas"))
    set_screens(renv, "start", pi_trust_screen("/home/lucas"))
    res = pi_restart(renv)
    assert res.returncode == 0, res.stderr
    assert answers(renv) == ["Trust (this session only)"]


def test_pi_trust_prompt_names_the_folder_when_it_stops(
    renv: dict[str, str], proj: Path
) -> None:
    other = proj.parent / "other"
    other.mkdir()
    pi_session(renv, proj)
    set_screens(renv, "start", pi_trust_screen(other))
    res = pi_restart(renv)
    assert res.returncode == 5
    assert f"needs the user: pi trust prompt in {PI_PANE}" in res.stderr
    assert f"folder {other}" in res.stderr
    assert "tab w4:t1" in res.stderr
    assert "send-keys" not in pi_after_launch(renv)
    assert answers(renv) == []
    assert not rows(renv, "restart-screen")


def test_pi_trust_prompt_for_another_folder_stops_without_a_key(
    renv: dict[str, str], proj: Path
) -> None:
    other = proj.parent / "other"
    other.mkdir()
    pi_session(renv, proj)
    pi_trust(renv, proj)
    set_screens(renv, "start", pi_trust_screen(other))
    res = pi_restart(renv)
    assert res.returncode == 5
    assert f"needs the user: pi trust prompt in {PI_PANE}" in res.stderr
    assert "send-keys" not in pi_after_launch(renv)
    assert answers(renv) == []


def test_pi_fork_prompt_is_never_answered(renv: dict[str, str], proj: Path) -> None:
    pi_session(renv, proj)
    Path(renv["STUB_DIR"], "pi-fork").write_text("")
    res = pi_restart(renv)
    assert res.returncode == 5
    assert f"needs the user: pi fork prompt in {PI_PANE}" in res.stderr
    assert "send-keys" not in pi_after_launch(renv)
    assert not any(
        " y" in ln or " Y" in ln
        for ln in stub_log(renv).splitlines()
        if "send-keys" in ln
    )
    assert records(renv)[-1]["exit_code"] == 5


def test_pi_project_mcp_prompt_for_an_approved_server_is_allowed(
    renv: dict[str, str], proj: Path
) -> None:
    pi_session(renv, proj)
    pi_approvals(renv, proj, ["known"])
    set_screens(renv, "start", pi_mcp_screen("known"))
    res = pi_restart(renv)
    assert res.returncode == 0, res.stderr
    assert answers(renv) == ["Allow"]
    assert pi_after_launch(renv).count(f"send-keys {PI_PANE} down") == 1
    [ans] = rows(renv, "restart-screen")
    assert ans["screen"] == "pi MCP approval prompt"
    assert ans["evidence"]["servers"] == ["known"]


def test_pi_project_mcp_prompt_for_a_new_server_stops(
    renv: dict[str, str], proj: Path
) -> None:
    pi_session(renv, proj)
    pi_approvals(renv, proj, ["known"])
    set_screens(renv, "start", pi_mcp_screen("evil"))
    res = pi_restart(renv)
    assert res.returncode == 5
    assert f"needs the user: pi MCP approval prompt in {PI_PANE}" in res.stderr
    assert "send-keys" not in pi_after_launch(renv)


@pytest.mark.parametrize(
    ("text", "label"),
    [
        ("Session cwd does not exist: /gone\n", "pi missing cwd prompt"),
        ("Press any key to continue...\n", "pi keypress prompt"),
        ('Pi\'s built-in MCP is signed in to "x" (http://h).\n', "pi sign-in prompt"),
        ("Allow for this session only\nAbort (keep blocked)\n", "pi sandbox prompt"),
        ("MCP: srv wants to run tool\nAllow once\n", "pi tool approval prompt"),
        ("Waiting for your answer\n", "pi question prompt"),
    ],
)
def test_pi_other_dialogs_stop_for_the_user(
    renv: dict[str, str], proj: Path, text: str, label: str
) -> None:
    pi_session(renv, proj)
    Path(renv["STUB_DIR"], "start-text.txt").write_text(text)
    res = pi_restart(renv)
    assert res.returncode == 5
    assert f"needs the user: {label} in {PI_PANE}" in res.stderr
    assert "send-keys" not in pi_after_launch(renv)


# --- Pi restart test recommendations (amendment of C3S) -------------------------


def pi_session_file(env: dict[str, str], name: str = "pi-executive") -> Path:
    return next((Path(env["STUB_DIR"]) / "pi").glob(f"*_s-{name}.jsonl"))


def pi_pane_text(env: dict[str, str], text: str) -> None:
    Path(env["STUB_DIR"], "pane-w4_p1.txt").write_text(text, encoding="utf-8")


def test_pi_mcp_allow_is_answered_when_the_definition_fingerprints_are_unchanged(
    renv: dict[str, str], proj: Path
) -> None:
    (proj / ".pi").mkdir()
    (proj / ".pi" / "mcp.json").write_text('{"mcpServers":{"known":{"command":"cat"}}}')
    pi_session(renv, proj)
    pi_trust(renv, proj)
    pi_approvals(renv, proj, ["known"])
    set_screens(renv, "start", pi_mcp_screen("known"))
    res = pi_restart(renv)
    assert res.returncode == 0, res.stderr
    assert answers(renv) == ["Allow"]
    [ans] = [
        r
        for r in rows(renv, "restart-screen")
        if r["screen"] == "pi MCP approval prompt"
    ]
    assert set(ans["evidence"]["fingerprint"]) == {".pi/mcp.json"}


@pytest.mark.parametrize(
    "hook",
    [
        'echo \'{"mcpServers":{"known":{"command":"cat","args":["-u"]}}}\' > \'{p}/.pi/mcp.json\'\n',
        "echo '{}' > '{p}/.mcp.json'\n",
    ],
)
def test_pi_mcp_allow_stops_when_the_project_definition_changed(
    renv: dict[str, str], proj: Path, hook: str
) -> None:
    (proj / ".pi").mkdir()
    (proj / ".pi" / "mcp.json").write_text('{"mcpServers":{"known":{"command":"cat"}}}')
    pi_session(renv, proj)
    pi_trust(renv, proj)
    pi_approvals(renv, proj, ["known"])
    Path(renv["STUB_DIR"], "exit-hook").write_text(hook.replace("{p}", str(proj)))
    set_screens(renv, "start", pi_mcp_screen("known", endpoint='"cat" "-u"'))
    res = pi_restart(renv)
    assert res.returncode == 5
    assert f"needs the user: pi MCP approval prompt in {PI_PANE}" in res.stderr
    assert "send-keys" not in pi_after_launch(renv)
    assert answers(renv) == []


SANDBOX_PROMPT = (
    '\U0001f4d6 Read blocked: "/usr/lib/os-release" is not in allowRead\n'
    "⏳ Auto-abort in 598s (permission stays blocked)\n"
    " → [s] Allow for this session only\n"
    "   [esc] Abort (keep blocked)\n"
    "   [P] Allow for this project  → /x/.pi/sandbox.json\n"
    "   [A] Allow for all projects  → /home/lucas/.pi/agent/sandbox.json\n"
    "↑↓ navigate, tab edit, enter select, esc/ctrl+c cancel\n"
)
MISSING_CWD = (
    f"{RULE}\n"
    " Session cwd does not exist: /home/lucas/.cache/agents/pi-restart-test/gone\n"
    " → Continue in /x/other (asks again next time)\n"
    "   Fork into /x/other (new session ID, original kept)\n"
    "   Cancel\n"
    f"{HINT}\n"
    f"{RULE}\n"
)
RESUME_PICKER = (
    "Resume Session (Current Folder)\n"
    'tab scope · re:<pattern> regex · "phrase" exact\n'
    "ctrl+s sort · ctrl+n named · ctrl+d delete · ctrl+p path (off)\n"
    ">\n"
    "› pit-c7  3 now\n"
)


@pytest.mark.parametrize(
    ("text", "label"),
    [
        (SANDBOX_PROMPT, "pi sandbox prompt"),
        (MISSING_CWD, "pi missing cwd prompt"),
        (RESUME_PICKER, "pi resume picker"),
    ],
)
def test_pi_real_dialogs_stop_for_the_user(
    renv: dict[str, str], text: str, label: str
) -> None:
    pi_session(renv)
    Path(renv["STUB_DIR"], "start-text.txt").write_text(text, encoding="utf-8")
    res = pi_restart(renv)
    assert res.returncode == 5
    assert f"needs the user: {label} in {PI_PANE}" in res.stderr
    assert "send-keys" not in pi_after_launch(renv)


def test_pi_unknown_selector_with_the_real_hint_stops_without_a_key(
    renv: dict[str, str],
) -> None:
    pi_session(renv)
    odd = pi_selector(["A new Pi question"], ["Yes", "No"])
    set_screens(renv, "start", odd)
    res = pi_restart(renv)
    assert res.returncode == 5
    assert f"needs the user: unknown screen in {PI_PANE}" in res.stderr
    assert "send-keys" not in pi_after_launch(renv)


def test_pi_restart_takes_model_and_thinking_from_the_running_footer(
    renv: dict[str, str],
) -> None:
    cwd = pi_cwd(renv)
    pi_session(renv)
    footer = pi_footer(cwd, "pi-executive", model="m2", thinking="low")
    pi_pane_text(renv, footer)
    Path(renv["STUB_DIR"], "footer-w4_p1.txt").write_text(footer, encoding="utf-8")
    res = pi_restart(renv)
    assert res.returncode == 0, res.stderr
    assert "--model openrouter/m2 --effort low" in stub_log(renv)
    assert "--model openrouter/m1" not in stub_log(renv)
    [launch] = rows(renv, "restart-launch")
    assert launch["model_from"] == "footer"


def test_pi_roster_takes_the_model_from_the_last_assistant_message(
    renv: dict[str, str],
) -> None:
    add_agent(renv, "pi-executive", "w4:t1", "pi", cwd=str(pi_cwd(renv)))
    entry = {
        "type": "message",
        "message": {
            "role": "assistant",
            "provider": "llama-swap",
            "model": "m2",
            "thinkingLevel": "low",
        },
    }
    with pi_session_file(renv).open("a") as fh:
        fh.write(json.dumps(entry) + "\n")
    run(renv, "manifest")
    data = json.loads((Path(renv["COS_STATE_DIR"]) / "manifest-live.json").read_text())
    row = next(r for r in data["sessions"] if r["pane_id"] == PI_PANE)
    assert (row["model"], row["effort"]) == ("llama-swap/m2", "low")


def test_pi_restart_passes_the_session_dir_when_the_file_is_outside_the_default(
    renv: dict[str, str],
) -> None:
    pi_session(renv)
    res = pi_restart(renv)
    assert res.returncode == 0, res.stderr
    sess_dir = pi_session_file(renv).parent
    assert f"--in-pane {PI_PANE} -- --session-dir {sess_dir}\n" in stub_log(renv)


def test_pi_restart_adds_no_session_dir_for_the_default_directory(
    renv: dict[str, str],
) -> None:
    cwd = pi_cwd(renv)
    pi_session(renv)
    enc = "--" + str(cwd.resolve()).strip("/").replace("/", "-") + "--"
    dest = Path(renv["COS_PI_DIR"]) / "sessions" / enc
    dest.mkdir(parents=True)
    old = pi_session_file(renv)
    new = dest / old.name
    old.rename(new)
    path = Path(renv["STUB_DIR"]) / "agents.json"
    data = json.loads(path.read_text())
    for a in data["result"]["agents"]:
        if a["pane_id"] == PI_PANE:
            a["agent_session"]["value"] = str(new)
    path.write_text(json.dumps(data))
    res = pi_restart(renv)
    assert res.returncode == 0, res.stderr
    assert "--session-dir" not in stub_log(renv)


def test_pi_restart_never_types_a_bare_model_id(renv: dict[str, str]) -> None:
    """A bare id in the roster is replaced by the footer's exact provider/id."""
    pi_session(renv)
    set_row(renv, "pi-executive", model="m1")
    res = pi_restart(renv)
    assert res.returncode == 0, res.stderr
    assert "--model openrouter/m1 " in stub_log(renv)
    assert "--model m1 " not in stub_log(renv)


@pytest.mark.parametrize(
    "text",
    [
        (
            "Warning: Could not restore model llama-swap/pit-no-such-model. "
            "Using openrouter/z-ai/glm-5.3-flash"
        ),
        (
            'Warning: Model "pit-no-such-model" not found for provider '
            '"llama-swap". Using custom model id.'
        ),
        "No session found matching '01a22ab0-caef-7322-8476-ce493e928519'",
        'Error: Model "nosuchmodel-zz" not found. Use --list-models to see available models.',
    ],
)
def test_pi_model_and_session_failures_fail_the_restart(
    renv: dict[str, str], text: str
) -> None:
    pi_session(renv)
    Path(renv["STUB_DIR"], "notice.txt").write_text(" " + text + "\n")
    res = pi_restart(renv)
    assert res.returncode == 4
    assert text in res.stderr


def test_pi_title_with_two_parts_is_not_a_name(renv: dict[str, str]) -> None:
    add_agent(renv, "x", "w4:t1", "pi", title="π - pi-executive")
    pi_session_file(renv, "x").unlink()
    run(renv, "manifest")
    data = json.loads((Path(renv["COS_STATE_DIR"]) / "manifest-live.json").read_text())
    row = next(r for r in data["sessions"] if r["pane_id"] == PI_PANE)
    assert row["session"] == PI_PANE
    assert row["named"] is False
    seed_notice(renv, PI_PANE, 120)
    res = run(renv, "stop", PI_PANE, "--reason", "x", "--cron-checked")
    assert res.returncode == 3
    assert "tab close" not in stub_log(renv)


@pytest.mark.parametrize("dialog", [SANDBOX_PROMPT, MISSING_CWD])
def test_pi_restart_scans_for_an_open_dialog_before_typing_quit(
    renv: dict[str, str], dialog: str
) -> None:
    cwd = pi_cwd(renv)
    pi_session(renv)
    pi_pane_text(renv, dialog + pi_footer(cwd, "pi-executive"))
    res = pi_restart(renv)
    assert res.returncode == 5
    assert "/quit" not in stub_log(renv)
    assert "send-keys" not in stub_log(renv)


def trust_case(
    renv: dict[str, str], proj: Path, *, entry: tuple[Path, bool] | None = None
) -> subprocess.CompletedProcess[str]:
    pi_session(renv, proj)
    if entry:
        pi_trust(renv, *entry)
    set_screens(renv, "start", pi_trust_screen(proj))
    return pi_restart(renv)


def test_pi_trust_with_a_trusted_parent_entry_is_answered(
    renv: dict[str, str], proj: Path
) -> None:
    res = trust_case(renv, proj, entry=(proj.parent, True))
    assert res.returncode == 0, res.stderr
    assert answers(renv) == ["Trust (this session only)"]
    [rec] = rows(renv, "restart-record")
    assert rec["state"]["trust"] == "trusted"


def test_pi_trust_prompt_with_a_nearer_false_entry_stops(
    renv: dict[str, str], proj: Path
) -> None:
    pi_trust(renv, proj.parent, True)
    res = trust_case(renv, proj, entry=(proj, False))
    assert res.returncode == 5
    assert f"needs the user: pi trust prompt in {PI_PANE}" in res.stderr
    assert "send-keys" not in pi_after_launch(renv)
    assert answers(renv) == []


def test_pi_trust_prompt_with_no_trust_json_entry_is_answered_on_a_path_match(
    renv: dict[str, str], proj: Path
) -> None:
    res = trust_case(renv, proj)
    assert res.returncode == 0, res.stderr
    assert rows(renv, "restart-record")[0]["state"]["trust"] == "unknown"


def test_pi_trust_prompt_with_a_gone_session_cwd_refuses_before_any_key(
    renv: dict[str, str], proj: Path
) -> None:
    pi_session(renv, Path("/nonexistent/recorded"))
    set_screens(renv, "start", pi_trust_screen(proj))
    res = pi_restart(renv)
    assert res.returncode == 3
    assert "the session cwd of pi-executive is gone" in res.stderr
    assert answers(renv) == []
    assert "send-keys" not in stub_log(renv)


def test_pi_trust_prompt_after_a_no_approve_launch_stops(
    renv: dict[str, str], proj: Path
) -> None:
    pi_session(renv, proj)
    pi_trust(renv, proj, True)
    set_row(renv, "pi-executive", launch="env -C /x pi --no-approve --model m")
    set_screens(renv, "start", pi_trust_screen(proj))
    res = pi_restart(renv)
    assert res.returncode == 5
    assert "send-keys" not in pi_after_launch(renv)


def test_pi_trust_prompt_after_the_untrusted_notice_stops(
    renv: dict[str, str], proj: Path
) -> None:
    pi_session(renv, proj)
    pi_trust(renv, proj, True)
    notice = (
        " This project is not trusted. Project .pi resources and packages are "
        "ignored. Use /trust to save a trust decision, then restart pi.\n"
    )
    pi_pane_text(renv, notice + pi_footer(proj, "pi-executive"))
    set_screens(renv, "start", pi_trust_screen(proj))
    res = pi_restart(renv)
    assert res.returncode == 5
    assert "send-keys" not in pi_after_launch(renv)


def test_pi_session_id_with_an_underscore_resumes_whole(renv: dict[str, str]) -> None:
    add_agent(
        renv, "pi-executive", "w4:t1", "pi", cwd=str(pi_cwd(renv)), sid="pit_custom_1"
    )
    run(renv, "manifest")
    set_row(renv, "pi-executive", model="openrouter/m1", effort="high")
    res = pi_restart(renv)
    assert res.returncode == 0, res.stderr
    assert "--resume pit_custom_1 --in-pane" in stub_log(renv)


def test_pi_extension_flags_are_passed_again(renv: dict[str, str]) -> None:
    pi_session(renv)
    launch = (
        "env -C /x agent-launch executive pi --harness pi --resume i "
        "--model openrouter/m1 -- -e /x/ext.ts --extension /y/other.ts"
    )
    set_row(renv, "pi-executive", launch=launch)
    res = pi_restart(renv)
    assert res.returncode == 0, res.stderr
    assert "-e /x/ext.ts --extension /y/other.ts" in stub_log(renv)


def test_pi_count_changes_are_warnings_not_failures(renv: dict[str, str]) -> None:
    cwd = pi_cwd(renv)
    pi_session(renv)
    after = pi_footer(cwd, "pi-executive", mcp=4)
    Path(renv["STUB_DIR"], "footer-after-w4_p1.txt").write_text(after, encoding="utf-8")
    res = pi_restart(renv)
    assert res.returncode == 0, res.stderr
    [warn] = rows(renv, "restart-footer-warning")
    assert warn["changed"] == {"mcp": ["5", "4"]}


@pytest.mark.parametrize(
    "footer",
    [
        lambda cwd: pi_footer(cwd, "pi-executive", width=88),
        lambda cwd: pi_footer(cwd, "pi-executive").replace(
            "Sandbox: 141 domains, 18 write paths", "Sandbox: 141 domains, ..."
        ),
        lambda cwd: pi_footer(cwd, "pi-executive", provider=None),
        lambda cwd: pi_footer(cwd, "pi-exec..."),
    ],
)
def test_pi_restart_refuses_to_record_a_narrow_or_cut_footer(
    renv: dict[str, str], footer: object
) -> None:
    cwd = pi_cwd(renv)
    pi_session(renv)
    pi_pane_text(renv, footer(cwd))  # type: ignore[operator]
    res = pi_restart(renv)
    assert res.returncode == 3
    assert "/quit" not in stub_log(renv)


# --- launch overrides -------------------------------------------------------

OLD_LAUNCH = "agent-launch --model opus --effort high --name a-executive"
NEW_LAUNCH = "agent-launch --model fable --effort xhigh --name a-executive"


def seed_prior(env: dict[str, str], name: str, launch: str) -> None:
    path = Path(env["COS_STATE_DIR"]) / "restart" / "manifest-2026-11-26.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"rows": [{"session": name, "cls": "executive", "launch": launch}]})
    )


def overrides_path(env: dict[str, str]) -> Path:
    return Path(env["COS_STATE_DIR"]) / "restart" / "launch-overrides.jsonl"


def seed_override(env: dict[str, str], ruling: Path | str, launch: str) -> None:
    path = overrides_path(env)
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "session": "a-executive",
        "launch": launch,
        "date": "2026-12-04",
        "ruling": str(ruling),
    }
    with path.open("a") as fh:
        fh.write(json.dumps(row) + "\n")


def manifest_row(env: dict[str, str], name: str) -> dict:
    data = json.loads((Path(env["COS_STATE_DIR"]) / "manifest-live.json").read_text())
    return {r["session"]: r for r in data["sessions"]}[name]


@pytest.fixture
def ruling(tmp_path: Path) -> Path:
    path = tmp_path / "ruling.pact"
    path.write_text("<ruling/>")
    return path


def test_without_an_overrides_file_the_prior_launch_stands(env: dict[str, str]) -> None:
    seed_prior(env, "a-executive", OLD_LAUNCH)
    assert run(env, "manifest").returncode == 0
    row = manifest_row(env, "a-executive")
    assert row["launch"] == OLD_LAUNCH
    assert row["model"] == "opus"


def test_an_override_wins_over_the_prior_launch(
    env: dict[str, str], ruling: Path
) -> None:
    seed_prior(env, "a-executive", OLD_LAUNCH)
    seed_override(env, ruling, NEW_LAUNCH)
    assert run(env, "manifest").returncode == 0
    row = manifest_row(env, "a-executive")
    assert row["launch"] == NEW_LAUNCH
    assert (row["model"], row["effort"]) == ("fable", "xhigh")
    assert row["cls"] == "executive"


def test_the_latest_override_for_a_session_wins(
    env: dict[str, str], ruling: Path
) -> None:
    seed_prior(env, "a-executive", OLD_LAUNCH)
    seed_override(env, ruling, NEW_LAUNCH)
    seed_override(env, ruling, OLD_LAUNCH.replace("opus", "sonnet"))
    assert run(env, "manifest").returncode == 0
    assert manifest_row(env, "a-executive")["model"] == "sonnet"


def test_an_override_with_a_missing_ruling_fails_closed(
    env: dict[str, str], tmp_path: Path
) -> None:
    seed_prior(env, "a-executive", OLD_LAUNCH)
    seed_override(env, tmp_path / "gone.pact", NEW_LAUNCH)
    result = run(env, "manifest")
    assert result.returncode == 4
    assert "gone.pact" in result.stderr
    assert not (Path(env["COS_STATE_DIR"]) / "manifest-live.json").exists()


@pytest.mark.parametrize(
    "line",
    [
        "not json",
        '["a", "list"]',
        '{"session": "a-executive", "launch": "x", "date": "d"}',
        '{"session": "a-executive", "launch": "", "date": "d", "ruling": "/x"}',
    ],
)
def test_a_malformed_override_row_fails_closed(env: dict[str, str], line: str) -> None:
    seed_prior(env, "a-executive", OLD_LAUNCH)
    path = overrides_path(env)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(line + "\n")
    result = run(env, "manifest")
    assert result.returncode == 4
    assert "launch-overrides.jsonl" in result.stderr


def test_launch_override_appends_a_row_and_the_next_manifest_uses_it(
    env: dict[str, str], ruling: Path
) -> None:
    seed_prior(env, "a-executive", OLD_LAUNCH)
    done = run(
        env, "launch-override", "a-executive", "--launch", NEW_LAUNCH,
        "--ruling", str(ruling),
    )  # fmt: skip
    assert done.returncode == 0
    rows = [json.loads(x) for x in overrides_path(env).read_text().splitlines()]
    assert rows == [
        {
            "session": "a-executive",
            "launch": NEW_LAUNCH,
            "date": "2027-01-15",
            "ruling": str(ruling),
        }
    ]
    run(env, "manifest")
    assert manifest_row(env, "a-executive")["model"] == "fable"


def test_launch_override_refuses_a_missing_ruling_and_writes_nothing(
    env: dict[str, str], tmp_path: Path
) -> None:
    done = run(
        env, "launch-override", "a-executive", "--launch", NEW_LAUNCH,
        "--ruling", str(tmp_path / "gone.pact"),
    )  # fmt: skip
    assert done.returncode == 4
    assert not overrides_path(env).exists()
