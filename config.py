from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv


def _load_env_files() -> None:
    """Load environment variables from agent/.env and workspace .env if present."""
    agent_dir = Path(__file__).resolve().parent
    workspace_dir = agent_dir.parent
    for env_path in (agent_dir / ".env", workspace_dir / ".env"):
        if env_path.exists():
            load_dotenv(env_path, override=False)


@dataclass(frozen=True)
class AgentConfig:
    imap_host: str
    imap_port: int
    email_address: str
    email_password: str
    mailbox: str
    poll_interval_seconds: int
    unread_only: bool
    max_emails_per_scan: int
    gemini_api_key: str | None
    gemini_model: str
    min_confidence: float
    state_file: Path
    log_file: Path
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    gmail_oauth_client_id: str | None = None
    gmail_oauth_client_secret: str | None = None
    gmail_token_file: Path = Path("gmail_token.json")
    public_base_url: str = "http://localhost:8765"
    server_port: int = 8765
    telegram_bot_username: str = "MailSaathibot"
    oauth_state_secret: str = "s2s-agent-dev-secret"
    users_file: Path = Path("users.json")

    @classmethod
    def from_env(cls) -> "AgentConfig":
        _load_env_files()
        agent_dir = Path(__file__).resolve().parent

        email_address = os.getenv("MAIL_ADDRESS", "").strip()
        email_password = os.getenv("MAIL_APP_PASSWORD", "").strip()
        gemini_api_key = (
            os.getenv("GEMINI_API_KEY", "").strip()
            or os.getenv("GOOGLE_API_KEY", "").strip()
            or None
        )
        telegram_bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip() or None
        telegram_chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip() or None
        gmail_oauth_client_id = os.getenv("GMAIL_OAUTH_CLIENT_ID", "").strip() or None
        gmail_oauth_client_secret = os.getenv("GMAIL_OAUTH_CLIENT_SECRET", "").strip() or None
        server_port = int(os.getenv("SERVER_PORT") or os.getenv("PORT") or "8765")
        public_base_url = os.getenv("PUBLIC_BASE_URL", f"http://localhost:{server_port}").strip().rstrip("/")
        oauth_state_secret = (
            os.getenv("OAUTH_STATE_SECRET", "").strip()
            or gmail_oauth_client_secret
            or telegram_bot_token
            or "s2s-agent-dev-secret"
        )

        return cls(
            imap_host=os.getenv("IMAP_HOST", "imap.gmail.com").strip(),
            imap_port=int(os.getenv("IMAP_PORT", "993")),
            email_address=email_address,
            email_password=email_password,
            mailbox=os.getenv("MAIL_BOX", "INBOX").strip(),
            poll_interval_seconds=int(os.getenv("POLL_INTERVAL_SECONDS", "60")),
            unread_only=os.getenv("MAIL_UNREAD_ONLY", "true").lower() in ("1", "true", "yes"),
            max_emails_per_scan=int(os.getenv("MAX_EMAILS_PER_SCAN", "25")),
            gemini_api_key=gemini_api_key,
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip(),
            min_confidence=float(os.getenv("OFFER_MIN_CONFIDENCE", "0.65")),
            telegram_bot_token=telegram_bot_token,
            telegram_chat_id=telegram_chat_id,
            gmail_oauth_client_id=gmail_oauth_client_id,
            gmail_oauth_client_secret=gmail_oauth_client_secret,
            gmail_token_file=Path(
                os.getenv("GMAIL_TOKEN_FILE", str(agent_dir / "gmail_token.json"))
            ),
            public_base_url=public_base_url,
            server_port=server_port,
            telegram_bot_username=os.getenv("TELEGRAM_BOT_USERNAME", "MailSaathibot").strip().lstrip("@"),
            oauth_state_secret=oauth_state_secret,
            users_file=Path(os.getenv("USERS_FILE", str(agent_dir / "users.json"))),
            state_file=Path(os.getenv("STATE_FILE", str(agent_dir / "seen_emails.json"))),
            log_file=Path(os.getenv("LOG_FILE", str(agent_dir / "offer_alerts.log"))),
        )

    @property
    def use_gmail_oauth(self) -> bool:
        return bool(self.gmail_oauth_client_id and self.gmail_oauth_client_secret)

    def validate_mail_credentials(self) -> None:
        if self.use_gmail_oauth:
            return
        if not self.email_address or not self.email_password:
            raise ValueError(
                "Missing mail credentials. Set GMAIL_OAUTH_CLIENT_ID & GMAIL_OAUTH_CLIENT_SECRET "
                "or MAIL_ADDRESS & MAIL_APP_PASSWORD in agent/.env."
            )
