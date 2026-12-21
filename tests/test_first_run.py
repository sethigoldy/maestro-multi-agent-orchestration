"""First-run experience: ``run`` / ``demo`` / ``quickstart`` / ``open``,
``doctor --fix``, and the Windows-portability helpers behind them.

Cross-platform by design: platform branches are exercised by patching
``os.name`` rather than by skipping, and the only test that starts a real
daemon is the ``maestro demo`` end-to-end run (needs git on PATH).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import types
from pathlib import Path

import pytest

from maestro import cli, daemonctl, doctor as doctor_mod, onboard
from maestro.adapters import base as adapter_base
from maestro.adapters.base import _group_alive, _signal_group, _spawn_kwargs, _split_template
from maestro.agents import AgentSpec
from maestro.doctor import apply_fixes


def _spec(name: str) -> AgentSpec:
    return AgentSpec(name=name, kind="generic", display_name=name, command="echo hi")


def _run_args(**overrides) -> argparse.Namespace:
    args = argparse.Namespace(
        prompt=["Add", "a", "health-check", "endpoint"], title=None, target=None,
        mode=None, fallback=[], no_wait=False, no_start_daemon=False,
        workspace=None, project=None,
    )
    for key, value in overrides.items():
        setattr(args, key, value)
    return args


# --------------------------------------------------------------- derive_title

@pytest.mark.parametrize("prompt,expected", [
    ("", "Untitled task"),
    ("   \n  ", "Untitled task"),
    ("Add a health-check endpoint", "Add a health-check endpoint"),
    ("  Fix   the   bug  \nsecond line", "Fix the bug"),
    ("x" * 72, "x" * 72),
])
def test_derive_title(prompt, expected):
    assert onboard.derive_title(prompt) == expected


def test_derive_title_truncates_long_first_line():
    result = onboard.derive_title("word " * 30)
    assert len(result) <= onboard.MAX_TITLE_CHARS
    assert result.endswith("...")
    assert "  " not in result


# ---------------------------------------------------------------- pick_agent

class _FakeRegistry:
    def __init__(self, specs, statuses, list_raises=False):
        self._specs = specs
        self._statuses = statuses
        self._list_raises = list_raises

    def list(self):
        if self._list_raises:
            raise RuntimeError("registry unreadable")
        return self._specs

    def status(self, name):
        value = self._statuses[name]
        if isinstance(value, Exception):
            raise value
        return value


def test_pick_agent_prefers_available():
    reg = _FakeRegistry([_spec("a"), _spec("b")], {"a": {"found": False}, "b": {"reachable": True}})
    assert onboard.pick_agent(reg) == "b"


def test_pick_agent_falls_back_to_first_registered():
    reg = _FakeRegistry([_spec("a"), _spec("b")], {"a": {}, "b": {"found": False}})
    assert onboard.pick_agent(reg) == "a"


def test_pick_agent_skips_status_errors():
    reg = _FakeRegistry([_spec("a"), _spec("b")], {"a": RuntimeError("boom"), "b": {"found": True}})
    assert onboard.pick_agent(reg) == "b"


def test_pick_agent_none_when_empty_or_unreadable():
    assert onboard.pick_agent(_FakeRegistry([], {})) is None
    assert onboard.pick_agent(_FakeRegistry([_spec("a")], {}, list_raises=True)) is None


# -------------------------------------------------------------- ensure_daemon

def test_ensure_daemon_returns_reachable_endpoint_without_starting():
    calls = []
    url, token = onboard.ensure_daemon(
        start=lambda: calls.append("start"), endpoint=lambda: ("http://127.0.0.1:1", None))
    assert (url, token) == ("http://127.0.0.1:1", None)
    assert calls == []


def test_ensure_daemon_refuses_to_start_over_explicit_remote(monkeypatch):
    monkeypatch.setenv("MAESTRO_DAEMON_URL", "http://remote.example:9")

    def endpoint():
        raise ValueError("no daemon reachable")

    with pytest.raises(ValueError, match="no daemon reachable"):
        onboard.ensure_daemon(start=lambda: pytest.fail("must not start"), endpoint=endpoint)


def test_ensure_daemon_starts_then_retries(monkeypatch):
    monkeypatch.delenv("MAESTRO_DAEMON_URL", raising=False)
    attempts = {"n": 0}

    def endpoint():
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise ValueError("no daemon reachable")
        return ("http://127.0.0.1:9", "tok")

    assert onboard.ensure_daemon(start=lambda: None, endpoint=endpoint) == ("http://127.0.0.1:9", "tok")


def test_ensure_daemon_reports_start_failure(monkeypatch):
    monkeypatch.delenv("MAESTRO_DAEMON_URL", raising=False)

    def endpoint():
        raise ValueError("no daemon reachable")

    def start():
        raise RuntimeError("spawn failed")

    with pytest.raises(ValueError, match="could not start the Maestro daemon"):
        onboard.ensure_daemon(start=start, endpoint=endpoint)


def test_ensure_daemon_default_endpoint_and_start(monkeypatch):
    # Neither callable supplied: the defaults resolve to cli._daemon_endpoint
    # and daemonctl.start, both patched here so no real daemon is spawned.
    attempts = {"n": 0}

    def endpoint():
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise ValueError("no daemon reachable")
        return ("http://127.0.0.1:9", None)

    monkeypatch.setattr(cli, "_daemon_endpoint", endpoint)
    monkeypatch.setattr("maestro.daemonctl.start", lambda *a, **k: None)
    monkeypatch.delenv("MAESTRO_DAEMON_URL", raising=False)
    assert onboard.ensure_daemon() == ("http://127.0.0.1:9", None)
    assert attempts["n"] == 2


# -------------------------------------------------------- friendly help text

def test_friendly_help_text_leads_with_demo_and_run():
    text = onboard.friendly_help_text()
    assert "maestro demo" in text
    assert "maestro quickstart" in text
    assert 'maestro run "Add a health-check endpoint"' in text
    assert "--help" in text


# --------------------------------------------------------------------- _cmd_run

def test_cmd_run_empty_prompt_is_usage_error():
    with pytest.raises(ValueError, match="usage: maestro run"):
        cli._cmd_run(_run_args(prompt=[]))
    with pytest.raises(ValueError, match="usage: maestro run"):
        cli._cmd_run(_run_args(prompt=["   "]))


def test_cmd_run_starts_daemon_and_picks_installed_agent(monkeypatch, tmp_path):
    monkeypatch.setenv("MAESTRO_HOME", str(tmp_path))
    seen = {}
    def fake_ensure():
        seen["started"] = True
        return ("http://x", None)

    monkeypatch.setattr(onboard, "ensure_daemon", fake_ensure)
    monkeypatch.setattr(onboard, "pick_agent", lambda registry: "claude")

    def fake_delegate(args):
        seen["delegate"] = args
        return 0

    monkeypatch.setattr(cli, "_cmd_delegate", fake_delegate)
    assert cli._cmd_run(_run_args()) == 0
    assert seen["started"] is True
    assert seen["delegate"].target == "claude"
    assert seen["delegate"].title == "Add a health-check endpoint"
    assert seen["delegate"].request == "Add a health-check endpoint"
    assert seen["delegate"].no_wait is False


def test_cmd_run_no_start_daemon_and_explicit_title(monkeypatch):
    monkeypatch.setattr(onboard, "ensure_daemon", lambda: pytest.fail("must not start"))
    monkeypatch.setattr(onboard, "pick_agent", lambda registry: pytest.fail("must not pick"))
    captured = {}

    def fake_delegate(args):
        captured["args"] = args
        return 7

    monkeypatch.setattr(cli, "_cmd_delegate", fake_delegate)
    assert cli._cmd_run(_run_args(target="codex", title="My title", no_start_daemon=True, no_wait=True)) == 7
    assert captured["args"].title == "My title"
    assert captured["args"].target == "codex"
    assert captured["args"].no_wait is True


def test_cmd_run_mode_skips_agent_picking(monkeypatch):
    monkeypatch.setattr(onboard, "ensure_daemon", lambda: ("http://x", None))
    monkeypatch.setattr(onboard, "pick_agent", lambda registry: pytest.fail("mode given: must not pick"))
    monkeypatch.setattr(cli, "_cmd_delegate", lambda args: 0)
    assert cli._cmd_run(_run_args(mode="review")) == 0


def test_cmd_run_no_agent_registered_is_friendly_error(monkeypatch):
    monkeypatch.setattr(onboard, "ensure_daemon", lambda: ("http://x", None))
    monkeypatch.setattr(onboard, "pick_agent", lambda registry: None)
    with pytest.raises(ValueError, match="no agent is registered yet"):
        cli._cmd_run(_run_args())


# ----------------------------------------------------------------- _cmd_quickstart

def _qs_args(**overrides) -> argparse.Namespace:
    args = argparse.Namespace(skip_skill=False, workspace=None, project=None)
    for key, value in overrides.items():
        setattr(args, key, value)
    return args


def _patch_quickstart(monkeypatch, report, ensure=None, registered=None):
    monkeypatch.setattr(doctor_mod, "run_doctor", lambda workspace=None: report)
    monkeypatch.setattr(onboard, "ensure_daemon", ensure or (lambda: ("http://127.0.0.1:9", None)))

    class FakeRegistry:
        def __init__(self, *a, **k):
            pass

        def register_discovered(self):
            return registered if registered is not None else []

    monkeypatch.setattr(cli, "AgentRegistry", FakeRegistry)


def test_quickstart_stops_on_blocking_problems(monkeypatch, capsys):
    _patch_quickstart(monkeypatch, {"ok": False, "problems": ["state dir is not writable"]})
    assert cli._cmd_quickstart(_qs_args()) == 1
    assert "quickstart stopped" in capsys.readouterr().out


def test_quickstart_reports_daemon_start_failure(monkeypatch, capsys):
    def ensure():
        raise ValueError("could not start the Maestro daemon: boom")

    _patch_quickstart(monkeypatch, {"ok": True, "problems": [], "agents": []}, ensure=ensure)
    assert cli._cmd_quickstart(_qs_args()) == 1
    assert "could not start" in capsys.readouterr().err


def test_quickstart_happy_path_skips_skill(monkeypatch, capsys):
    _patch_quickstart(
        monkeypatch,
        {"ok": True, "problems": [], "agents": [{"found": True}]},
        registered=[{"action": "registered", "name": "codex"}],
    )
    assert cli._cmd_quickstart(_qs_args(skip_skill=True)) == 0
    out = capsys.readouterr().out
    assert "Maestro is ready." in out
    assert "agents: codex" in out
    assert "skill:  skipped (--skip-skill)" in out


def test_quickstart_installs_skill_for_detected_agents(monkeypatch, capsys):
    _patch_quickstart(monkeypatch, {"ok": True, "problems": [], "agents": []})

    class Result:
        def __init__(self, ok, action):
            self.ok, self.action, self.display_name = ok, action, "Claude Code"

    class FakeSkills:
        def install(self):
            return [Result(True, "installed"), Result(True, "not-detected")]

    monkeypatch.setattr("maestro.integrations.SkillManager", FakeSkills)
    assert cli._cmd_quickstart(_qs_args()) == 0
    assert "installed for 1 agent(s)" in capsys.readouterr().out


def test_quickstart_skill_failure_never_blocks(monkeypatch, capsys):
    _patch_quickstart(monkeypatch, {"ok": True, "problems": [], "agents": []})

    class FakeSkills:
        def install(self):
            raise RuntimeError("no home dir")

    monkeypatch.setattr("maestro.integrations.SkillManager", FakeSkills)
    assert cli._cmd_quickstart(_qs_args()) == 0
    assert "skill:  skipped (no home dir)" in capsys.readouterr().out


def test_quickstart_skill_no_detected_agents(monkeypatch, capsys):
    _patch_quickstart(monkeypatch, {"ok": True, "problems": [], "agents": []})

    class FakeSkills:
        def install(self):
            return []

    monkeypatch.setattr("maestro.integrations.SkillManager", FakeSkills)
    assert cli._cmd_quickstart(_qs_args()) == 0
    assert "no detected agent to install for" in capsys.readouterr().out


# ---------------------------------------------------------------------- _cmd_open

def test_cmd_open_no_browser_prints_url(monkeypatch, capsys):
    monkeypatch.setattr(onboard, "ensure_daemon", lambda: ("http://127.0.0.1:9", None))
    monkeypatch.setattr("webbrowser.open", lambda url: pytest.fail("must not open"))
    assert cli._cmd_open(argparse.Namespace(no_browser=True)) == 0
    assert capsys.readouterr().out.strip() == "http://127.0.0.1:9"


def test_cmd_open_launches_browser(monkeypatch):
    monkeypatch.setattr(onboard, "ensure_daemon", lambda: ("http://127.0.0.1:9", None))
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url))
    assert cli._cmd_open(argparse.Namespace(no_browser=False)) == 0
    assert opened == ["http://127.0.0.1:9"]


def test_cmd_open_daemon_failure_returns_1(monkeypatch, capsys):
    def ensure():
        raise ValueError("could not start")

    monkeypatch.setattr(onboard, "ensure_daemon", ensure)
    assert cli._cmd_open(argparse.Namespace(no_browser=False)) == 1
    assert "could not start" in capsys.readouterr().err


# -------------------------------------------------------------------- _cmd_doctor

def _doctor_args(**overrides) -> argparse.Namespace:
    args = argparse.Namespace(workspace=None, project=None, fix=False, as_json=False)
    for key, value in overrides.items():
        setattr(args, key, value)
    return args


def test_cmd_doctor_fix_applies_and_rereports(monkeypatch, capsys):
    reports = iter([{"ok": False}, {"ok": True}])
    monkeypatch.setattr(doctor_mod, "run_doctor", lambda workspace=None: next(reports))
    monkeypatch.setattr(doctor_mod, "apply_fixes", lambda report: ["started the daemon at http://x"])
    assert cli._cmd_doctor(_doctor_args(fix=True)) == 0
    out = capsys.readouterr().out
    assert "Doctor --fix:" in out
    assert "started the daemon at http://x" in out


def test_cmd_doctor_fix_json_and_nothing_to_fix(monkeypatch, capsys):
    monkeypatch.setattr(doctor_mod, "run_doctor", lambda workspace=None: {"ok": False})
    monkeypatch.setattr(doctor_mod, "apply_fixes", lambda report: [])
    assert cli._cmd_doctor(_doctor_args(fix=True, as_json=True)) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["fixes"] == []
    assert data["report"]["ok"] is False


def test_cmd_doctor_plain_text_and_json(monkeypatch, capsys):
    monkeypatch.setattr(doctor_mod, "run_doctor", lambda workspace=None: {"ok": True, "maestro": {"version": "0.0.0"}})
    assert cli._cmd_doctor(_doctor_args()) == 0
    assert "Maestro doctor" in capsys.readouterr().out
    assert cli._cmd_doctor(_doctor_args(as_json=True)) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True


# --------------------------------------------------------------- doctor.apply_fixes

class _FakeDaemonCtl:
    def __init__(self, info=None, raises=None):
        self.info, self.raises = info, raises

    def start(self, **kwargs):
        if self.raises:
            raise self.raises
        return self.info


def _patch_apply_fixes(monkeypatch, daemonctl_fake, entries, registry_raises=None):
    monkeypatch.setattr("maestro.daemonctl.start", daemonctl_fake.start)

    class FakeRegistry:
        def __init__(self, *a, **k):
            pass

        def register_discovered(self):
            if registry_raises:
                raise registry_raises
            return entries

    monkeypatch.setattr("maestro.agents.AgentRegistry", FakeRegistry)
    monkeypatch.setattr("maestro.core.maestro_user_dir", lambda: Path.cwd())


def test_apply_fixes_starts_daemon_and_registers(monkeypatch):
    info = types.SimpleNamespace(url="http://127.0.0.1:9")
    _patch_apply_fixes(monkeypatch, _FakeDaemonCtl(info=info), [{"action": "registered", "name": "codex"}])
    actions = apply_fixes({"daemon": {"reachable": False}, "agents": []})
    assert actions == ["started the daemon at http://127.0.0.1:9", "registered discovered agents: codex"]


def test_apply_fixes_skips_start_when_reachable(monkeypatch):
    _patch_apply_fixes(monkeypatch, _FakeDaemonCtl(raises=AssertionError("must not start")), [{"action": "already-registered", "name": "codex"}])
    actions = apply_fixes({"daemon": {"reachable": True}, "agents": [{"found": True}]})
    assert actions == []


def test_apply_fixes_reports_start_failure(monkeypatch):
    _patch_apply_fixes(monkeypatch, _FakeDaemonCtl(raises=RuntimeError("spawn failed")), [])
    actions = apply_fixes({"daemon": {}, "agents": [{"found": True}]})
    assert actions == ["could not start the daemon: spawn failed"]


def test_apply_fixes_no_agent_clis_hint(monkeypatch):
    _patch_apply_fixes(monkeypatch, _FakeDaemonCtl(info=types.SimpleNamespace(url=None)), [{"action": "not-found"}])
    actions = apply_fixes({"daemon": {"reachable": False}, "agents": [{"found": False}]})
    assert actions[0] == "started the daemon"
    assert "no agent CLIs found on PATH" in actions[1]


def test_apply_fixes_registration_failure_is_reported(monkeypatch):
    _patch_apply_fixes(monkeypatch, _FakeDaemonCtl(info=types.SimpleNamespace(url="http://x")), [], registry_raises=RuntimeError("registry busy"))
    actions = apply_fixes({"daemon": {"reachable": False}, "agents": []})
    assert actions[1] == "could not register discovered agents: registry busy"


# ------------------------------------------------------------ Windows portability

def test_split_template_preserves_windows_paths(monkeypatch):
    monkeypatch.setattr(os, "name", "nt")
    assert _split_template(r'"C:\Users\x\tool.exe" --flag') == [r"C:\Users\x\tool.exe", "--flag"]
    assert _split_template(r"C:\Users\x\tool.exe {prompt}") == [r"C:\Users\x\tool.exe", "{prompt}"]


def test_split_template_posix(monkeypatch):
    monkeypatch.setattr(os, "name", "posix")
    assert _split_template("my tool --flag") == ["my", "tool", "--flag"]


def test_spawn_kwargs_per_platform(monkeypatch):
    monkeypatch.setattr(os, "name", "nt")
    kwargs = _spawn_kwargs()
    assert list(kwargs) == ["creationflags"]
    assert kwargs["creationflags"] == getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    monkeypatch.setattr(os, "name", "posix")
    assert _spawn_kwargs() == {"start_new_session": True}


def test_detached_kwargs_per_platform(monkeypatch):
    monkeypatch.setattr(os, "name", "nt")
    assert list(daemonctl._detached_kwargs()) == ["creationflags"]
    monkeypatch.setattr(os, "name", "posix")
    assert daemonctl._detached_kwargs() == {"start_new_session": True}


def test_group_alive_windows_uses_poll(monkeypatch):
    monkeypatch.setattr(os, "name", "nt")
    assert _group_alive(types.SimpleNamespace(poll=lambda: None)) is True
    assert _group_alive(types.SimpleNamespace(poll=lambda: 1)) is False


def test_group_alive_posix(monkeypatch):
    monkeypatch.setattr(os, "name", "posix")
    assert _group_alive(types.SimpleNamespace(_maestro_group_gone=True, pid=1)) is False
    monkeypatch.setattr(adapter_base.os, "killpg", lambda pid, sig: None, raising=False)
    assert _group_alive(types.SimpleNamespace(_maestro_group_gone=False, pid=1)) is True

    def boom(pid, sig):
        raise ProcessLookupError

    monkeypatch.setattr(adapter_base.os, "killpg", boom, raising=False)
    assert _group_alive(types.SimpleNamespace(_maestro_group_gone=False, pid=1)) is False


class _FakeProc:
    def __init__(self, raises=False):
        self.calls, self.raises = [], raises

    def poll(self):
        return None

    def terminate(self):
        if self.raises:
            raise OSError("gone")
        self.calls.append("terminate")

    def kill(self):
        if self.raises:
            raise OSError("gone")
        self.calls.append("kill")


def test_signal_group_windows_terminates_or_kills(monkeypatch):
    monkeypatch.setattr(os, "name", "nt")
    proc = _FakeProc()
    _signal_group(proc, signal.SIGTERM)
    assert proc.calls == ["terminate"]
    proc = _FakeProc()
    _signal_group(proc, getattr(signal, "SIGKILL", 9))
    assert proc.calls == ["kill"]
    _signal_group(_FakeProc(raises=True), signal.SIGTERM)  # OSError swallowed


def test_signal_group_windows_dead_process_is_noop(monkeypatch):
    monkeypatch.setattr(os, "name", "nt")
    _signal_group(types.SimpleNamespace(poll=lambda: 0), signal.SIGTERM)  # no terminate/kill attrs: no-op


def test_signal_group_posix(monkeypatch):
    monkeypatch.setattr(os, "name", "posix")
    seen = []
    monkeypatch.setattr(adapter_base.os, "killpg", lambda pid, sig: seen.append((pid, sig)), raising=False)
    _signal_group(types.SimpleNamespace(_maestro_group_gone=False, pid=42), signal.SIGTERM)
    # _group_alive probes with killpg(pid, 0) before the real signal.
    assert seen == [(42, 0), (42, signal.SIGTERM)]

    def boom(pid, sig):
        raise OSError("gone")

    monkeypatch.setattr(adapter_base.os, "killpg", boom, raising=False)
    _signal_group(types.SimpleNamespace(_maestro_group_gone=False, pid=42), signal.SIGTERM)


def test_daemonctl_lock_helpers_posix(monkeypatch):
    monkeypatch.setattr(daemonctl, "fcntl", None)
    monkeypatch.setattr(os, "name", "posix")
    fd, path = tempfile_mkstemp()
    try:
        assert daemonctl._lock_exclusive_nonblocking(fd) is True  # no locking available: no crash
        daemonctl._lock_shared(fd)  # no-op without fcntl/msvcrt
        daemonctl._unlock(fd)
    finally:
        os.close(fd)
        os.unlink(path)


@pytest.mark.skipif(sys.platform == "win32", reason="msvcrt exists on Windows; this tests the no-msvcrt fallback")
def test_daemonctl_lock_helpers_windows_without_msvcrt(monkeypatch):
    monkeypatch.setattr(daemonctl, "fcntl", None)
    monkeypatch.setattr(os, "name", "nt")
    fd, path = tempfile_mkstemp()
    try:
        assert daemonctl._lock_exclusive_nonblocking(fd) is False  # msvcrt unavailable here
        daemonctl._unlock(fd)  # must not raise
    finally:
        os.close(fd)
        os.unlink(path)


def tempfile_mkstemp():
    import tempfile

    fd, path = tempfile.mkstemp()
    return fd, path


def test_daemonctl_terminate_windows(monkeypatch):
    monkeypatch.setattr(os, "name", "nt")
    calls = []

    class Proc:
        pid = 1

        def terminate(self):
            calls.append("terminate")

        def wait(self, timeout=None):
            calls.append("wait")
            return 0

        def kill(self):
            calls.append("kill")

    daemonctl._terminate(Proc(), grace_s=1)
    assert calls == ["terminate", "wait"]

    class SlowProc(Proc):
        def wait(self, timeout=None):
            calls.append("wait")
            raise subprocess.TimeoutExpired("x", timeout)

    calls.clear()
    daemonctl._terminate(SlowProc(), grace_s=1)
    assert calls == ["terminate", "wait", "kill"]


# ------------------------------------------------------------------ demo (real)

@pytest.mark.skipif(shutil.which("git") is None, reason="maestro demo needs git on PATH")
def test_demo_runs_end_to_end_offline(capsys):
    assert onboard.run_demo(keep=False) == 0
    out = capsys.readouterr().out
    assert "Maestro demo" in out
    assert "Execution receipt" in out


def test_demo_requires_git(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(ValueError, match="needs git on PATH"):
        onboard.run_demo()
