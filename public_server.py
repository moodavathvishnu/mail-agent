from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import mimetypes
import os
import secrets
import signal
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from analyzer import HybridOfferAnalyzer
from config import AgentConfig
from mail_client import GmailOAuthMailClient
from notifier import format_offer_telegram_message, send_telegram_message
from user_store import PendingLink, UserRecord, UserStore

STATIC_DIR = Path(__file__).resolve().parent / "static"
WEB_DIST_DIR = Path(__file__).resolve().parent / "web" / "dist"


def sign_state(subject: str, secret: str) -> str:
    """Create an HMAC-signed OAuth state token bound to a subject ('web' or chat_id)."""
    payload = f"{subject}:{int(time.time())}".encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()[:24]
    raw = f"{payload.decode('utf-8')}:{sig}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def verify_state(token: str, secret: str, max_age_seconds: int = 1800) -> str | None:
    """Verify an HMAC-signed state token and return subject if valid."""
    try:
        padded = token + "=" * (-len(token) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        subject, ts_str, sig = decoded.rsplit(":", 2)
        payload = f"{subject}:{ts_str}".encode("utf-8")
        expected = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()[:24]
        if not hmac.compare_digest(sig, expected):
            return None
        if time.time() - int(ts_str) > max_age_seconds:
            return None
        return subject
    except Exception:
        return None


def _error_page(title: str, heading: str, message: str) -> bytes:
    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)}</title>
  <style>
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Segoe UI", sans-serif;
      background: #000; color: #f5f5f7; margin: 0; padding: 40px 20px;
      min-height: 100vh; display: flex; align-items: center; justify-content: center;
    }}
    .card {{
      max-width: 460px; width: 100%; background: rgba(28, 28, 30, 0.78);
      border: 1px solid rgba(255,255,255,0.1); border-radius: 24px; padding: 32px;
    }}
    h1 {{ margin: 0 0 12px; font-size: 1.5rem; letter-spacing: -0.025em; }}
    p {{ color: #a1a1a6; line-height: 1.6; }}
    a {{
      display: inline-block; margin-top: 16px; padding: 12px 22px; border-radius: 980px;
      background: #f5f5f7; color: #000; font-weight: 600; text-decoration: none;
    }}
  </style>
</head>
<body>
  <div class="card">
    <h1>{html.escape(heading)}</h1>
    <p>{html.escape(message)}</p>
    <a href="/">Back to MailSaathi</a>
  </div>
</body>
</html>"""
    return page.encode("utf-8")


class _ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"
    daemon_threads = True


class PublicOfferService:
    """Multi-user Gmail-first OAuth + Telegram bot service."""

    def __init__(self, config: AgentConfig) -> None:
        if not config.telegram_bot_token:
            raise ValueError("Missing TELEGRAM_BOT_TOKEN in .env.")
        if not config.use_gmail_oauth:
            raise ValueError("Missing GMAIL_OAUTH_CLIENT_ID or GMAIL_OAUTH_CLIENT_SECRET in .env.")

        self.config = config
        self.bot_token = config.telegram_bot_token
        self.client_id = config.gmail_oauth_client_id or ""
        self.client_secret = config.gmail_oauth_client_secret or ""
        self.store = UserStore(config.users_file)
        self.analyzer = HybridOfferAnalyzer(
            gemini_api_key=config.gemini_api_key,
            gemini_model=config.gemini_model,
            min_confidence=config.min_confidence,
        )
        self._stop_event = threading.Event()

    @property
    def redirect_uri(self) -> str:
        return f"{self.config.public_base_url}/oauth/callback"

    def build_connect_url(self, chat_id: str) -> str:
        token = sign_state(chat_id, self.config.oauth_state_secret)
        return f"{self.config.public_base_url}/connect?token={urllib.parse.quote(token)}"

    def build_google_auth_url(self, state_token: str) -> str:
        query = urllib.parse.urlencode(
            {
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
                "response_type": "code",
                "scope": GmailOAuthMailClient.SCOPE,
                "access_type": "offline",
                "prompt": "consent",
                "state": state_token,
            }
        )
        return f"{GmailOAuthMailClient.AUTH_URL}?{query}"

    def _make_client_for_user(self, record: UserRecord) -> GmailOAuthMailClient:
        def _on_token_update(new_token: dict) -> None:
            record.access_token = new_token.get("access_token")
            if new_token.get("refresh_token"):
                record.refresh_token = new_token["refresh_token"]
            record.expires_at = float(new_token.get("expires_at", 0.0))
            self.store.upsert(record)

        return GmailOAuthMailClient(
            client_id=self.client_id,
            client_secret=self.client_secret,
            mailbox=self.config.mailbox,
            token_data={
                "access_token": record.access_token,
                "refresh_token": record.refresh_token,
                "expires_at": record.expires_at,
            },
            on_token_update=_on_token_update,
        )

    def scan_user(self, record: UserRecord) -> int:
        client = self._make_client_for_user(record)
        emails = client.fetch_recent(
            unread_only=self.config.unread_only,
            limit=self.config.max_emails_per_scan,
        )
        seen = set(record.seen_keys)
        offers_found = 0

        for email_msg in emails:
            key = email_msg.unique_key
            if key in seen:
                continue
            seen.add(key)
            record.seen_keys.append(key)

            result = self.analyzer.analyze(email_msg)
            if result.is_offer:
                offers_found += 1
                send_telegram_message(
                    self.bot_token,
                    record.chat_id,
                    format_offer_telegram_message(email_msg, result),
                )

        record.last_scan_at = datetime.now().isoformat(timespec="seconds")
        self.store.upsert(record)
        return offers_found

    def get_session_status(self, session_token: str | None) -> dict:
        base = {
            "connected_count": len(self.store.list_connected()),
            "bot_username": self.config.telegram_bot_username,
            "step": "connect_gmail",
            "email": None,
            "telegram_link_url": None,
            "last_scan_at": None,
        }
        if not session_token:
            return base

        user = self.store.get_by_session(session_token)
        if user:
            base.update(
                {
                    "step": "active",
                    "email": user.email_address,
                    "last_scan_at": user.last_scan_at,
                }
            )
            return base

        pending = self.store.get_pending(session_token)
        if pending:
            base.update(
                {
                    "step": "link_telegram",
                    "email": pending.email_address,
                    "telegram_link_url": f"https://t.me/{self.config.telegram_bot_username}?start=link_{pending.link_token}",
                }
            )
        return base

    def handle_telegram_command(self, chat_id: str, text: str) -> None:
        parts = text.strip().split()
        cmd = parts[0].lower() if parts else ""
        arg = parts[1] if len(parts) > 1 else ""

        if cmd == "/start" and arg.startswith("link_"):
            link_token = arg[len("link_") :]
            record = self.store.bind_pending_to_chat(link_token, chat_id)
            if record:
                send_telegram_message(
                    self.bot_token,
                    chat_id,
                    f"Connected! Gmail ({record.email_address or 'your account'}) is now linked to your Telegram.\n\n"
                    "Job offer alerts are active. Send /scan to test right now, /status anytime, or /disconnect to stop.",
                )
                return

        if cmd in ("/start", "/connect", "/help"):
            connect_url = self.build_connect_url(chat_id)
            msg = (
                "Welcome to MailSaathi Job & Offer Watcher!\n\n"
                "Connect your Gmail (read-only) to get instant Telegram alerts for offer letters, "
                "application submissions, interviews, and job updates.\n\n"
                "Commands:\n"
                "/start - Connect or reconnect Gmail\n"
                "/status - Check your connection status\n"
                "/scan - Scan your inbox now\n"
                "/disconnect - Stop monitoring and remove your token"
            )
            send_telegram_message(
                self.bot_token,
                chat_id,
                msg,
                reply_markup={"inline_keyboard": [[{"text": "Connect Gmail", "url": connect_url}]]},
            )
        elif cmd == "/status":
            rec = self.store.get(chat_id)
            if not rec:
                send_telegram_message(self.bot_token, chat_id, "Not connected yet. Send /start to connect your Gmail.")
                return
            send_telegram_message(
                self.bot_token,
                chat_id,
                f"Connected Gmail: {rec.email_address or 'unknown'}\n"
                f"Connected at: {rec.connected_at}\n"
                f"Last scan: {rec.last_scan_at or 'pending'}",
            )
        elif cmd == "/scan":
            rec = self.store.get(chat_id)
            if not rec:
                send_telegram_message(self.bot_token, chat_id, "Not connected yet. Send /start to connect your Gmail.")
                return
            try:
                count = self.scan_user(rec)
                send_telegram_message(
                    self.bot_token,
                    chat_id,
                    f"Scan complete for {rec.email_address or 'your inbox'}. New job offers detected: {count}",
                )
            except Exception as exc:
                send_telegram_message(self.bot_token, chat_id, f"Scan failed: {exc}")
        elif cmd == "/disconnect":
            removed = self.store.delete(chat_id)
            msg = "Disconnected and removed your Gmail token." if removed else "No active Gmail connection found."
            send_telegram_message(self.bot_token, chat_id, msg)

    def _telegram_loop(self) -> None:
        offset = 0
        while not self._stop_event.is_set():
            url = (
                f"https://api.telegram.org/bot{self.bot_token}/getUpdates"
                f"?timeout=25&offset={offset}"
            )
            try:
                with urllib.request.urlopen(url, timeout=35) as resp:
                    data = json.loads(resp.read().decode("utf-8", errors="replace"))
                for update in data.get("result", []):
                    offset = max(offset, int(update["update_id"]) + 1)
                    message = update.get("message") or {}
                    chat = message.get("chat") or {}
                    chat_id = chat.get("id")
                    text = message.get("text") or ""
                    if chat_id is not None and text.startswith("/"):
                        self.handle_telegram_command(str(chat_id), text)
            except Exception as exc:
                print(f"[WARN] Telegram poll error: {exc}", file=sys.stderr)
                self._stop_event.wait(3)

    def _mail_poll_loop(self) -> None:
        while not self._stop_event.is_set():
            for rec in self.store.list_connected():
                if self._stop_event.is_set():
                    break
                try:
                    self.scan_user(rec)
                except Exception as exc:
                    print(f"[WARN] Mail scan failed for chat {rec.chat_id}: {exc}", file=sys.stderr)
            self._stop_event.wait(self.config.poll_interval_seconds)

    def _make_handler(self):
        service = self

        class Handler(BaseHTTPRequestHandler):
            def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-cache")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
                self.end_headers()
                self.wfile.write(body)

            def _send_json(self, status: int, payload: dict) -> None:
                self._send_bytes(
                    status,
                    "application/json; charset=utf-8",
                    json.dumps(payload).encode("utf-8"),
                )

            def _read_json(self) -> dict:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0:
                    return {}
                if length > 16384:
                    raise ValueError("Payload too large")
                raw = self.rfile.read(length)
                return json.loads(raw.decode("utf-8"))

            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                params = urllib.parse.parse_qs(parsed.query)

                if parsed.path in ("/", "/privacy", "/terms"):
                    dist_index = WEB_DIST_DIR / "index.html"
                    if dist_index.exists():
                        self._send_bytes(200, "text/html; charset=utf-8", dist_index.read_bytes())
                        return
                    fallback = {"/": "index.html", "/privacy": "privacy.html", "/terms": "terms.html"}[parsed.path]
                    self._send_bytes(200, "text/html; charset=utf-8", (STATIC_DIR / fallback).read_bytes())
                    return

                if parsed.path.startswith("/assets/"):
                    rel = parsed.path.lstrip("/")
                    asset_file = (WEB_DIST_DIR / rel).resolve()
                    if asset_file.is_file() and str(asset_file).startswith(str(WEB_DIST_DIR.resolve())):
                        ctype, _ = mimetypes.guess_type(str(asset_file))
                        self._send_bytes(200, ctype or "application/octet-stream", asset_file.read_bytes())
                        return

                if parsed.path == "/healthz":
                    self._send_json(200, {"ok": True, "connected_users": len(service.store.list_connected())})
                    return

                if parsed.path == "/static/app.js":
                    js_file = STATIC_DIR / "app.js"
                    self._send_bytes(200, "application/javascript; charset=utf-8", js_file.read_bytes())
                    return

                if parsed.path == "/api/status":
                    session = params.get("session", [None])[0]
                    self._send_json(200, service.get_session_status(session))
                    return

                if parsed.path == "/connect":
                    token = params.get("token", [""])[0]
                    if token:
                        chat_id = verify_state(token, service.config.oauth_state_secret)
                        if not chat_id:
                            self._send_bytes(
                                400,
                                "text/html; charset=utf-8",
                                _error_page("Invalid Link", "Link Expired", "Please try connecting again from MailSaathi."),
                            )
                            return
                        state_token = token
                    else:
                        state_token = sign_state("web", service.config.oauth_state_secret)

                    self.send_response(302)
                    self.send_header("Location", service.build_google_auth_url(state_token))
                    self.end_headers()
                    return

                if parsed.path == "/oauth/callback":
                    if "error" in params:
                        self._send_bytes(
                            400,
                            "text/html; charset=utf-8",
                            _error_page("Authorization Cancelled", "Authorization Failed", f"Google returned: {params['error'][0]}"),
                        )
                        return

                    code = params.get("code", [""])[0]
                    state = params.get("state", [""])[0]
                    subject = verify_state(state, service.config.oauth_state_secret)
                    if not code or not subject:
                        self._send_bytes(
                            400,
                            "text/html; charset=utf-8",
                            _error_page("Invalid Callback", "Session Expired", "Please return to MailSaathi and click Connect Gmail again."),
                        )
                        return

                    try:
                        client = GmailOAuthMailClient(
                            client_id=service.client_id,
                            client_secret=service.client_secret,
                            mailbox=service.config.mailbox,
                        )
                        token_data = client.exchange_code(code, service.redirect_uri)
                        email_addr = client.fetch_profile_email()
                        session_token = secrets.token_urlsafe(16)

                        if subject == "web":
                            service.store.save_pending(
                                PendingLink(
                                    link_token=session_token,
                                    email_address=email_addr,
                                    access_token=token_data.get("access_token"),
                                    refresh_token=token_data.get("refresh_token"),
                                    expires_at=float(token_data.get("expires_at", 0.0)),
                                )
                            )
                        else:
                            existing = service.store.get(subject)
                            record = UserRecord(
                                chat_id=subject,
                                email_address=email_addr,
                                access_token=token_data.get("access_token"),
                                refresh_token=token_data.get("refresh_token") or (existing.refresh_token if existing else None),
                                expires_at=float(token_data.get("expires_at", 0.0)),
                                seen_keys=existing.seen_keys if existing else [],
                                session_token=session_token,
                            )
                            service.store.upsert(record)
                            send_telegram_message(
                                service.bot_token,
                                subject,
                                f"Gmail connected: {email_addr or 'your account'}\n"
                                "You will now receive instant alerts here when a job offer arrives.",
                            )

                        self.send_response(302)
                        self.send_header("Location", f"/?session={urllib.parse.quote(session_token)}")
                        self.end_headers()
                    except Exception as exc:
                        self._send_bytes(
                            500,
                            "text/html; charset=utf-8",
                            _error_page("Connection Error", "Failed to Connect Gmail", str(exc)),
                        )
                    return

                self._send_bytes(404, "text/html; charset=utf-8", _error_page("Not Found", "404", "Page not found."))

            def do_POST(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                try:
                    body = self._read_json()
                except Exception:
                    self._send_json(400, {"error": "Invalid JSON"})
                    return

                session = str(body.get("session") or "")
                user = service.store.get_by_session(session) if session else None
                if not user:
                    self._send_json(404, {"error": "Active session not found"})
                    return

                if parsed.path == "/api/scan":
                    try:
                        count = service.scan_user(user)
                        self._send_json(200, {"ok": True, "offers_found": count, "last_scan_at": user.last_scan_at})
                    except Exception as exc:
                        self._send_json(500, {"error": str(exc)})
                    return

                if parsed.path == "/api/disconnect":
                    service.store.delete(user.chat_id)
                    self._send_json(200, {"ok": True})
                    return

                self._send_json(404, {"error": "Not found"})

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

        return Handler

    def serve_forever(self) -> None:
        tg_thread = threading.Thread(target=self._telegram_loop, daemon=True)
        mail_thread = threading.Thread(target=self._mail_poll_loop, daemon=True)
        tg_thread.start()
        mail_thread.start()

        server = _ReusableThreadingHTTPServer(("0.0.0.0", self.config.server_port), self._make_handler())

        def _handle_sigterm(_signum, _frame) -> None:
            self._stop_event.set()
            threading.Thread(target=server.shutdown, daemon=True).start()

        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, _handle_sigterm)

        print(
            f"Public Offer Service running on http://0.0.0.0:{self.config.server_port}\n"
            f"Public base URL: {self.config.public_base_url}\n"
            f"OAuth redirect URI: {self.redirect_uri}\n"
            f"Telegram bot: @{self.config.telegram_bot_username}"
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nShutting down public server...")
        finally:
            self._stop_event.set()
            server.server_close()
