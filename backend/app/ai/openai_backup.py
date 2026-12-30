"""
OpenAI, speaking the switchboard's language.

Features write requests in the shape of Anthropic's Messages API. This module
translates one into OpenAI's Responses API and translates the answer back, so
no feature knows which company answered.

The Responses API is required: GPT-6.2 Sol refuses lookup tools on the older
Chat Completions API. Nothing is stored at OpenAI (store=false), so its private
reasoning items travel with the conversation, in a ProviderItems block, until
the question is finished.

Docs: https://developers.openai.com/api/docs/models/gpt-6.2-sol
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, AsyncIterator, Optional

import httpx

URL = "https://api.openai.com/v1/responses"
# These models think before answering, and thinking counts towards the output
# limit. Without extra room a short limit can return an empty answer.
THINKING_ROOM_TOKENS = 4000
MIN_OUTPUT_TOKENS = 16
NO_CREDIT = "insufficient_quota"


class OpenAIFailed(Exception):
    """OpenAI did not answer. Carries no request or reply text."""

    def __init__(self, reason: str, status_code: Optional[int] = None):
        super().__init__(reason)
        self.status_code = status_code


@dataclass
class TextBlock:
    text: str
    # Written by another AI before this one took over.
    earlier: bool = False
    type: str = "text"


@dataclass
class ToolUseBlock:
    id: str
    name: str
    input: dict
    type: str = "tool_use"


@dataclass
class ProviderItems:
    """OpenAI's own output items, sent back to OpenAI unchanged."""
    items: list = field(default_factory=list)
    type: str = "provider_items"


def _get(block: Any, name: str, default: Any = None) -> Any:
    return block.get(name, default) if isinstance(block, dict) else getattr(block, name, default)


def _plain(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(str(_get(part, "text", "")) for part in content or [] if _get(part, "type") == "text")


def can_translate(kwargs: dict[str, Any], *, pictures: bool = False) -> bool:
    """Screen control has no equivalent here, so it stays on Claude.

    So do pictures, unless the task allows them (``pictures``): a screenshot of
    somebody's computer must not go to a second company, an order form may.
    """
    if any("input_schema" not in tool for tool in kwargs.get("tools") or []):
        return False
    known = {"text", "tool_use", "tool_result", "provider_items"} | ({"image", "document"} if pictures else set())
    return all(isinstance(m.get("content"), str) or all(_get(b, "type") in known for b in m.get("content") or [])
               for m in kwargs.get("messages") or [])


def _input_items(messages: list[dict]) -> list[dict]:
    items: list[dict] = []
    for message in messages:
        role, content = message["role"], message["content"]
        if isinstance(content, str):
            items.append({"role": role, "content": content})
            continue
        own = next((b for b in content if _get(b, "type") == "provider_items"), None)
        for block in content:
            kind = _get(block, "type")
            if kind == "tool_result":
                items.append({"type": "function_call_output", "call_id": _get(block, "tool_use_id"),
                              "output": _plain(_get(block, "content"))})
            elif kind == "provider_items":
                items.extend(block.items)
            elif own is not None and not _get(block, "earlier", False):
                continue  # already inside provider_items
            elif kind in ("image", "document"):
                source = _get(block, "source")
                data = f"data:{source['media_type']};base64,{source['data']}"
                part = ({"type": "input_image", "image_url": data} if kind == "image"
                        else {"type": "input_file", "filename": "document.pdf", "file_data": data})
                items.append({"role": role, "content": [part]})
            elif kind == "text" and _get(block, "text"):
                items.append({"role": role, "content": _get(block, "text")})
            elif kind == "tool_use":
                items.append({"type": "function_call", "call_id": _get(block, "id"), "name": _get(block, "name"),
                              "arguments": json.dumps(_get(block, "input") or {}, default=str)})
    return items


def to_openai(kwargs: dict[str, Any], model: str, effort: str) -> dict[str, Any]:
    limit = max(MIN_OUTPUT_TOKENS, int(kwargs["max_tokens"]))
    body: dict[str, Any] = {
        "model": model, "store": False, "input": _input_items(kwargs["messages"]),
        "reasoning": {"effort": effort},
        "max_output_tokens": limit if effort == "none" else limit + THINKING_ROOM_TOKENS,
    }
    if effort != "none":
        body["include"] = ["reasoning.encrypted_content"]
    if kwargs.get("system"):
        body["instructions"] = _plain(kwargs["system"])
    if kwargs.get("tools"):
        body["tools"] = [{"type": "function", "name": tool["name"], "description": tool.get("description", ""),
                          "parameters": tool["input_schema"], "strict": False} for tool in kwargs["tools"]]
        if (kwargs.get("tool_choice") or {}).get("type") == "none":
            body["tool_choice"] = "none"  # last turn: answer with what was found
    return body


def to_anthropic_messages(messages: list[dict]) -> list[dict]:
    """Rewrite blocks this module made, so Claude can take a question back."""
    out = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, (list, tuple)) and any(isinstance(b, (TextBlock, ToolUseBlock, ProviderItems)) for b in content):
            blocks: list[Any] = []
            for block in content:
                if isinstance(block, TextBlock):
                    blocks.append({"type": "text", "text": block.text})
                elif isinstance(block, ToolUseBlock):
                    blocks.append({"type": "tool_use", "id": block.id, "name": block.name, "input": block.input})
                elif not isinstance(block, ProviderItems):
                    blocks.append(block)
            message = {**message, "content": blocks}
        out.append(message)
    return out


def _usage(raw: Any) -> SimpleNamespace:
    """OpenAI counts cached tokens inside input_tokens; the switchboard does not."""
    raw = raw or {}
    details = raw.get("input_tokens_details") or {}
    read, written = int(details.get("cached_tokens") or 0), int(details.get("cache_write_tokens") or 0)
    return SimpleNamespace(
        input_tokens=max(0, int(raw.get("input_tokens") or 0) - read - written),
        output_tokens=int(raw.get("output_tokens") or 0),
        cache_read_input_tokens=read, cache_creation_input_tokens=written,
    )


def from_openai(data: dict[str, Any]) -> SimpleNamespace:
    if data.get("status") not in ("completed", "incomplete"):
        raise OpenAIFailed(f"answer status {data.get('status')}")
    items, texts, tools = data.get("output") or [], [], []
    for item in items:
        if item.get("type") == "message":
            texts += [part.get("text") or part.get("refusal") or "" for part in item.get("content") or []]
        elif item.get("type") == "function_call":
            try:
                arguments = json.loads(item.get("arguments") or "{}")
            except ValueError:
                raise OpenAIFailed("unreadable tool request") from None
            tools.append(ToolUseBlock(item["call_id"], item["name"], arguments if isinstance(arguments, dict) else {}))
    text = "".join(texts)
    if not text and not tools:
        raise OpenAIFailed("empty answer")
    cut_short = data.get("status") == "incomplete"
    return SimpleNamespace(
        # Text first: several features read content[0].text.
        content=[*([TextBlock(text)] if text else []), *tools, ProviderItems(items)],
        stop_reason="tool_use" if tools and not cut_short else "max_tokens" if cut_short else "end_turn",
        usage=_usage(data.get("usage")),
    )


def _error_code(data: Any) -> str:
    """OpenAI's short error code. Never its message, which can repeat the question."""
    error = data.get("error") if isinstance(data, dict) else None
    for source in (error, data):
        for name in ("code", "type"):
            value = source.get(name) if isinstance(source, dict) else None
            if isinstance(value, str) and value != "error" and re.fullmatch(r"[a-z0-9_]{1,60}", value):
                return value
    return "no code given"


class OpenAIBackup:
    def __init__(self, api_key: str, transport: Optional[httpx.AsyncBaseTransport] = None):
        self._http = lambda: httpx.AsyncClient(
            headers={"Authorization": f"Bearer {api_key}"}, transport=transport,
            timeout=httpx.Timeout(60, connect=5),
        )

    @staticmethod
    async def _check(response: httpx.Response) -> None:
        if response.status_code != 200:
            try:
                code = _error_code(json.loads(await response.aread()))
            except ValueError:
                code = "no code given"
            raise OpenAIFailed(code, response.status_code)

    async def create(self, body: dict[str, Any]) -> SimpleNamespace:
        try:
            async with self._http() as http:
                response = await http.post(URL, json=body)
                await self._check(response)
                return from_openai(response.json())
        except (httpx.HTTPError, ValueError) as exc:
            raise OpenAIFailed(type(exc).__name__) from None

    async def stream(self, body: dict[str, Any]) -> AsyncIterator[Any]:
        """Yield text as it arrives, then the finished message as the last item."""
        try:
            async with self._http() as http, http.stream("POST", URL, json={**body, "stream": True}) as response:
                await self._check(response)
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    event = json.loads(payload)
                    kind = event.get("type")
                    if kind in ("response.output_text.delta", "response.refusal.delta"):
                        yield event.get("delta") or ""
                    elif kind in ("response.completed", "response.incomplete"):
                        yield from_openai(event["response"])
                        return
                    elif kind in ("response.failed", "error"):
                        raise OpenAIFailed(f"the answer stopped: {_error_code(event.get('response') or event)}")
        except (httpx.HTTPError, ValueError) as exc:
            raise OpenAIFailed(type(exc).__name__) from None
        raise OpenAIFailed("the answer ended early")
