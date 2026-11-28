from __future__ import annotations

import json
import subprocess
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

from analyzer import OfferAnalysisResult
from mail_client import EmailMessage


def send_telegram_message(
    bot_token: str,
    chat_id: str,
    text: str,
    reply_markup: dict | None = None,
) -> bool:
    """Send a plain-text notification message via the Telegram Bot API."""
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    body: dict[str, object] = {"chat_id": chat_id, "text": text[:4096]}
    if reply_markup is not None:
        body["reply_markup"] = reply_markup
    payload = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return resp.status == 200 and bool(data.get("ok"))
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return False


CATEGORY_LABELS = {
    "offer": "Job Offer Detected",
    "application_submitted": "Application Submitted",
    "interview": "Interview / Assessment",
    "job_update": "Job Update",
}


def format_offer_telegram_message(email_msg: EmailMessage, analysis: OfferAnalysisResult) -> str:
    """Format a detected job alert into a concise Telegram message."""
    label = CATEGORY_LABELS.get(analysis.category, "Job Alert")
    company_part = analysis.company or "Company"
    role_part = f" - {analysis.role}" if analysis.role else ""
    lines = [
        f"{label}: {company_part}{role_part}",
        f"Subject: {email_msg.subject}",
        f"From: {email_msg.sender}",
    ]
    if analysis.compensation:
        lines.append(f"Compensation: {analysis.compensation}")
    lines.append(f"Confidence: {analysis.confidence:.0%} ({analysis.method})")
    if analysis.reason:
        lines.append(f"Reason: {analysis.reason}")
    return "\n".join(lines)


def send_windows_toast(title: str, message: str) -> bool:
    """Display a Windows 10/11 desktop toast notification using PowerShell WinRT."""
    safe_title = escape(title[:120])
    safe_message = escape(message[:240])

    ps_script = f"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null

$template = @"
<toast>
  <visual>
    <binding template="ToastGeneric">
      <text>{safe_title}</text>
      <text>{safe_message}</text>
    </binding>
  </visual>
  <audio src="ms-winsoundevent:Notification.Default" />
</toast>
"@

$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml($template)
$toast = New-Object Windows.UI.Notifications.ToastNotification $xml
$appId = 'Microsoft.Windows.Explorer'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show($toast)
"""
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return completed.returncode == 0
    except Exception:
        return False


class OfferNotifier:
    """Sends Windows toast and Telegram notifications and records offer alerts."""

    def __init__(
        self,
        log_file: Path,
        telegram_bot_token: str | None = None,
        telegram_chat_id: str | None = None,
    ) -> None:
        self.log_file = log_file
        self.telegram_bot_token = telegram_bot_token
        self.telegram_chat_id = telegram_chat_id

    def notify(self, email_msg: EmailMessage, analysis: OfferAnalysisResult) -> bool:
        label = CATEGORY_LABELS.get(analysis.category, "Job Alert")
        company_part = analysis.company or "Company"
        role_part = f" - {analysis.role}" if analysis.role else ""
        title = f"{label}: {company_part}{role_part}"

        details = [f"Subject: {email_msg.subject}", f"From: {email_msg.sender}"]
        if analysis.compensation:
            details.append(f"Compensation: {analysis.compensation}")
        body = " | ".join(details)

        toast_ok = send_windows_toast(title, body)

        telegram_ok: bool | None = None
        if self.telegram_bot_token and self.telegram_chat_id:
            telegram_ok = send_telegram_message(
                self.telegram_bot_token,
                self.telegram_chat_id,
                format_offer_telegram_message(email_msg, analysis),
            )

        self._append_log(email_msg, analysis, toast_ok, telegram_ok)
        print(
            f"\n[OFFER ALERT] {title}\n  {body}\n"
            f"  Confidence: {analysis.confidence} ({analysis.method})\n"
            f"  Reason: {analysis.reason}\n"
        )
        return toast_ok or bool(telegram_ok)

    def _append_log(
        self,
        email_msg: EmailMessage,
        analysis: OfferAnalysisResult,
        toast_ok: bool,
        telegram_ok: bool | None,
    ) -> None:
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "subject": email_msg.subject,
            "sender": email_msg.sender,
            "date": email_msg.date,
            "company": analysis.company,
            "role": analysis.role,
            "compensation": analysis.compensation,
            "confidence": analysis.confidence,
            "method": analysis.method,
            "reason": analysis.reason,
            "toast_sent": toast_ok,
            "telegram_sent": telegram_ok,
        }
        with self.log_file.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
