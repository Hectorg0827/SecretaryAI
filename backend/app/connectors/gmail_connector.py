"""
Gmail connector — reads and (with approval) sends email via Google Gmail API.
Requires OAuth 2.0 credentials from Google Workspace.

Sending email is always a DRAFT_AND_WAIT action — the AI drafts it,
the user reviews and approves before anything is sent.
"""
import base64
import logging
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import Collection, Optional

from app.connectors.google_access import credentials_from, failure_reason

log = logging.getLogger(__name__)
# When Google says "slow down", wait a little longer each time before giving up.
RETRIES = 3


class GmailConnector:
    def __init__(self, credentials: dict, on_token_refresh=None):
        """
        credentials: dict with keys token, refresh_token, client_id, client_secret, token_uri
        (standard google-auth authorized_user format)
        """
        self._creds_dict = credentials
        self._on_token_refresh = on_token_refresh
        self._service = None
        self._already_read: dict[str, dict] = {}   # full messages this request has downloaded

    def _get_service(self):
        if self._service is None:
            if callable(self._on_token_refresh):
                try:
                    from app.auth.oauth import refresh_google_token_if_needed
                    updated, was_refreshed = refresh_google_token_if_needed(self._creds_dict)
                    if was_refreshed and isinstance(updated.get("token"), str):
                        self._creds_dict = updated
                        self._on_token_refresh(updated["token"])
                except Exception as exc:
                    log.warning("Lazy Google token refresh failed (%s)", type(exc).__name__)
            from googleapiclient.discovery import build

            self._service = build("gmail", "v1", credentials=credentials_from(self._creds_dict), cache_discovery=False)
        return self._service

    async def get_recent_emails(self, query: str = "", max_results: int = 20,
                                known_ids: Collection[str] = ()) -> list[dict]:
        """
        Retrieve emails matching a Gmail search query.

        Google allows about 100 full messages a minute per mailbox, so a message
        in ``known_ids`` is not downloaded again: it comes back as {"id": ...} only.
        """
        import asyncio
        loop = asyncio.get_event_loop()
        try:
            return await loop.run_in_executor(None, self._fetch_emails, query, max_results, known_ids)
        except Exception as exc:
            log.warning("Gmail read failed: %s", failure_reason(exc))
            raise

    async def count_emails(self, query: str, up_to: int) -> int:
        """How many emails match, without downloading any."""
        import asyncio

        def count() -> int:
            found: set[str] = set()
            token = None
            while len(found) < up_to:
                page = self._get_service().users().messages().list(
                    userId="me", q=query, maxResults=up_to - len(found),
                    **({"pageToken": token} if token else {})).execute(num_retries=RETRIES)
                refs = page.get("messages") if isinstance(page, dict) else None
                next_token = page.get("nextPageToken") if isinstance(page, dict) else None
                if refs is None and isinstance(page, dict) and page.get("resultSizeEstimate") == 0 and not next_token:
                    refs = []
                if not isinstance(refs, list):
                    raise ValueError("Gmail messages response missing message results")
                before = len(found)
                found.update(str(ref["id"]) for ref in refs)
                if not next_token:
                    break
                if len(found) == before:   # a page that adds nothing would loop forever
                    raise ValueError("Gmail messages pagination stalled")
                token = next_token
            return min(len(found), up_to)
        try:
            return await asyncio.to_thread(count)
        except Exception as exc:
            log.warning("Gmail count failed: %s", failure_reason(exc))
            raise

    def _fetch_emails(self, query: str, max_results: int, known_ids: Collection[str] = ()) -> list[dict]:
        if max_results <= 0:
            raise ValueError("max_results must be positive")
        service = self._get_service()
        emails = []
        seen_ids: set[str] = set()
        seen_tokens: set[str] = set()
        next_token = None
        while len(emails) < max_results:
            params = {"userId": "me", "q": query, "maxResults": min(max_results - len(emails), 500)}
            if next_token:
                params["pageToken"] = next_token
            result = service.users().messages().list(**params).execute(num_retries=RETRIES)
            if not isinstance(result, dict):
                raise ValueError("Gmail messages response must be a mapping")
            refs = result.get("messages")
            if refs is None:
                if result.get("resultSizeEstimate") == 0 and not result.get("nextPageToken"):
                    refs = []
                else:
                    raise ValueError("Gmail messages response missing message results")
            if not isinstance(refs, list):
                raise ValueError("Gmail messages response has invalid message results")

            for ref in refs[: max_results - len(emails)]:
                ref_id = ref.get("id") if isinstance(ref, dict) else None
                if not isinstance(ref_id, str) or not ref_id:
                    raise ValueError("Gmail message reference missing id")
                if ref_id in seen_ids:
                    raise ValueError("Gmail pages contain duplicate message id")
                seen_ids.add(ref_id)
                if ref_id in known_ids:
                    emails.append({"id": ref_id})
                    continue
                if ref_id in self._already_read:
                    emails.append(dict(self._already_read[ref_id]))
                    continue
                try:
                    msg = service.users().messages().get(
                        userId="me", id=ref_id, format="full"
                    ).execute(num_retries=RETRIES)
                    if not isinstance(msg, dict) or msg.get("id") != ref_id:
                        raise ValueError("Gmail message source identity mismatch")
                    headers = {
                        h["name"].lower(): h["value"]
                        for h in msg.get("payload", {}).get("headers", [])
                    }
                    emails.append({
                        "id": msg["id"],
                        "thread_id": msg.get("threadId"),
                        "message_id": headers.get("message-id"),
                        "from": headers.get("from", ""),
                        "to": headers.get("to", ""),
                        "subject": headers.get("subject", ""),
                        "date": headers.get("date", ""),
                        "snippet": msg.get("snippet", ""),
                        "labels": msg.get("labelIds", []),
                        "body_preview": self._extract_body(msg)[:500],
                    })
                    self._already_read[ref_id] = dict(emails[-1])
                except Exception:
                    # Never hide a partial mailbox read or log message PII.
                    log.warning("Gmail message retrieval failed")
                    raise

            new_token = result.get("nextPageToken")
            if len(emails) >= max_results or not new_token:
                break
            if not refs or not isinstance(new_token, str) or new_token in seen_tokens:
                raise ValueError("Gmail messages pagination stalled or repeated token")
            seen_tokens.add(new_token)
            next_token = new_token

        return emails

    def _extract_body(self, message: dict) -> str:
        """Extract plain-text body from a Gmail message."""
        payload = message.get("payload", {})

        def _get_text(part: dict) -> Optional[str]:
            if part.get("mimeType") == "text/plain":
                data = part.get("body", {}).get("data", "")
                if data:
                    return base64.urlsafe_b64decode(data + "==").decode("utf-8", errors="ignore")
            for sub in part.get("parts", []):
                result = _get_text(sub)
                if result:
                    return result
            return None

        return _get_text(payload) or ""

    async def create_draft(self, to: str, subject: str, body: str) -> dict:
        """
        Create a Gmail draft (does NOT send it).
        User must explicitly click Send after reviewing.
        """
        import asyncio
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self._create_draft_sync, to, subject, body)

    def _create_draft_sync(self, to: str, subject: str, body: str) -> dict:
        service = self._get_service()
        msg = MIMEText(body)
        msg["to"] = to
        msg["subject"] = subject
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()

        draft = service.users().drafts().create(
            userId="me", body={"message": {"raw": raw}}
        ).execute()
        return {"draft_id": draft["id"], "status": "created"}

    async def mark_as_read(self, email_id: str) -> None:
        """Remove the UNREAD label from a Gmail message."""
        import asyncio
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, self._mark_as_read_sync, email_id)

    def _mark_as_read_sync(self, email_id: str) -> None:
        service = self._get_service()
        service.users().messages().modify(
            userId="me",
            id=email_id,
            body={"removeLabelIds": ["UNREAD"]},
        ).execute()

    async def send_approved_email(self, to: str, subject: str, body: str) -> dict:
        """
        Send an email. ONLY call this after the action engine has confirmed
        DRAFT_AND_WAIT approval from the user.
        """
        import asyncio
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self._send_sync, to, subject, body)

    def _send_sync(self, to: str, subject: str, body: str) -> dict:
        service = self._get_service()
        msg = MIMEText(body)
        msg["to"] = to
        msg["subject"] = subject
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()

        sent = service.users().messages().send(
            userId="me", body={"raw": raw}
        ).execute()
        return {"message_id": sent["id"], "status": "sent"}
