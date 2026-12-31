"""Read-only, bounded mailbox windows. Do not send provider data to a model."""
from __future__ import annotations

import asyncio
import base64
import io
import zipfile
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

MAX_FILE = 512 * 1024
MAX_TEXT = 8000
GRAPH = "https://graph.microsoft.com/v1.0"


def _eligible(name, size):
    return (name.lower().endswith((".txt", ".csv", ".xlsx"))
            and isinstance(size, int) and 0 < size <= MAX_FILE)


def _text(name, encoded):
    """Never evaluate formulas, execute macros, fetch links or unpack files to disk."""
    if not encoded or len(encoded) > MAX_FILE * 2:
        return ""
    try:
        data = base64.b64decode(encoded + "==", altchars=b"-_")
        if not _eligible(name, len(data)):
            return ""
        if name.lower().endswith(".xlsx"):
            from openpyxl import load_workbook
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                files = archive.infolist()
                if len(files) > 150 or sum(f.file_size for f in files) > 4_000_000:
                    return ""
                for f in files:
                    doc = archive.read(f).upper()
                    if b"<!DOCTYPE" in doc or b"<!ENTITY" in doc or b"\x00" in doc:
                        return ""
            book = load_workbook(io.BytesIO(data), data_only=True, read_only=True, keep_links=False)
            try:
                rows = book.worksheets[0].iter_rows(max_row=100, max_col=30, values_only=True)
                return "\n".join(" | ".join(str(c)[:256] for c in row if c is not None)
                                 for row in rows)[:MAX_TEXT].strip()
            finally:
                book.close()
        return data.decode("utf-8-sig")[:MAX_TEXT].replace("\x00", "")
    except Exception:
        # Malformed/unsupported files remain visible by name for manual review.
        return ""


def _gmail_files(api, msg):
    parts = [msg.get("payload") or {}]
    names, texts = [], []
    while parts and len(names) < 20:
        part = parts.pop()
        parts.extend(part.get("parts") or [])
        name = part.get("filename")
        if not name:
            continue
        names.append(name)
        body = part.get("body") or {}
        if len(names) <= 3 and _eligible(name, body.get("size")):
            if body.get("attachmentId"):
                body = api.attachments().get(userId="me", messageId=msg["id"],
                                             id=body["attachmentId"]).execute()
            texts.append(_text(name, body.get("data")))
    return names, "\n".join(texts)[:MAX_TEXT]


def _gmail(connector, sent, since):
    api = connector._get_service().users().messages()
    params = dict(userId="me", labelIds=["SENT" if sent else "INBOX"], maxResults=50)
    if since:
        params["q"] = f"after:{int(since.timestamp())}"
    messages, seen = [], set()
    while True:
        page = api.list(**params).execute()
        refs = page.get("messages")
        if refs is None and page.get("resultSizeEstimate") == 0:
            refs = []
        if not isinstance(refs, list):
            raise ValueError("Malformed Gmail page")
        for ref in refs:
            msg = api.get(userId="me", id=ref["id"], format="full").execute()
            if not msg.get("id") or msg["id"] != ref["id"]:
                raise ValueError("Gmail source mismatch")
            h = {v["name"].lower(): v["value"] for v in msg["payload"]["headers"]}
            names, extracted = _gmail_files(api, msg)
            messages.append({
                "id": msg["id"], "thread_id": msg.get("threadId"),
                "from": h.get("from", ""), "to": h.get("to", ""), "subject": h.get("subject"),
                "body": connector._extract_body(msg) or msg.get("snippet"),
                "date": datetime.fromtimestamp(int(msg["internalDate"]) / 1000, timezone.utc).isoformat(),
                "attachments": names, "extracted_text": extracted,
                "direction": "sent" if sent or "SENT" in msg.get("labelIds", []) else "received",
            })
        token = page.get("nextPageToken")
        if not since or not token:
            return messages
        if token in seen or len(seen) >= 19 or not refs:
            raise ValueError("Gmail window incomplete")
        seen.add(token)
        params["pageToken"] = token


async def _graph_get(client, url, params=None):
    response = await client.get(url, params=params)
    response.raise_for_status()
    return response.json()


async def _outlook_files(client, message):
    if not message.get("hasAttachments"):
        return [], ""
    url = GRAPH + "/me/messages/" + quote(message["id"], safe="") + "/attachments"
    payload = await _graph_get(client, url, {"$select": "id,name,size,isInline", "$top": 20})
    names, texts = [], []
    for item in payload["value"]:
        name = item.get("name")
        if item.get("isInline") or not name:
            continue
        names.append(name)
        if (len(names) <= 3 and _eligible(name, item.get("size"))
                and item.get("@odata.type") == "#microsoft.graph.fileAttachment"):
            data = await _graph_get(client, url + "/" + quote(item["id"], safe=""))
            texts.append(_text(name, data.get("contentBytes")))
    return names, "\n".join(texts)[:MAX_TEXT]


async def _outlook(client, sent, since):
    folder = "sentitems" if sent else "inbox"
    stamp = "sentDateTime" if sent else "receivedDateTime"
    url = f"{GRAPH}/me/mailFolders/{folder}/messages"
    expected = urlsplit(url)
    params = {"$top": 50, "$orderby": stamp + " desc",
              "$select": "id,conversationId,subject,from,toRecipients,bodyPreview,hasAttachments," + stamp}
    if since:
        params["$filter"] = stamp + " ge " + since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    messages, seen = [], set()
    while True:
        page = await _graph_get(client, url, params)
        for msg in page["value"]:
            sender = (msg.get("from") or {}).get("emailAddress") or {}
            names, extracted = await _outlook_files(client, msg)
            recipients = msg.get("toRecipients") or []
            messages.append({
                "id": msg["id"], "thread_id": msg.get("conversationId"),
                "from": sender.get("name"), "from_email": sender.get("address"),
                "to": recipients[0]["emailAddress"]["address"] if len(recipients) == 1 else "",
                "subject": msg.get("subject"), "body": msg.get("bodyPreview"), "date": msg[stamp],
                "attachments": names, "extracted_text": extracted, "direction": "sent" if sent else "received",
            })
        url = page.get("@odata.nextLink")
        if not since or not url:
            return messages
        target = urlsplit(url)
        if ((target.scheme, target.netloc, target.path) != (expected.scheme, expected.netloc, expected.path)
                or target.fragment or url in seen or len(seen) >= 19 or not page["value"]):
            raise ValueError("Unsafe or incomplete Outlook window")
        seen.add(url)
        params = None


async def read_window(adapter, since):
    provider = adapter.email_provider()
    if provider == "gmail":
        sent = await asyncio.to_thread(_gmail, adapter._gmail, True, since)
        return sent + await asyncio.to_thread(_gmail, adapter._gmail, False, since)
    if provider == "outlook":
        import httpx
        headers = await adapter._outlook._get_headers()
        async with httpx.AsyncClient(headers=headers, timeout=15, follow_redirects=False) as client:
            return await _outlook(client, True, since) + await _outlook(client, False, since)
    raise ValueError("No connected mailbox")
