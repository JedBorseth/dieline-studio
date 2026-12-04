"""Chat turns through the user's own Claude Code CLI, as T3 Code runs Claude.

The Claude Agent SDK starts the `claude` executable installed on this PC, which
signs in with the user's own Claude account; the app never sees or stores those
credentials. The engine's tools are served to it as an in-process MCP server
("dieline"), so every tool call runs through the same `Agent._call_tool` as the
OpenRouter loop. Claude Code's built-in tools (files, shell, web), the user's
settings, hooks, CLAUDE.md files and MCP servers are all left out: the model
sees the system prompt and the dieline tools, nothing else.

The CLI keeps the conversation in its own session. A turn resumes the session
at the last message of the last kept turn, so a stopped or failed turn is
dropped from what the model sees, as in the OpenRouter loop.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

import anyio
import platformdirs
from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ClaudeSDKError,
    CLINotFoundError,
    ResultMessage,
    StreamEvent,
    ToolAnnotations,
    create_sdk_mcp_server,
    tool,
)

from . import files

if TYPE_CHECKING:
    from .agent import Agent, Turn
    from .settings import Settings

SERVER = "dieline"
PREFIX = f"mcp__{SERVER}__"
MAX_STEPS = 12  # model calls per user turn, as in the OpenRouter loop
# Tool results with a picture or a full geometry listing are large; keep them inline.
MAX_RESULT_CHARS = 500_000
# One stdout line of the CLI can carry a whole tool result (a reference photo as base64), twice.
MAX_LINE_BYTES = 32 * 1024 * 1024
STDERR_LINES, STDERR_CHARS = 20, 4000
ENV = {
    # Every dieline tool stays loaded (never deferred behind a tool search).
    "ENABLE_TOOL_SEARCH": "false",
    "MAX_MCP_OUTPUT_TOKENS": "100000",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
}

ERRORS = {
    "authentication_failed": "Claude Code isn't signed in. Run `claude` in a terminal and sign in, then try again.",
    "billing_error": "Claude Code reported a billing problem with the signed-in account.",
    "rate_limit": "Claude Code hit its usage limit. Wait for it to reset, or switch to OpenRouter in Settings.",
    "invalid_request": "Claude Code rejected the request.",
    "server_error": "Claude's API reported a server error. Try again in a moment.",
}


def workdir() -> Path:
    """A folder of the app's own for the CLI to run in, so no project's settings apply."""
    d = Path(platformdirs.user_cache_dir("Dieline Studio", appauthor=False)) / "claude-cli"
    d.mkdir(parents=True, exist_ok=True)
    return d


def prompt_file(text: str) -> str:
    """The system prompt as a file: it's too long for a Windows command line."""
    # Named by its content, so a running turn's file is never rewritten under it.
    path = workdir() / f"system-prompt-{hashlib.sha256(text.encode()).hexdigest()[:16]}.md"
    if not path.is_file():
        tmp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        tmp.write_text(text, encoding="utf-8")
        try:
            tmp.replace(path)
        except OSError:  # another turn wrote the same file first and it's open
            tmp.unlink(missing_ok=True)
            if not path.is_file():
                raise
    return str(path)


def make_tools(agent: Agent, t: Turn, specs: list[dict[str, Any]]) -> list[Any]:
    """The turn's tools as SDK MCP tools. One call runs at a time, on a worker thread, through
    the agent's own dispatcher; the result is JSON text plus the picture, if any."""
    lock = asyncio.Lock()
    annotations = ToolAnnotations(maxResultSizeChars=MAX_RESULT_CHARS)

    def handler_for(name: str):
        async def handler(args: dict[str, Any]) -> dict[str, Any]:
            async with lock:
                t.step += 1  # each call gets its own row id and request id
                cid = f"c{t.step}"
                result, image, is_error = await asyncio.to_thread(
                    agent._call_tool, t, name, cid, json.dumps(args or {})
                )
            content: list[dict[str, Any]] = [{"type": "text", "text": json.dumps(result)}]
            if image is not None:
                content.append({"type": "image", "data": files.b64(image), "mimeType": "image/png"})
            return {"content": content, "is_error": is_error}

        return handler

    return [
        tool(spec["name"], spec["description"], spec["input_schema"], annotations=annotations)(
            handler_for(spec["name"])
        )
        for spec in specs
    ]


def options(
    cfg: Settings, cli: str, system_prompt: str, tools: list[Any], t: Turn, stderr: Callable[[str], None]
) -> ClaudeAgentOptions:
    names = [PREFIX + x.name for x in tools]
    return ClaudeAgentOptions(
        cli_path=cli,
        cwd=str(workdir()),
        model=cfg.claude_model,
        effort=cfg.effort,  # type: ignore[arg-type]  # validated against EFFORTS
        system_prompt={"type": "file", "path": prompt_file(system_prompt)},
        tools=[],  # no built-in tools: no files, shell or web of Claude Code's own
        mcp_servers={SERVER: create_sdk_mcp_server(SERVER, tools=tools)},
        strict_mcp_config=True,  # not the user's own MCP servers
        allowed_tools=names,
        permission_mode="dontAsk",  # anything not allowed above is denied, never asked
        setting_sources=[],  # not the user's settings, hooks or CLAUDE.md
        skills=[],  # nor their skills
        verbatim_prompts=True,  # an @path in a message is text, never a file the CLI attaches
        max_turns=MAX_STEPS,
        include_partial_messages=True,
        resume=t.claude_session,
        resume_session_at=t.claude_at if t.claude_session else None,
        # After a dropped turn its CLI may still be closing on the session file: branch to a new one.
        fork_session=bool(t.claude_session and t.claude_fork),
        max_buffer_size=MAX_LINE_BYTES,
        stderr=stderr,
        env=ENV,
        client_app="dieline-studio",
    )


class Handle:
    """Lets Agent.cancel stop a turn from another thread. It cancels an anyio scope, not the task,
    so the SDK's shielded teardown still terminates the CLI process."""

    def __init__(self, loop: asyncio.AbstractEventLoop, scope: anyio.CancelScope) -> None:
        self.loop, self.scope = loop, scope

    def close(self) -> None:
        try:
            self.loop.call_soon_threadsafe(self.scope.cancel)
        except RuntimeError:  # the loop has already finished
            pass


def run(
    agent: Agent,
    t: Turn,
    cfg: Settings,
    cli: str,
    system_prompt: str,
    specs: list[dict[str, Any]],
) -> str:
    """Run one turn to its end on this (worker) thread. Returns the stop reason; sets
    t.claude_session and t.claude_at for the next turn to resume from."""
    from .agent import TurnCancelled, TurnDiscarded  # noqa: PLC0415

    prompt = t.messages[-1]["content"]
    errors: deque[str] = deque(maxlen=STDERR_LINES)  # the CLI's last stderr lines, for a failure

    async def main() -> str:
        tools = make_tools(agent, t, specs)
        last: str | None = None
        async with ClaudeSDKClient(options(cfg, cli, system_prompt, tools, t, errors.append)) as client:
            await client.query(prompt)
            async for msg in client.receive_response():
                agent._check_cancel(t)
                if isinstance(msg, StreamEvent):
                    if msg.parent_tool_use_id is None:
                        _stream(agent, t, msg.event)
                elif isinstance(msg, AssistantMessage):
                    if msg.error:
                        raise RuntimeError(ERRORS.get(msg.error, f"Claude Code reported an error ({msg.error})."))
                    if msg.parent_tool_use_id is None and msg.uuid:
                        last = msg.uuid
                elif isinstance(msg, ResultMessage):
                    if msg.subtype == "error_max_turns":
                        raise TurnDiscarded(f"Stopped after {MAX_STEPS} tool steps without an answer.")
                    if msg.is_error:
                        detail = msg.result or "; ".join(msg.errors or []) or msg.subtype
                        raise RuntimeError(f"Claude Code: {detail}")
                    if last is None:
                        raise TurnDiscarded("Claude Code ended the turn without a reply.")
                    t.claude_session, t.claude_at = msg.session_id, last
                    if msg.stop_reason == "max_tokens":
                        agent._emit(
                            t,
                            {
                                "type": "chat.error",
                                "session_id": t.id,
                                "message": "The reply was cut off at the length limit. Start a new design to continue.",
                            },
                        )
                        return "max_tokens"
                    return "end_turn"
        raise TurnDiscarded("Claude Code exited before the turn finished.")

    async def guarded() -> str:
        with anyio.CancelScope() as scope:
            with agent._lock:
                if t.cancel.is_set():
                    raise TurnCancelled()
                t.stream = Handle(asyncio.get_running_loop(), scope)
            try:
                return await main()
            except CLINotFoundError:
                raise RuntimeError(
                    "Claude Code wasn't found. Install it, run `claude` once to sign in, or set its path in Settings."
                ) from None
            except (TurnCancelled, TurnDiscarded):
                raise
            except Exception as exc:
                if t.cancel.is_set():
                    raise TurnCancelled() from None
                if isinstance(exc, ClaudeSDKError) and errors:
                    tail = "\n".join(errors)[-STDERR_CHARS:]
                    raise RuntimeError(f"{exc}\n\nClaude Code said:\n{tail}") from None
                raise
            finally:
                with agent._lock:
                    t.stream = None
        raise TurnCancelled()  # the scope was cancelled by Stop

    return asyncio.run(guarded())


def _stream(agent: Agent, t: Turn, event: dict[str, Any]) -> None:
    """Text and thinking deltas from the CLI's raw API stream, as the OpenRouter loop sends them."""
    if event.get("type") != "content_block_delta":
        return
    delta = event.get("delta") or {}
    if delta.get("type") == "text_delta" and delta.get("text"):
        agent._emit(t, {"type": "chat.text", "session_id": t.id, "text": delta["text"]})
    elif delta.get("type") == "thinking_delta" and delta.get("thinking"):
        agent._emit(t, {"type": "chat.thinking", "session_id": t.id, "text": delta["thinking"]})
