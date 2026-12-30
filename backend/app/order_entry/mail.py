"""Recent emails with their full text and attachments. Reads only.

Attachments are listed first and downloaded one at a time, only for messages
that look like an order.
"""
from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parseaddr
from typing import Any, Awaitable, Callable
from urllib.parse import quote, urlsplit

from app.order_entry.read import MAX_FILE, html_text

GRAPH = "https://graph.microsoft.com/v1.0"
MAX_MESSAGES = 300
MAX_FILES = 6


@dataclass
class File:
    name: str
    size: int
    load: Callable[[], Awaitable[bytes]]
    skipped: str = ""     # why it will not be downloaded; a person is told


def _file(files: list, name: str, size: int, load: Callable[[], Awaitable[bytes]]) -> File:
    """Keep every attachment by name, even one that is not downloaded."""
    skipped = ("it is larger than 8 MB" if size > MAX_FILE else "there are too many files on this email" if len(files) >= MAX_FILES
               else "it is empty" if size <= 0 else "")
    return File(name[:255], size, load, skipped)


@dataclass
class Message:
    id: str
    from_email: str
    from_name: str
    subject: str
    body: str
    thread_id: str = ""
    files: list[File] = field(default_factory=list)


def _decode(value: str | None) -> bytes:
    return base64.urlsafe_b64decode((value or "") + "==") if value else b""


def _gmail_message(api: Any, raw: dict) -> Message:
    headers = {h["name"].lower(): h["value"] for h in raw["payload"].get("headers", [])}
    plain, html, files = [], [], []
    parts = [raw["payload"]]
    while parts:
        part = parts.pop(0)
        parts = list(part.get("parts") or []) + parts
        body, name, kind = part.get("body") or {}, part.get("filename") or "", part.get("mimeType") or ""
        if name:
            size = int(body.get("size") or 0)

            async def load(body=body) -> bytes:
                if body.get("data"):
                    return _decode(body["data"])
                got = await asyncio.to_thread(lambda: api.attachments().get(
                    userId="me", messageId=raw["id"], id=body["attachmentId"]).execute())
                return _decode(got.get("data"))
            files.append(_file(files, name, size, load))
        elif kind == "text/plain":
            plain.append(_decode(body.get("data")).decode("utf-8", errors="replace"))
        elif kind == "text/html":
            html.append(_decode(body.get("data")).decode("utf-8", errors="replace"))
    text = "\n".join(p for p in plain if p.strip()) or html_text("\n".join(html))
    name, address = parseaddr(headers.get("from", ""))
    return Message(raw["id"], address.lower(), name, headers.get("subject", ""), text, raw.get("threadId") or "", files)


def _gmail(connector: Any, since: datetime) -> list[Message]:
    api = connector._get_service().users().messages()
    out: list[Message] = []
    token = None
    while len(out) < MAX_MESSAGES:
        page = api.list(userId="me", labelIds=["INBOX"], q=f"after:{int(since.timestamp())}", maxResults=100,
                        **({"pageToken": token} if token else {})).execute()
        for ref in page.get("messages") or []:
            out.append(_gmail_message(api, api.get(userId="me", id=ref["id"], format="full").execute()))
        token = page.get("nextPageToken")
        if not token:
            return out
    raise ValueError("Too many new emails to read at once")


async def _outlook(connector: Any, since: datetime) -> list[Message]:
    import httpx
    headers = {**await connector._get_headers(), "Prefer": 'outlook.body-content-type="text"'}
    url: str | None = f"{GRAPH}/me/mailFolders/inbox/messages"
    params: dict | None = {
        "$top": 50, "$orderby": "receivedDateTime desc", "$select": "id,conversationId,subject,from,body,hasAttachments,receivedDateTime",
        "$filter": "receivedDateTime ge " + since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    out: list[Message] = []

    async def get(client: Any, address: str, query: dict | None = None) -> dict:
        response = await client.get(address, params=query)
        response.raise_for_status()
        return response.json()

    async with httpx.AsyncClient(headers=headers, timeout=30, follow_redirects=False) as client:
        while url:
            page = await get(client, url, params)
            for raw in page["value"]:
                sender = (raw.get("from") or {}).get("emailAddress") or {}
                message = Message(raw["id"], (sender.get("address") or "").lower(), sender.get("name") or "", raw.get("subject") or "",
                                  (raw.get("body") or {}).get("content") or "", raw.get("conversationId") or "")
                if raw.get("hasAttachments"):
                    base = f"{GRAPH}/me/messages/{quote(raw['id'], safe='')}/attachments"
                    listing = await get(client, base, {"$select": "id,name,size,isInline", "$top": 20})
                    for item in listing["value"]:
                        size = int(item.get("size") or 0)
                        if item.get("isInline") or not item.get("name"):
                            continue

                        async def load(address=f"{base}/{quote(item['id'], safe='')}") -> bytes:
                            async with httpx.AsyncClient(headers=headers, timeout=60, follow_redirects=False) as fresh:
                                return base64.b64decode((await get(fresh, address)).get("contentBytes") or "")
                        message.files.append(_file(message.files, item["name"], size, load))
                out.append(message)
            url, params = page.get("@odata.nextLink"), None
            if url and (urlsplit(url).scheme, urlsplit(url).netloc) != ("https", "graph.microsoft.com"):
                raise ValueError("Unexpected Outlook address")
            if url and len(out) >= MAX_MESSAGES:
                raise ValueError("Too many new emails to read at once")
    return out


async def recent(adapter: Any, since: datetime) -> list[Message]:
    provider = adapter.email_provider()
    if provider == "gmail":
        return await asyncio.to_thread(_gmail, adapter._gmail, since)
    if provider == "outlook":
        return await _outlook(adapter._outlook, since)
    raise ValueError("No connected mailbox")
