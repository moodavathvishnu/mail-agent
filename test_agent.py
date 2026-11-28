from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analyzer import HybridOfferAnalyzer, heuristic_score  # noqa: E402
from config import AgentConfig  # noqa: E402
from mail_client import EmailMessage  # noqa: E402
from main import OfferWatcherAgent  # noqa: E402
from notifier import OfferNotifier  # noqa: E402


class TestOfferAnalyzer(unittest.TestCase):
    def test_detects_job_offer_with_pdf_attachment(self) -> None:
        msg = EmailMessage(
            uid="1",
            message_id="<offer-1@acme.com>",
            subject="Official Offer Letter - Software Engineer",
            sender="HR Team <hr@acme.com>",
            date="Fri, 28 Nov 2026 12:00:00 +0000",
            body_text=(
                "Dear Candidate, we are pleased to offer you the position of Software Engineer. "
                "Your base salary will be $140,000 with a start date of Jan 15."
            ),
            attachment_names=["Acme_Offer_Letter.pdf"],
        )
        score, _ = heuristic_score(msg)
        self.assertGreaterEqual(score, 0.8)

        analyzer = HybridOfferAnalyzer(gemini_api_key=None, min_confidence=0.65)
        result = analyzer.analyze(msg)
        self.assertTrue(result.is_offer)
        self.assertEqual(result.company, "Acme")

    def test_ignores_job_digest_and_detects_application_and_job_updates(self) -> None:
        alert = EmailMessage(
            uid="2",
            message_id="<alert-1@jobs.example.com>",
            subject="Daily Job Alert: 12 new jobs for you",
            sender="alerts@jobs.example.com",
            date="Fri, 28 Nov 2026 12:00:00 +0000",
            body_text="Recommended jobs based on your profile. Unsubscribe anytime.",
        )
        submitted = EmailMessage(
            uid="3",
            message_id="<app-1@beta.com>",
            subject="Application received for Software Engineer",
            sender="recruiting@beta.com",
            date="Fri, 28 Nov 2026 12:00:00 +0000",
            body_text="Thank you for applying to Beta! Your application has been submitted successfully.",
        )
        interview = EmailMessage(
            uid="4",
            message_id="<int-1@gamma.io>",
            subject="Interview invitation - Backend Engineer",
            sender="talent@gamma.io",
            date="Fri, 28 Nov 2026 12:00:00 +0000",
            body_text="Our hiring team would like to schedule an interview for your application.",
        )
        analyzer = HybridOfferAnalyzer(gemini_api_key=None)
        self.assertFalse(analyzer.analyze(alert).is_offer)

        sub_res = analyzer.analyze(submitted)
        self.assertTrue(sub_res.is_offer)
        self.assertEqual(sub_res.category, "application_submitted")

        int_res = analyzer.analyze(interview)
        self.assertTrue(int_res.is_offer)
        self.assertEqual(int_res.category, "interview")

    def test_hybrid_gemini_verification_mock(self) -> None:
        msg = EmailMessage(
            uid="4",
            message_id="<offer-2@globex.io>",
            subject="Your Employment Offer from Globex",
            sender="talent@globex.io",
            date="Fri, 28 Nov 2026 12:00:00 +0000",
            body_text="We are excited to offer you the Senior Backend Engineer role. Compensation package attached.",
        )
        analyzer = HybridOfferAnalyzer(gemini_api_key=None, min_confidence=0.65)
        mock_client = MagicMock()
        mock_client.models.generate_content.return_value = SimpleNamespace(
            text=json.dumps(
                {
                    "is_offer": True,
                    "confidence": 0.96,
                    "company": "Globex",
                    "role": "Senior Backend Engineer",
                    "compensation": "$165,000/yr",
                    "reason": "Formal employment offer with compensation details.",
                }
            )
        )
        analyzer._client = mock_client

        result = analyzer.analyze(msg)
        self.assertTrue(result.is_offer)
        self.assertEqual(result.method, "hybrid-gemini")
        self.assertEqual(result.company, "Globex")
        self.assertEqual(result.role, "Senior Backend Engineer")
        self.assertEqual(result.compensation, "$165,000/yr")


class TestOfferWatcherAgent(unittest.TestCase):
    def test_run_once_notifies_and_deduplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            config = AgentConfig(
                imap_host="imap.gmail.com",
                imap_port=993,
                email_address="user@example.com",
                email_password="secret",
                mailbox="INBOX",
                poll_interval_seconds=60,
                unread_only=True,
                max_emails_per_scan=10,
                gemini_api_key=None,
                gemini_model="gemini-2.5-flash",
                min_confidence=0.65,
                state_file=tmp_path / "seen.json",
                log_file=tmp_path / "alerts.log",
            )
            offer_msg = EmailMessage(
                uid="10",
                message_id="<offer-10@initech.com>",
                subject="Offer Letter: Platform Engineer",
                sender="hr@initech.com",
                date="Fri, 28 Nov 2026 12:00:00 +0000",
                body_text="We are pleased to offer you the Platform Engineer role with a base salary of $150,000.",
                attachment_names=["Offer_Letter.pdf"],
            )

            mock_mail = MagicMock()
            mock_mail.fetch_recent.return_value = [offer_msg]
            mock_notifier = MagicMock(spec=OfferNotifier)
            analyzer = HybridOfferAnalyzer(gemini_api_key=None, min_confidence=0.65)

            agent = OfferWatcherAgent(config, mock_mail, analyzer, mock_notifier)

            first = agent.run_once()
            self.assertEqual(len(first), 1)
            mock_notifier.notify.assert_called_once()

            # Second run with same email should not notify again
            second = agent.run_once()
            self.assertEqual(len(second), 0)
            mock_notifier.notify.assert_called_once()


if __name__ == "__main__":
    unittest.main()
