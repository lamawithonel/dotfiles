"""Tests for ~/.local/bin/jj-workspace-reaper against real temp jj repos."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(
    os.environ.get(
        "JJ_WORKSPACE_REAPER",
        Path(__file__).resolve().parents[3] / ".local/bin/jj-workspace-reaper",
    )
)
LATER = 20 * 86400


def sh(env: dict[str, str], *cmd: str) -> str:
    return subprocess.run(
        list(cmd), env=env, capture_output=True, text=True, check=True
    ).stdout


@pytest.fixture
def world(tmp_path: Path) -> dict:
    home = tmp_path / "home"
    home.mkdir()
    stub = tmp_path / "herdr"
    stub.write_text('#!/bin/sh\necho "{\\"result\\":{\\"agents\\":[]}}"\n')
    stub.chmod(0o755)
    env = {
        **os.environ,
        "HOME": str(home),
        "JJ_USER": "t",
        "JJ_EMAIL": "t@example.invalid",
        "COS_HERDR": str(stub),
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }
    src = tmp_path / "src"
    sh(env, "git", "init", "-q", "-b", "main", str(src))
    (src / "f.txt").write_text("one\n")
    sh(env, "git", "-C", str(src), "add", "f.txt")
    sh(env, "git", "-C", str(src), "commit", "-q", "-m", "base")
    primary = tmp_path / "primary"
    sh(env, "jj", "git", "clone", "--quiet", str(src), str(primary))
    root = tmp_path / "root" / "repo"
    root.mkdir(parents=True)
    for name in ("clean", "dirty", "unpushed", "busy"):
        sh(
            env,
            "jj",
            "-R",
            str(primary),
            "workspace",
            "add",
            "--quiet",
            str(root / name),
        )
    sh(env, "jj", "-R", str(root / "unpushed"), "new", "-m", "local work")
    (root / "unpushed" / "g.txt").write_text("x\n")
    (root / "dirty" / "d.txt").write_text("edit\n")
    return {"env": env, "root": tmp_path / "root", "ws": root, "primary": primary}


def run(world: dict, *args: str, later: bool = True, herdr: str | None = None):
    env = dict(world["env"])
    if later:
        env["REAPER_NOW"] = str(int(time.time()) + LATER)
    if herdr:
        env["COS_HERDR"] = herdr
    return subprocess.run(
        [str(SCRIPT), "--root", str(world["root"]), *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def verdicts(world: dict, **kw) -> dict[str, dict]:
    res = run(world, "--json", **kw)
    assert res.returncode == 0, res.stderr
    return {Path(v["path"]).name: v for v in json.loads(res.stdout)}


def test_clean_idle_workspace_is_a_candidate(world: dict) -> None:
    v = verdicts(world)
    assert v["clean"]["reap"] is True


def test_dirty_workspace_is_kept(world: dict) -> None:
    v = verdicts(world)
    assert v["dirty"]["reap"] is False
    assert any("edits" in r for r in v["dirty"]["reasons"])


def test_unpushed_commit_is_kept(world: dict) -> None:
    v = verdicts(world)
    assert v["unpushed"]["reap"] is False
    assert any("remote bookmark" in r for r in v["unpushed"]["reasons"])


def test_recent_workspace_is_kept(world: dict) -> None:
    v = verdicts(world, later=False)
    assert v["clean"]["reap"] is False
    assert any("under 7 days" in r for r in v["clean"]["reasons"])


def test_file_mtime_alone_does_not_prove_idle(world: dict) -> None:
    ws = world["ws"] / "clean"
    old = time.time() - 40 * 86400
    (ws / "note.txt").write_text("x\n")
    os.utime(ws / "note.txt", (old, old))
    # An old file does not make a young working-copy commit idle.
    v = verdicts(world, later=False)
    assert v["clean"]["reap"] is False


def test_recent_file_write_disproves_idle(world: dict) -> None:
    ws = world["ws"] / "clean"
    # Ignored by jj? No: a new file is an edit.  Use a file jj ignores.
    (ws / ".gitignore").write_text("scratch.bin\n")
    sh(world["env"], "jj", "-R", str(ws), "status")
    (ws / "scratch.bin").write_text("x\n")
    res = run(world, "--json", later=False)
    v = {Path(x["path"]).name: x for x in json.loads(res.stdout)}
    assert v["clean"]["reap"] is False


def test_herdr_pane_inside_keeps_it(world: dict, tmp_path: Path) -> None:
    ws = world["ws"] / "busy"
    stub = tmp_path / "herdr2"
    payload = json.dumps({"result": {"agents": [{"cwd": str(ws)}]}})
    stub.write_text(f"#!/bin/sh\necho '{payload}'\n")
    stub.chmod(0o755)
    v = verdicts(world, herdr=str(stub))
    assert v["busy"]["reap"] is False
    assert any("Herdr pane" in r for r in v["busy"]["reasons"])


def test_herdr_failure_keeps_everything(world: dict, tmp_path: Path) -> None:
    bad = tmp_path / "bad"
    bad.write_text("#!/bin/sh\nexit 1\n")
    bad.chmod(0o755)
    v = verdicts(world, herdr=str(bad))
    assert not any(x["reap"] for x in v.values())


def test_dry_run_is_the_default_and_removes_nothing(world: dict) -> None:
    res = run(world)
    assert res.returncode == 0
    assert "REAP" in res.stdout
    assert (world["ws"] / "clean").is_dir()


def test_reap_without_yes_prints_plan_and_refuses(world: dict) -> None:
    res = run(world, "--reap")
    assert res.returncode == 2
    assert "plan:" in res.stdout
    assert (world["ws"] / "clean").is_dir()


def test_reap_with_yes_removes_only_candidates(world: dict) -> None:
    res = run(world, "--reap", "--yes")
    assert res.returncode == 0
    assert not (world["ws"] / "clean").exists()
    assert (world["ws"] / "dirty").is_dir()
    assert (world["ws"] / "unpushed").is_dir()
    listing = sh(world["env"], "jj", "-R", str(world["primary"]), "workspace", "list")
    assert "clean" not in listing
    assert "dirty" in listing


def test_primary_store_is_never_listed(world: dict) -> None:
    out = run(world, "--json")
    names = {Path(v["path"]).name for v in json.loads(out.stdout)}
    assert "primary" not in names
