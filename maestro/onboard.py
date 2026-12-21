"""First-run experience: ``maestro run``, ``maestro demo``, ``maestro quickstart``.

The durable-execution engine underneath is deliberately strict -- a delegation
needs a reachable daemon, a registered agent, and a routing choice. These
helpers remove the *first-run* friction without weakening that strictness:

* :func:`ensure_daemon` starts the background daemon once, instead of
  dead-ending with "no daemon reachable" on the very first command.
* :func:`pick_agent` prefers an agent that is actually installed, and
  refuses to silently guess (the old ``delegate`` default was always
  ``codex``, even when Codex was not installed).
* :func:`run_demo` proves the whole loop -- implement, verify, fix bounce,
  durable receipt -- with deterministic fake agents in an isolated state
  directory, so anyone can see it work with no agent CLI and no network.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

from . import VERSION
from .agents import GENERIC_KIND, AgentRegistry, AgentSpec
from .core import Maestro

MAX_TITLE_CHARS = 72


def derive_title(prompt: str) -> str:
    """A task title from a free-form request: its first line, shortened."""
    first = " ".join((prompt or "").strip().splitlines()[0].split()) if (prompt or "").strip() else ""
    if not first:
        return "Untitled task"
    if len(first) <= MAX_TITLE_CHARS:
        return first
    return first[: MAX_TITLE_CHARS - 3].rstrip() + "..."


def pick_agent(registry: AgentRegistry) -> str | None:
    """The agent ``maestro run`` should use when the user gave no --target.

    Prefers a registered agent that is actually available (its binary is
    installed or its URL answers); falls back to any registered agent; returns
    None when nothing is registered, so the caller can say so instead of
    delegating to an agent that does not exist.
    """
    try:
        specs = registry.list()
    except Exception:
        return None
    first_registered: str | None = None
    for spec in specs:
        if first_registered is None:
            first_registered = spec.name
        try:
            status = registry.status(spec.name)
        except Exception:
            continue
        if status.get("found") or status.get("reachable"):
            return spec.name
    return first_registered


def ensure_daemon(
    *,
    start: Callable[..., Any] | None = None,
    endpoint: Callable[[], tuple[str, str | None]] | None = None,
) -> tuple[str, str | None]:
    """Return ``(url, token)`` for a reachable daemon, starting one if needed.

    When ``MAESTRO_DAEMON_URL`` points at an explicit (possibly remote)
    daemon, a failure there is an error, not a reason to start a local one.
    """
    from . import daemonctl

    if endpoint is None:
        from .cli import _daemon_endpoint

        endpoint = _daemon_endpoint
    if start is None:
        start = daemonctl.start
    try:
        return endpoint()  # type: ignore[operator]
    except ValueError:
        if os.environ.get("MAESTRO_DAEMON_URL", "").strip():
            raise
        try:
            start()
        except Exception as exc:
            raise ValueError(
                f"could not start the Maestro daemon: {exc}. "
                "Run 'maestro daemon start' to see why, or 'maestro doctor --fix'."
            ) from exc
        return endpoint()  # type: ignore[operator]


def friendly_help_text() -> str:
    """What a bare ``maestro`` (or ``maestro help``) prints: the shortest
    path to a working Maestro, not a wall of subcommands."""
    return f"""Maestro {VERSION} — durable execution for coding agents.

Get going in 30 seconds:

  maestro demo                       see it work end-to-end (no agent, no network)
  maestro quickstart                 start the daemon, find your agents, set up the skill
  maestro run "Add a health-check endpoint"   hand one task to your best installed agent

Everyday commands:

  maestro run "..." [--target codex | --mode demo] [--no-wait]
  maestro delegate --title ... --request ...   full handoff control
  maestro list                        tasks in this workspace
  maestro task status <number>        one task (e.g. `maestro task 1`)
  maestro dashboard                   live terminal dashboard
  maestro open                        open the web console in your browser
  maestro doctor                      is everything healthy? (add --fix to repair)

Full reference: maestro --help, or docs/usage/reference/cli.md
"""


# ---------------------------------------------------------------------- demo

_IMPL_SCRIPT = '''import json, sys
if "--version" in sys.argv:
    print("demo-impl 0.1 (deterministic fake)")
    sys.exit(0)
print("implementing the change...")
with open("README.md", "a", encoding="utf-8") as fh:
    fh.write("- health-check endpoint\\n")
print(json.dumps({"cost_usd": 0.15}))
'''

_VERIFY_SCRIPT = '''import pathlib, sys
if "--version" in sys.argv:
    print("demo-verify 0.1 (deterministic gate)")
    sys.exit(0)
_counter = pathlib.Path({counter!r})
_n = int(_counter.read_text(encoding="utf-8").strip() or "0") + 1 if _counter.exists() else 1
_counter.write_text(str(_n), encoding="utf-8")
if _n == 1:
    print("reviewing the diff and test evidence...")
    print("VERDICT: FAIL")
    print("- flaky assertion in tests/api/test_health.py")
else:
    print("re-reviewing after the fix...")
    print("VERDICT: PASS")
'''


def _git(args: list[str], cwd: Path) -> None:
    result = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        raise ValueError(f"git {' '.join(args)} failed: {(result.stderr or result.stdout).strip()}")


def run_demo(keep: bool = False) -> int:
    """Run the flagship loop once, offline, in an isolated state directory.

    Registers two deterministic fake agents (an implementer and a verifier
    that fails its first pass, forcing one fix bounce), delegates a work-mode
    task, and prints its durable receipt. The user's own ``~/.maestro`` state
    is never touched; the daemon started here is stopped again, and the
    temporary directory is removed unless ``keep`` is set.
    """
    if shutil.which("git") is None:
        raise ValueError("maestro demo needs git on PATH (task branches and verification need it)")
    from . import daemonctl
    from .cli import _cmd_delegate
    from .receipt import build_receipt, format_receipt

    work = Path(tempfile.mkdtemp(prefix="maestro-demo-"))
    state_dir = work / "state"
    ws = work / "ws"
    saved_env = {key: os.environ.get(key) for key in ("MAESTRO_HOME", "MAESTRO_DAEMON_URL", "MAESTRO_DAEMON_TOKEN")}
    try:
        state_dir.mkdir(parents=True)
        ws.mkdir(parents=True)
        os.environ["MAESTRO_HOME"] = str(state_dir)
        os.environ.pop("MAESTRO_DAEMON_URL", None)
        os.environ.pop("MAESTRO_DAEMON_TOKEN", None)

        print("=== Maestro demo: no real agent, no network ===")
        print(f"workspace: {ws}   (isolated state: {state_dir})")
        _git(["init", "-q"], ws)
        _git(["config", "user.email", "demo@local"], ws)
        _git(["config", "user.name", "Demo"], ws)
        (ws / "README.md").write_text("# demo repo\n", encoding="utf-8")
        _git(["add", "."], ws)
        _git(["commit", "-qm", "initial"], ws)

        impl = work / "demo-impl.py"
        impl.write_text(_IMPL_SCRIPT, encoding="utf-8")
        verify = work / "demo-verify.py"
        verify.write_text(_VERIFY_SCRIPT.format(counter=str(work / "verify-count")), encoding="utf-8")
        registry = AgentRegistry(state_dir)
        registry.save(AgentSpec(name="demo-impl", kind=GENERIC_KIND, display_name="Demo implementer",
                                command=f"{sys.executable} {impl} {{prompt}}", input_mode="arg", output_format="jsonl"))
        registry.save(AgentSpec(name="demo-verify", kind=GENERIC_KIND, display_name="Demo verifier",
                                command=f"{sys.executable} {verify} {{prompt}}", input_mode="arg", output_format="text"))
        (state_dir / "config.toml").write_text(
            '[modes.demo]\nimplementer = "demo-impl"\nverifier = "demo-verify"\nfixer = "demo-impl"\nmax_bounces = 1\n',
            encoding="utf-8",
        )
        print("fake agents registered: demo-impl (implement+fix), demo-verify (gate fails once, then passes)")

        print("starting an isolated daemon...")
        daemonctl.start(state_dir=state_dir, port=0)
        before = {str(t.get("task_id")) for t in Maestro(ws).list_tasks()}
        delegate_args = argparse.Namespace(
            file=None, title="Add a health-check endpoint",
            request="Implement the change described in the handoff.",
            target=None, mode="demo", fallback=[], branch=None,
            agent_may_commit=False, design_file=None, context=[],
            context_file=[], skill=[], no_wait=False, workspace=str(ws),
        )
        code = _cmd_delegate(delegate_args)
        if code != 0:
            print(f"demo delegation ended with exit code {code}", file=sys.stderr)
            return code
        maestro = Maestro(ws)
        try:
            new_ids = [str(t.get("task_id")) for t in maestro.list_tasks() if str(t.get("task_id")) not in before]
            if not new_ids:
                print("demo ran but no new task was recorded", file=sys.stderr)
                return 1
            print("\n=== Execution receipt (survives daemon restarts) ===")
            print(format_receipt(build_receipt(new_ids[-1], maestro)))
        finally:
            maestro.close()
        return 0
    finally:
        try:
            daemonctl.stop(state_dir=state_dir)
        except Exception:
            pass
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        if keep:
            print(f"\nkept demo workspace: {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)
