from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path


@dataclass
class UserRecord:
    chat_id: str
    email_address: str | None = None
    access_token: str | None = None
    refresh_token: str | None = None
    expires_at: float = 0.0
    seen_keys: list[str] = field(default_factory=list)
    connected_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    last_scan_at: str | None = None
    session_token: str | None = None


@dataclass
class PendingLink:
    link_token: str
    email_address: str | None = None
    access_token: str | None = None
    refresh_token: str | None = None
    expires_at: float = 0.0
    created_at: float = field(default_factory=time.time)
    linked_chat_id: str | None = None


class UserStore:
    """Thread-safe JSON store for connected users and pending Gmail-to-Telegram links."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def _read_raw(self) -> dict:
        if not self.path.exists():
            return {"users": {}, "pending": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return {"users": {}, "pending": {}}
            # Support legacy flat {chat_id: {...}} format transparently
            if "users" not in data and "pending" not in data:
                return {"users": data, "pending": {}}
            data.setdefault("users", {})
            data.setdefault("pending", {})
            return data
        except Exception:
            return {"users": {}, "pending": {}}

    def _write_raw(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def get(self, chat_id: str) -> UserRecord | None:
        with self._lock:
            raw = self._read_raw()["users"].get(str(chat_id))
            if not raw:
                return None
            return UserRecord(**raw)

    def get_by_session(self, session_token: str) -> UserRecord | None:
        with self._lock:
            for raw in self._read_raw()["users"].values():
                if raw.get("session_token") == session_token:
                    return UserRecord(**raw)
            return None

    def upsert(self, record: UserRecord) -> None:
        with self._lock:
            data = self._read_raw()
            record.seen_keys = record.seen_keys[-2000:]
            data["users"][str(record.chat_id)] = asdict(record)
            self._write_raw(data)

    def delete(self, chat_id: str) -> bool:
        with self._lock:
            data = self._read_raw()
            removed = data["users"].pop(str(chat_id), None) is not None
            if removed:
                self._write_raw(data)
            return removed

    def list_connected(self) -> list[UserRecord]:
        with self._lock:
            records: list[UserRecord] = []
            for raw in self._read_raw()["users"].values():
                try:
                    rec = UserRecord(**raw)
                    if rec.refresh_token or rec.access_token:
                        records.append(rec)
                except Exception:
                    continue
            return records

    def save_pending(self, pending: PendingLink) -> None:
        with self._lock:
            data = self._read_raw()
            cutoff = time.time() - 3600
            data["pending"] = {
                k: v for k, v in data["pending"].items() if float(v.get("created_at", 0)) > cutoff
            }
            data["pending"][pending.link_token] = asdict(pending)
            self._write_raw(data)

    def get_pending(self, link_token: str) -> PendingLink | None:
        with self._lock:
            raw = self._read_raw()["pending"].get(link_token)
            if not raw:
                return None
            return PendingLink(**raw)

    def bind_pending_to_chat(self, link_token: str, chat_id: str) -> UserRecord | None:
        with self._lock:
            data = self._read_raw()
            raw_pending = data["pending"].get(link_token)
            if not raw_pending:
                return None
            pending = PendingLink(**raw_pending)
            existing = data["users"].get(str(chat_id))
            record = UserRecord(
                chat_id=str(chat_id),
                email_address=pending.email_address,
                access_token=pending.access_token,
                refresh_token=pending.refresh_token or (existing.get("refresh_token") if existing else None),
                expires_at=pending.expires_at,
                seen_keys=existing.get("seen_keys", []) if existing else [],
                session_token=link_token,
            )
            data["users"][str(chat_id)] = asdict(record)
            data["pending"].pop(link_token, None)
            self._write_raw(data)
            return record
