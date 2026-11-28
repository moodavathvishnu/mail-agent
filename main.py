from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from analyzer import HybridOfferAnalyzer, OfferAnalysisResult
from config import AgentConfig
from mail_client import EmailMessage, GmailOAuthMailClient, IMAPMailClient
from notifier import OfferNotifier, send_telegram_message, send_windows_toast
from public_server import PublicOfferService


class OfferWatcherAgent:
    """Polls an IMAP mailbox, analyzes new emails, and notifies on job offers."""

    def __init__(
        self,
        config: AgentConfig,
        mail_client: IMAPMailClient | GmailOAuthMailClient,
        analyzer: HybridOfferAnalyzer,
        notifier: OfferNotifier,
        dry_run: bool = False,
    ) -> None:
        self.config = config
        self.mail_client = mail_client
        self.analyzer = analyzer
        self.notifier = notifier
        self.dry_run = dry_run
        self.seen_keys: set[str] = self._load_seen()

    def _load_seen(self) -> set[str]:
        if not self.config.state_file.exists():
            return set()
        try:
            data = json.loads(self.config.state_file.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return set(str(x) for x in data)
        except Exception:
            pass
        return set()

    def _save_seen(self) -> None:
        if self.dry_run:
            return
        self.config.state_file.parent.mkdir(parents=True, exist_ok=True)
        # Keep the most recent 2000 keys to prevent unbounded growth
        trimmed = list(self.seen_keys)[-2000:]
        self.config.state_file.write_text(json.dumps(trimmed, indent=2), encoding="utf-8")

    def run_once(self) -> list[tuple[EmailMessage, OfferAnalysisResult]]:
        emails = self.mail_client.fetch_recent(
            unread_only=self.config.unread_only,
            limit=self.config.max_emails_per_scan,
        )
        detected: list[tuple[EmailMessage, OfferAnalysisResult]] = []

        for email_msg in emails:
            key = email_msg.unique_key
            if key in self.seen_keys:
                continue

            result = self.analyzer.analyze(email_msg)
            self.seen_keys.add(key)

            if result.is_offer:
                detected.append((email_msg, result))
                if self.dry_run:
                    print(
                        f"[DRY-RUN OFFER] {email_msg.subject} | "
                        f"company={result.company} | conf={result.confidence}"
                    )
                else:
                    self.notifier.notify(email_msg, result)

        self._save_seen()
        return detected

    def run_forever(self) -> None:
        print(
            f"Starting Job Offer Mail Agent for {self.config.email_address} "
            f"(polling every {self.config.poll_interval_seconds}s)..."
        )
        try:
            while True:
                try:
                    found = self.run_once()
                    if not found:
                        print(".", end="", flush=True)
                except Exception as exc:
                    print(f"\n[WARN] Poll cycle failed: {exc}", file=sys.stderr)
                time.sleep(self.config.poll_interval_seconds)
        except KeyboardInterrupt:
            print("\nAgent stopped by user.")


def build_agent(config: AgentConfig, dry_run: bool = False) -> OfferWatcherAgent:
    config.validate_mail_credentials()
    if config.use_gmail_oauth:
        assert config.gmail_oauth_client_id and config.gmail_oauth_client_secret
        mail_client: IMAPMailClient | GmailOAuthMailClient = GmailOAuthMailClient(
            client_id=config.gmail_oauth_client_id,
            client_secret=config.gmail_oauth_client_secret,
            token_file=config.gmail_token_file,
            mailbox=config.mailbox,
        )
    else:
        mail_client = IMAPMailClient(
            host=config.imap_host,
            port=config.imap_port,
            email_address=config.email_address,
            password=config.email_password,
            mailbox=config.mailbox,
        )
    analyzer = HybridOfferAnalyzer(
        gemini_api_key=config.gemini_api_key,
        gemini_model=config.gemini_model,
        min_confidence=config.min_confidence,
    )
    notifier = OfferNotifier(
        log_file=config.log_file,
        telegram_bot_token=config.telegram_bot_token,
        telegram_chat_id=config.telegram_chat_id,
    )
    return OfferWatcherAgent(
        config=config,
        mail_client=mail_client,
        analyzer=analyzer,
        notifier=notifier,
        dry_run=dry_run,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Monitor email for job offer letters.")
    parser.add_argument("--once", action="store_true", help="Run a single scan and exit.")
    parser.add_argument("--dry-run", action="store_true", help="Do not send toasts or save state.")
    parser.add_argument(
        "--test-notify",
        action="store_true",
        help="Send a test notification (Windows toast + Telegram if configured) and exit.",
    )
    parser.add_argument(
        "--auth-gmail",
        action="store_true",
        help="Authorize Gmail API OAuth2 in your browser and save the token, then exit.",
    )
    parser.add_argument(
        "--serve",
        action="store_true",
        help="Run the public multi-user Telegram bot + Gmail OAuth web server.",
    )
    args = parser.parse_args()

    if args.serve:
        config = AgentConfig.from_env()
        PublicOfferService(config).serve_forever()
        return 0

    if args.auth_gmail:
        config = AgentConfig.from_env()
        if not config.use_gmail_oauth:
            print("Missing GMAIL_OAUTH_CLIENT_ID or GMAIL_OAUTH_CLIENT_SECRET in .env.")
            return 1
        assert config.gmail_oauth_client_id and config.gmail_oauth_client_secret
        client = GmailOAuthMailClient(
            client_id=config.gmail_oauth_client_id,
            client_secret=config.gmail_oauth_client_secret,
            token_file=config.gmail_token_file,
            mailbox=config.mailbox,
        )
        client.authorize()
        print(f"Gmail OAuth token saved to {config.gmail_token_file}")
        return 0

    if args.test_notify:
        config = AgentConfig.from_env()
        toast_ok = send_windows_toast(
            "Job Offer Agent Test",
            "Notifications are working! You will be alerted when an offer letter arrives.",
        )
        print("Windows toast sent." if toast_ok else "Failed to send Windows toast notification.")

        tg_ok: bool | None = None
        if config.telegram_bot_token and config.telegram_chat_id:
            tg_ok = send_telegram_message(
                config.telegram_bot_token,
                config.telegram_chat_id,
                "Job Offer Agent Test\nTelegram notifications are working! You will be alerted when an offer letter arrives.",
            )
            print("Telegram notification sent." if tg_ok else "Failed to send Telegram notification.")
        else:
            print("Telegram notification skipped (TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not set).")

        return 0 if (toast_ok or bool(tg_ok)) else 1

    config = AgentConfig.from_env()
    agent = build_agent(config, dry_run=args.dry_run)

    if args.once:
        matches = agent.run_once()
        print(f"Scan complete. Job offers detected: {len(matches)}")
        return 0

    agent.run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
