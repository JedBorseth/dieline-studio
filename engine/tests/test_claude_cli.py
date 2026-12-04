"""The Claude Code CLI provider (claude_cli.py), with a fake SDK client in place of the CLI."""

from __future__ import annotations

import asyncio
import time

import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage, StreamEvent

from dieline_engine import agent as agent_mod
from dieline_engine import claude_cli
from dieline_engine.settings import SettingsStore

BOX = {"style": "reg-glio-nx", "length": 14, "width": 8, "depth": 6, "units": "in", "board": "32 B KR"}


def _result(session="cli-1", error=False, subtype="success", text="Done."):
    return ResultMessage(
        subtype=subtype,
        duration_ms=1,
        duration_api_ms=1,
        is_error=error,
        num_turns=1,
        session_id=session,
        result=text,
    )


def _delta(text):
    return StreamEvent(
        uuid="e",
        session_id="cli-1",
        event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}},
    )


class FakeClient:
    """Plays a script: each item is an SDK message, or ("call", tool, args) to run a dieline tool."""

    seen: list = []

    def __init__(self, script, tools):
        self.script, self.tools = script, tools

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def query(self, prompt):
        self.prompt = prompt

    async def receive_response(self):
        for item in self.script:
            if isinstance(item, tuple):
                _, name, args = item
                tool = next(t for t in self.tools if t.name == name)
                out = await tool.handler(args)
                FakeClient.seen.append(out)
                continue
            yield item


def _agent(monkeypatch, tmp_path, script):
    events, captured = [], {}
    servers = {}

    def fake_server(name, tools):
        servers[name] = tools
        return {"type": "sdk", "name": name}

    def factory(options):
        captured["options"] = options
        return FakeClient(script, servers[claude_cli.SERVER])

    monkeypatch.setattr(claude_cli, "create_sdk_mcp_server", fake_server)
    monkeypatch.setattr(claude_cli, "workdir", lambda: tmp_path)
    monkeypatch.setattr(claude_cli, "ClaudeSDKClient", factory)
    monkeypatch.setattr(agent_mod, "find_claude_cli", lambda configured="": "C:/fake/claude.exe")
    store = SettingsStore(tmp_path / "settings.json")
    store.update({"provider": "claude_cli", "claude_model": "sonnet"})
    ag = agent_mod.Agent(store, events.append)
    return ag, events, captured


def _turn(ag, text="make a box"):
    """Start a turn and wait for its worker to finish."""
    ag.start_turn("s1", text)
    s = ag.sessions["s1"]
    deadline = time.monotonic() + 30
    while s.busy and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not s.busy
    return s


def test_a_turn_runs_the_tools_and_resumes_the_cli_session(monkeypatch, tmp_path):
    FakeClient.seen = []
    script = [
        _delta("Making it. "),
        ("call", "create_box", BOX),
        AssistantMessage(content=[], model="sonnet", uuid="a1"),
        _delta("Done."),
        AssistantMessage(content=[], model="sonnet", uuid="a2"),
        _result(),
    ]
    ag, events, captured = _agent(monkeypatch, tmp_path, script)
    s = _turn(ag)
    opts = captured["options"]
    # Only the dieline tools: no built-ins, no user settings or MCP servers, nothing asked.
    assert opts.tools == [] and opts.setting_sources == [] and opts.strict_mcp_config
    assert opts.permission_mode == "dontAsk" and "mcp__dieline__create_box" in opts.allowed_tools
    assert opts.cli_path == "C:/fake/claude.exe" and opts.model == "sonnet" and opts.resume is None
    assert opts.system_prompt["type"] == "file"
    assert open(opts.system_prompt["path"], encoding="utf-8").read() == agent_mod.SYSTEM_PROMPT
    # The tool ran through the agent and returned its picture to the model.
    out = FakeClient.seen[0]
    assert not out["is_error"] and [c["type"] for c in out["content"]] == ["text", "image"]
    types = [e["type"] for e in events]
    assert types.count("chat.text") == 2 and "chat.tool_start" in types and "design" in types
    assert events[-1] == {"type": "chat.turn_end", "session_id": "s1", "stop_reason": "end_turn"}
    cur = ag.store.current("s1")
    assert cur is not None and s.seen == (cur.id, cur.revision)
    assert (s.claude_session, s.claude_at, s.model) == ("cli-1", "a2", "claude-cli:sonnet")

    # The next turn resumes the CLI's session at the last kept message.
    FakeClient.seen = []
    script[:] = [AssistantMessage(content=[], model="sonnet", uuid="a3"), _result()]
    _turn(ag, "and again")
    assert captured["options"].resume == "cli-1" and captured["options"].resume_session_at == "a2"
    assert s.claude_at == "a3"


def test_a_failed_turn_is_dropped_and_the_next_resumes_before_it(monkeypatch, tmp_path):
    script = [AssistantMessage(content=[], model="sonnet", uuid="a1"), _result()]
    ag, events, captured = _agent(monkeypatch, tmp_path, script)
    s = _turn(ag)
    script[:] = [
        ("call", "create_box", BOX),
        AssistantMessage(content=[], model="sonnet", uuid="a2"),
        _result(error=True, subtype="error_during_execution", text="boom"),
    ]
    _turn(ag, "make it bigger")
    assert any(e["type"] == "chat.error" and "boom" in e["message"] for e in events)
    assert events[-1]["stop_reason"] == "error"
    # Its design is kept (the preview shows it) and the model hears about it next turn.
    assert s.claude_at == "a1" and "interrupted" in s.note
    script[:] = [AssistantMessage(content=[], model="sonnet", uuid="a3"), _result()]
    _turn(ag, "go on")
    assert captured["options"].resume_session_at == "a1"


def test_an_auth_error_says_how_to_sign_in(monkeypatch, tmp_path):
    script = [AssistantMessage(content=[], model="sonnet", uuid="a1", error="authentication_failed"), _result()]
    ag, events, _ = _agent(monkeypatch, tmp_path, script)
    s = _turn(ag)
    assert any(e["type"] == "chat.error" and "sign in" in e["message"] for e in events)
    assert s.claude_session is None


def test_stop_ends_a_turn_that_is_waiting_on_the_cli(monkeypatch, tmp_path):
    ag, events, _ = _agent(monkeypatch, tmp_path, [])
    closed = []

    class Hanging(FakeClient):
        async def receive_response(self):
            yield _delta("Thinking about it")
            try:
                await asyncio.sleep(60)
            finally:
                closed.append(True)  # the CLI is shut down with the task
            yield _result()

    monkeypatch.setattr(claude_cli, "ClaudeSDKClient", lambda options: Hanging([], []))
    ag.start_turn("s1", "make a box")
    s = ag.sessions["s1"]
    deadline = time.monotonic() + 10
    while not any(e["type"] == "chat.text" for e in events) and time.monotonic() < deadline:
        time.sleep(0.01)
    worker = s.active
    ag.cancel("s1")
    assert events[-1] == {"type": "chat.turn_end", "session_id": "s1", "stop_reason": "cancelled"}
    while worker.stream is not None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert closed and worker.stream is None and s.claude_session is None
    assert events[-1]["stop_reason"] == "cancelled"  # the worker said nothing after Stop


def test_a_missing_cli_refuses_the_turn(monkeypatch, tmp_path):
    ag, _, _ = _agent(monkeypatch, tmp_path, [])
    monkeypatch.setattr(agent_mod, "find_claude_cli", lambda configured="": None)
    with pytest.raises(RuntimeError, match="Claude Code wasn't found"):
        ag.start_turn("s1", "hello")
    assert not ag.sessions["s1"].busy


def test_switching_provider_needs_a_new_chat(monkeypatch, tmp_path):
    ag, _, _ = _agent(monkeypatch, tmp_path, [AssistantMessage(content=[], model="sonnet", uuid="a1"), _result()])
    _turn(ag)
    ag.settings.update({"provider": "openrouter"})
    with pytest.raises(ValueError, match="Start a new chat"):
        ag.start_turn("s1", "hello")


def test_provider_settings_are_validated(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    assert store.settings.provider == "openrouter"
    with pytest.raises(ValueError):
        store.update({"provider": "anthropic"})
    with pytest.raises(ValueError):
        store.update({"claude_model": "opus; rm -rf"})
    with pytest.raises(ValueError):
        store.update({"claude_path": "relative/claude.exe"})
    store.update({"provider": "claude_cli", "claude_model": "opus[1m]"})
    again = SettingsStore(tmp_path / "settings.json")
    assert again.settings.provider == "claude_cli" and again.settings.claude_model == "opus[1m]"
    pub = again.public()
    assert pub["providers"] == ["openrouter", "claude_cli"] and "claude_cli_resolved" in pub


def test_an_unknown_provider_in_the_file_falls_back(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"provider": "elsewhere"}')
    assert SettingsStore(path).settings.provider == "openrouter"
