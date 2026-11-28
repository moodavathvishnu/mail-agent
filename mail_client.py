from __future__ import annotations

import base64
import email
import imaplib
import io
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass, field
from email.header import decode_header
from email.message import Message
from html import unescape
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

try:
    from pypdf import PdfReader
except ImportError:  # pragma: no cover - optional fallback
    PdfReader = None


@dataclass
class EmailMessage:
    uid: str
    message_id: str
    subject: str
    sender: str
    date: str
    body_text: str
    attachment_names: list[str] = field(default_factory=list)
    attachment_texts: list[str] = field(default_factory=list)

    @property
    def unique_key(self) -> str:
        return self.message_id or f"uid:{self.uid}"


def _decode_mime_header(value: str | None) -> str:
    if not value:
        return ""
    parts: list[str] = []
    for chunk, encoding in decode_header(value):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(encoding or "utf-8", errors="replace"))
        else:
            parts.append(chunk)
    return "".join(parts).strip()


def _strip_html(html: str) -> str:
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<[^>]+>", " ", text)
    text = unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _extract_pdf_text(payload: bytes, max_pages: int = 3) -> str:
    if PdfReader is None or not payload:
        return ""
    try:
        reader = PdfReader(io.BytesIO(payload))
        pages = []
        for page in reader.pages[:max_pages]:
            pages.append(page.extract_text() or "")
        return "\n".join(pages).strip()
    except Exception:
        return ""


def parse_email_message(uid: str, raw_bytes: bytes) -> EmailMessage:
    msg: Message = email.message_from_bytes(raw_bytes)
    subject = _decode_mime_header(msg.get("Subject"))
    sender = _decode_mime_header(msg.get("From"))
    date = _decode_mime_header(msg.get("Date"))
    message_id = (msg.get("Message-ID") or "").strip()

    plain_parts: list[str] = []
    html_parts: list[str] = []
    attachment_names: list[str] = []
    attachment_texts: list[str] = []

    if msg.is_multipart():
        for part in msg.walk():
            content_disposition = (part.get("Content-Disposition") or "").lower()
            content_type = (part.get_content_type() or "").lower()
            filename = _decode_mime_header(part.get_filename())

            if filename or "attachment" in content_disposition:
                if filename:
                    attachment_names.append(filename)
                if filename.lower().endswith(".pdf") or content_type == "application/pdf":
                    payload = part.get_payload(decode=True) or b""
                    pdf_text = _extract_pdf_text(payload)
                    if pdf_text:
                        attachment_texts.append(pdf_text[:4000])
                continue

            payload = part.get_payload(decode=True)
            if payload is None:
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")

            if content_type == "text/plain":
                plain_parts.append(decoded)
            elif content_type == "text/html":
                html_parts.append(decoded)
    else:
        payload = msg.get_payload(decode=True) or b""
        charset = msg.get_content_charset() or "utf-8"
        decoded = payload.decode(charset, errors="replace")
        if msg.get_content_type() == "text/html":
            html_parts.append(decoded)
        else:
            plain_parts.append(decoded)

    body_text = "\n".join(plain_parts).strip()
    if not body_text and html_parts:
        body_text = _strip_html("\n".join(html_parts))

    return EmailMessage(
        uid=uid,
        message_id=message_id,
        subject=subject,
        sender=sender,
        date=date,
        body_text=body_text[:12000],
        attachment_names=attachment_names,
        attachment_texts=attachment_texts,
    )


class IMAPMailClient:
    """Read-only IMAP client that fetches recent or unread emails."""

    def __init__(
        self,
        host: str,
        port: int,
        email_address: str,
        password: str,
        mailbox: str = "INBOX",
        timeout: float = 30.0,
        max_retries: int = 3,
    ) -> None:
        self.host = host
        self.port = port
        self.email_address = email_address
        self.password = password
        self.mailbox = mailbox
        self.timeout = timeout
        self.max_retries = max(1, max_retries)

    def fetch_recent(self, unread_only: bool = True, limit: int = 25) -> list[EmailMessage]:
        """Fetch recent emails, retrying on transient socket/IMAP disconnects."""
        last_exc: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                return self._fetch_recent_once(unread_only=unread_only, limit=limit)
            except (imaplib.IMAP4.abort, OSError, TimeoutError) as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    time.sleep(2 * attempt)
        assert last_exc is not None
        raise last_exc

    def _fetch_recent_once(self, unread_only: bool = True, limit: int = 25) -> list[EmailMessage]:
        criteria = "UNSEEN" if unread_only else "ALL"
        messages: list[EmailMessage] = []

        conn = imaplib.IMAP4_SSL(self.host, self.port, timeout=self.timeout)
        try:
            conn.login(self.email_address, self.password)
            status, _ = conn.select(self.mailbox, readonly=True)
            if status != "OK":
                raise RuntimeError(f"Failed to open mailbox '{self.mailbox}'")

            status, data = conn.uid("search", None, criteria)
            if status != "OK" or not data or not data[0]:
                return []

            uids = data[0].split()
            if limit > 0:
                uids = uids[-limit:]

            for uid_bytes in uids:
                uid = uid_bytes.decode("ascii", errors="ignore")
                fetch_status, msg_data = conn.uid("fetch", uid_bytes, "(BODY.PEEK[])")
                if fetch_status != "OK" or not msg_data:
                    continue
                for item in msg_data:
                    if isinstance(item, tuple) and len(item) >= 2:
                        messages.append(parse_email_message(uid, item[1]))
                        break
        finally:
            try:
                conn.logout()
            except Exception:
                pass

        return messages


class _OAuthCallbackHandler(BaseHTTPRequestHandler):
    """Captures the OAuth2 authorization code from Google's loopback redirect."""

    auth_code: str | None = None
    auth_error: str | None = None

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)
        if "code" in params:
            type(self).auth_code = params["code"][0]
            body = b"<html><body><h2>Gmail connected!</h2><p>You can close this tab and return to the terminal.</p></body></html>"
            self.send_response(200)
        else:
            type(self).auth_error = params.get("error", ["unknown_error"])[0]
            body = f"<html><body><h2>Authorization failed</h2><p>{type(self).auth_error}</p></body></html>".encode("utf-8")
            self.send_response(400)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


class GmailOAuthMailClient:
    """Read-only Gmail API client authenticated via Google OAuth2."""

    SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
    AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
    TOKEN_URL = "https://oauth2.googleapis.com/token"
    API_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        token_file: Path | None = None,
        mailbox: str = "INBOX",
        timeout: float = 30.0,
        token_data: dict | None = None,
        on_token_update: object | None = None,
    ) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.token_file = token_file
        self.mailbox = mailbox
        self.timeout = timeout
        self._token_data = dict(token_data) if token_data else None
        self._on_token_update = on_token_update

    def _save_token(self, token_data: dict) -> None:
        self._token_data = dict(token_data)
        if callable(self._on_token_update):
            self._on_token_update(token_data)
        if self.token_file is not None:
            self.token_file.parent.mkdir(parents=True, exist_ok=True)
            self.token_file.write_text(json.dumps(token_data, indent=2), encoding="utf-8")

    def _load_token(self) -> dict | None:
        if self._token_data is not None:
            return self._token_data
        if self.token_file is None or not self.token_file.exists():
            return None
        try:
            return json.loads(self.token_file.read_text(encoding="utf-8"))
        except Exception:
            return None

    def _post_token(self, form_data: dict[str, str]) -> dict:
        encoded = urllib.parse.urlencode(form_data).encode("utf-8")
        req = urllib.request.Request(
            self.TOKEN_URL,
            data=encoded,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def authorize(self) -> dict:
        """Run the local browser OAuth2 consent flow and persist tokens."""
        _OAuthCallbackHandler.auth_code = None
        _OAuthCallbackHandler.auth_error = None

        server = HTTPServer(("127.0.0.1", 0), _OAuthCallbackHandler)
        server.timeout = 180
        port = server.server_address[1]
        redirect_uri = f"http://127.0.0.1:{port}"

        query = urllib.parse.urlencode(
            {
                "client_id": self.client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": self.SCOPE,
                "access_type": "offline",
                "prompt": "consent",
            }
        )
        auth_url = f"{self.AUTH_URL}?{query}"
        print(f"\nAuthorize Gmail access by opening this URL:\n{auth_url}\n")
        webbrowser.open(auth_url)

        try:
            server.handle_request()
        finally:
            server.server_close()

        if _OAuthCallbackHandler.auth_error:
            raise RuntimeError(f"Google OAuth failed: {_OAuthCallbackHandler.auth_error}")
        if not _OAuthCallbackHandler.auth_code:
            raise TimeoutError("Timed out waiting for Google OAuth callback.")

        token_resp = self._post_token(
            {
                "code": _OAuthCallbackHandler.auth_code,
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            }
        )
        token_data = {
            "access_token": token_resp["access_token"],
            "refresh_token": token_resp.get("refresh_token"),
            "expires_at": time.time() + int(token_resp.get("expires_in", 3600)),
        }
        self._save_token(token_data)
        return token_data

    def _refresh_access_token(self, refresh_token: str) -> dict:
        token_resp = self._post_token(
            {
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            }
        )
        token_data = {
            "access_token": token_resp["access_token"],
            "refresh_token": token_resp.get("refresh_token", refresh_token),
            "expires_at": time.time() + int(token_resp.get("expires_in", 3600)),
        }
        self._save_token(token_data)
        return token_data

    def _get_access_token(self, force_refresh: bool = False) -> str:
        token_data = self._load_token()
        if not token_data:
            token_data = self.authorize()
            return token_data["access_token"]

        if not force_refresh and token_data.get("access_token") and token_data.get("expires_at", 0) > time.time() + 60:
            return token_data["access_token"]

        if token_data.get("refresh_token"):
            try:
                refreshed = self._refresh_access_token(token_data["refresh_token"])
                return refreshed["access_token"]
            except urllib.error.HTTPError:
                pass

        token_data = self.authorize()
        return token_data["access_token"]

    def _api_get(self, path: str, params: dict[str, str | int] | None = None) -> dict:
        url = f"{self.API_BASE}/{path}"
        if params:
            url = f"{url}?{urllib.parse.urlencode(params)}"

        for attempt in range(2):
            token = self._get_access_token(force_refresh=(attempt == 1))
            req = urllib.request.Request(
                url,
                headers={"Authorization": f"Bearer {token}"},
                method="GET",
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code == 401 and attempt == 0:
                    continue
                raise
        raise RuntimeError("Failed to call Gmail API after token refresh.")

    def fetch_recent(self, unread_only: bool = True, limit: int = 25) -> list[EmailMessage]:
        params: dict[str, str | int] = {"maxResults": max(1, limit)}
        if self.mailbox.upper() == "INBOX":
            params["labelIds"] = "INBOX"
        if unread_only:
            params["q"] = "is:unread"

        listing = self._api_get("messages", params=params)
        refs = listing.get("messages", [])
        if not refs:
            return []

        messages: list[EmailMessage] = []
        for ref in reversed(refs):
            msg_id = ref["id"]
            msg_json = self._api_get(f"messages/{msg_id}", params={"format": "raw"})
            raw_b64 = msg_json.get("raw")
            if not raw_b64:
                continue
            raw_bytes = base64.urlsafe_b64decode(raw_b64.encode("ascii"))
            messages.append(parse_email_message(msg_id, raw_bytes))
        return messages

    def exchange_code(self, code: str, redirect_uri: str) -> dict:
        """Exchange a web OAuth2 authorization code for tokens."""
        token_resp = self._post_token(
            {
                "code": code,
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            }
        )
        token_data = {
            "access_token": token_resp["access_token"],
            "refresh_token": token_resp.get("refresh_token"),
            "expires_at": time.time() + int(token_resp.get("expires_in", 3600)),
        }
        self._save_token(token_data)
        return token_data

    def fetch_profile_email(self) -> str | None:
        """Return the authenticated Gmail address."""
        profile = self._api_get("profile")
        return profile.get("emailAddress")
