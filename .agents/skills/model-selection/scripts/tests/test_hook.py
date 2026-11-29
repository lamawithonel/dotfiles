#!/usr/bin/env python3
"""Behavior tests for hooks/require-agent-model.sh and bin/pi-dispatch.

Each case runs the hook as a subprocess.  The JSON backend is forced by a
PATH that holds only the tools that backend needs, so the jq branch and
the python3 branch are both exercised.  The fallback with neither tool
is tested on its own.  The hook fails closed: malformed input, no backend,
and an unruled mythos-band model are all denied.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hookpath import find_hook

HOOK = find_hook("require-agent-model.sh")
PI_DISPATCH = (
    HOOK.parents[2] / ".local" / "bin" / "pi-dispatch" if HOOK is not None else None
)
if PI_DISPATCH is not None and not PI_DISPATCH.is_file():
    PI_DISPATCH = None


def setUpModule() -> None:
    if HOOK is None:
        raise unittest.SkipTest(
            "require-agent-model.sh not found in the staged .claude/hooks or ~/.claude/hooks"
        )


REASON = (
    "Agent call has no model.  Run "
    "~/.agents/skills/model-selection/scripts/score.py --pick --band <band> "
    "and pass its model_param as model and its effort as effort."
)
EFFORT_REASON = (
    "Agent call has no effort.  Run "
    "~/.agents/skills/model-selection/scripts/score.py --pick --band <band> "
    "and pass its model_param as model and its effort as effort."
)


MYTHOS_REASON = (
    "Mythos-band dispatch (fable, mythos, or astra) is frozen.  Cite an "
    "existing .pact ruling path under ~/.local/state/agents/ that authorizes "
    "mythos for this work, or take a model from score.py --pick in a lower "
    "band."
)
MALFORMED_REASON = (
    "Agent call input is malformed or unreadable (no jq or python3), so the "
    "model check fails closed."
)
RULING = (
    '<org:ruling><org:decision>Restart brand-executive on Fable at '
    'xhigh.</org:decision></org:ruling>\n'
)
FREEZE = (
    '<org:ruling><org:decision>Freeze every mythos-band dispatch (fable) '
    'that no ruling authorizes.</org:decision></org:ruling>\n'
)


def _payload(tool: str = "Agent", **tool_input: str) -> str:
    return json.dumps({"tool_name": tool, "tool_input": tool_input})


def _find_tool(tool: str) -> str | None:
    """Return the real binary for a tool.

    A version-manager shim for python3 fails when it runs from a symlink
    in a bare PATH, so python3 resolves to the running interpreter.
    """
    if tool == "python3":
        real = os.path.realpath(sys.executable)
        if os.path.basename(real).startswith("python"):
            return real
    return shutil.which(tool)


def _bin_dir(root: Path, tools: Sequence[str]) -> Path:
    bin_dir = root / "bin"
    bin_dir.mkdir()
    for tool in tools:
        found = _find_tool(tool)
        if found is None:
            raise unittest.SkipTest(f"{tool} is not installed")
        (bin_dir / tool).symlink_to(found)
    return bin_dir


class _HookCases(unittest.TestCase):
    """Shared behavior cases; subclasses set `tools` to pick a backend.

    The base class has no backend, so its own run is skipped.
    """

    tools: ClassVar[tuple[str, ...] | None] = None

    def setUp(self) -> None:
        if self.tools is None:
            raise unittest.SkipTest("abstract base; run by the backend subclasses")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(_bin_dir(Path(tmp.name), self.tools))
        self.home = Path(tmp.name) / "home"
        self.agents = self.home / ".local" / "state" / "agents"
        self.agents.mkdir(parents=True)
        (self.agents / "ruled.pact").write_text(RULING)
        (self.agents / "freeze.pact").write_text(FREEZE)
        (self.agents / "plain.pact").write_text("<org:decision>x</org:decision>")

    def run_hook(self, payload: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["/bin/sh", str(HOOK)],
            input=payload,
            capture_output=True,
            text=True,
            env={"PATH": self.path, "HOME": str(self.home)},
            check=False,
        )

    def assert_allowed(self, proc: subprocess.CompletedProcess[str]) -> None:
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "")

    def assert_denied(
        self, proc: subprocess.CompletedProcess[str], reason: str = REASON
    ) -> None:
        self.assertEqual(proc.returncode, 0, proc.stderr)
        spec = json.loads(proc.stdout)["hookSpecificOutput"]
        self.assertEqual(spec["hookEventName"], "PreToolUse")
        self.assertEqual(spec["permissionDecision"], "deny")
        self.assertEqual(spec["permissionDecisionReason"], reason)

    def assert_malformed(self, proc: subprocess.CompletedProcess[str]) -> None:
        self.assert_denied(proc, MALFORMED_REASON)
        self.assertIn("malformed", proc.stderr)

    def test_model_present_allows(self) -> None:
        proc = self.run_hook(
            _payload(
                model="sonnet",
                effort="medium",
                subagent_type="general-purpose",
                prompt="x",
            )
        )
        self.assert_allowed(proc)

    def test_effort_missing_denies_naming_the_rule(self) -> None:
        proc = self.run_hook(_payload(model="sonnet", prompt="x"))
        self.assert_denied(proc, EFFORT_REASON)

    def test_blank_effort_denies(self) -> None:
        proc = self.run_hook(_payload(model="sonnet", effort=" \t", prompt="x"))
        self.assert_denied(proc, EFFORT_REASON)

    def test_non_string_effort_denies(self) -> None:
        payload = json.dumps(
            {"tool_name": "Agent", "tool_input": {"model": "opus", "effort": 3}}
        )
        self.assert_denied(self.run_hook(payload), EFFORT_REASON)

    def test_model_missing_denies(self) -> None:
        self.assert_denied(self.run_hook(_payload(prompt="x")))

    def test_model_empty_denies(self) -> None:
        self.assert_denied(self.run_hook(_payload(model="", prompt="x")))

    def test_fork_without_model_allows(self) -> None:
        self.assert_allowed(self.run_hook(_payload(subagent_type="fork", prompt="x")))

    def test_non_agent_tool_allows(self) -> None:
        self.assert_allowed(self.run_hook(_payload(tool="Bash", command="ls")))

    def test_malformed_json_denies(self) -> None:
        self.assert_malformed(self.run_hook("{not json"))

    def test_whitespace_only_model_denies(self) -> None:
        self.assert_denied(self.run_hook(_payload(model=" \t\n\r ", prompt="x")))

    def test_non_string_model_denies(self) -> None:
        payload = json.dumps({"tool_name": "Agent", "tool_input": {"model": 5}})
        self.assert_denied(self.run_hook(payload))

    def test_padded_model_allows(self) -> None:
        proc = self.run_hook(_payload(model=" sonnet ", effort="high", prompt="x"))
        self.assert_allowed(proc)

    def test_concatenated_objects_allow_with_warning(self) -> None:
        payload = _payload(model="sonnet") + _payload(model="sonnet")
        self.assert_malformed(self.run_hook(payload))

    def test_empty_input_denies(self) -> None:
        self.assert_malformed(self.run_hook(""))

    def test_top_level_array_denies(self) -> None:
        self.assert_malformed(self.run_hook("[]"))

    def test_string_tool_input_denies(self) -> None:
        payload = json.dumps({"tool_name": "Agent", "tool_input": "str"})
        self.assert_malformed(self.run_hook(payload))

    def test_missing_tool_input_denies(self) -> None:
        self.assert_malformed(self.run_hook(json.dumps({"tool_name": "Agent"})))

    def mythos(self, prompt: str, model: str = "fable") -> str:
        return _payload(model=model, effort="xhigh", prompt=prompt)

    def test_unruled_fable_denies(self) -> None:
        self.assert_denied(self.run_hook(self.mythos("review PR")), MYTHOS_REASON)

    def test_ruled_fable_allows(self) -> None:
        cite = f"Authorized by {self.agents}/ruled.pact"
        self.assert_allowed(self.run_hook(self.mythos(cite)))

    def test_ruled_fable_with_tilde_path_allows(self) -> None:
        cite = "Authorized by ~/.local/state/agents/ruled.pact."
        self.assert_allowed(self.run_hook(self.mythos(cite)))

    def test_missing_ruling_file_denies(self) -> None:
        cite = f"Authorized by {self.agents}/absent.pact"
        self.assert_denied(self.run_hook(self.mythos(cite)), MYTHOS_REASON)

    def test_freeze_ruling_authorizes_nothing(self) -> None:
        cite = f"see {self.agents}/freeze.pact"
        self.assert_denied(self.run_hook(self.mythos(cite)), MYTHOS_REASON)

    def test_ruling_that_omits_mythos_denies(self) -> None:
        cite = f"see {self.agents}/plain.pact"
        self.assert_denied(self.run_hook(self.mythos(cite)), MYTHOS_REASON)

    def test_ruling_outside_state_dir_denies(self) -> None:
        other = self.home / "elsewhere.pact"
        other.write_text(RULING)
        self.assert_denied(self.run_hook(self.mythos(f"see {other}")), MYTHOS_REASON)

    def test_astra_model_needs_a_ruling(self) -> None:
        proc = self.run_hook(self.mythos("x", model="openai/gpt-6.2-astra"))
        self.assert_denied(proc, MYTHOS_REASON)

    def test_fork_of_mythos_parent_allows(self) -> None:
        self.assert_allowed(self.run_hook(_payload(subagent_type="fork", prompt="x")))

    def test_string_tool_input_on_other_tool_denies(self) -> None:
        payload = json.dumps({"tool_name": "Bash", "tool_input": "ls"})
        self.assert_malformed(self.run_hook(payload))


class JqBackend(_HookCases):
    tools = ("jq", "cat")


class PythonBackend(_HookCases):
    tools = ("python3", "cat")


class NoBackend(unittest.TestCase):
    def test_no_jq_or_python_denies(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = str(_bin_dir(Path(tmp.name), []))
        proc = subprocess.run(
            ["/bin/sh", str(HOOK)],
            input=_payload(model="sonnet", effort="high", prompt="x"),
            capture_output=True,
            text=True,
            env={"PATH": path},
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        spec = json.loads(proc.stdout)["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], "deny")
        self.assertEqual(spec["permissionDecisionReason"], MALFORMED_REASON)
        self.assertIn("warn", proc.stderr.lower())


class PiDispatch(unittest.TestCase):
    """pi-dispatch requires --model and --thinking and applies the gate."""

    def setUp(self) -> None:
        if PI_DISPATCH is None:
            raise unittest.SkipTest("pi-dispatch not found next to the staged hooks")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.agents = root / "home" / ".local" / "state" / "agents"
        self.agents.mkdir(parents=True)
        (self.agents / "ruled.pact").write_text(RULING)
        self.fake_pi = root / "pi"
        self.fake_pi.write_text("#!/bin/sh\nprintf 'ran %s\\n' \"$*\"\n")
        self.fake_pi.chmod(0o755)
        self.env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(root / "home"),
            "PI_DISPATCH_PI": str(self.fake_pi),
            "PI_DISPATCH_GATE": str(HOOK),
        }

    def run_pi(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["/bin/sh", str(PI_DISPATCH), *args],
            capture_output=True,
            text=True,
            env=self.env,
            check=False,
        )

    def test_both_flags_run_pi(self) -> None:
        proc = self.run_pi("--model", "z-ai/glm-5.3", "--thinking", "low", "-p", "hi")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("ran --model z-ai/glm-5.3 --thinking low -p hi", proc.stdout)

    def test_equals_form_runs_pi(self) -> None:
        proc = self.run_pi("--model=z-ai/glm-5.3", "--thinking=low")
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_missing_thinking_fails(self) -> None:
        proc = self.run_pi("--model", "z-ai/glm-5.3")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--thinking", proc.stderr)

    def test_missing_model_fails(self) -> None:
        proc = self.run_pi("--thinking", "low")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--model", proc.stderr)

    def test_unruled_mythos_fails(self) -> None:
        proc = self.run_pi("--model", "openai/gpt-6.2-astra", "--thinking", "low")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("frozen", proc.stderr)
        self.assertNotIn("ran", proc.stdout)

    def test_ruled_mythos_runs(self) -> None:
        proc = self.run_pi(
            "--model",
            "openai/gpt-6.2-astra",
            "--thinking",
            "low",
            "-p",
            f"ruling {self.agents}/ruled.pact",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_missing_gate_fails_closed(self) -> None:
        self.env["PI_DISPATCH_GATE"] = str(self.agents / "no-such-gate")
        proc = self.run_pi("--model", "z-ai/glm-5.3", "--thinking", "low")
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
