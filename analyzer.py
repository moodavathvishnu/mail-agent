from __future__ import annotations

import json
import re
from dataclasses import dataclass

from mail_client import EmailMessage

try:
    from google import genai
    from google.genai import types
except ImportError:  # pragma: no cover - optional fallback
    genai = None
    types = None


@dataclass
class OfferAnalysisResult:
    is_offer: bool
    confidence: float
    company: str
    role: str
    compensation: str
    reason: str
    method: str
    category: str = "offer"


STRONG_OFFER_PHRASES = (
    "offer letter",
    "letter of employment",
    "formal offer",
    "official offer",
    "job offer",
    "employment offer",
    "pleased to offer you",
    "delighted to offer you",
    "excited to offer you",
    "happy to offer you",
    "extend an offer",
    "extending an offer",
    "contingent offer",
    "accept this offer",
    "sign and return the offer",
)

SUPPORTING_OFFER_TERMS = (
    "base salary",
    "compensation package",
    "annual salary",
    "ctc",
    "joining bonus",
    "signing bonus",
    "start date",
    "date of joining",
    "employment agreement",
    "offer expires",
    "docusign",
    "benefits package",
    "probation period",
)

APPLICATION_SUBMITTED_PHRASES = (
    "thank you for applying",
    "thanks for applying",
    "application received",
    "we received your application",
    "application submitted",
    "application has been submitted",
    "successfully submitted",
    "application confirmation",
    "thank you for your interest in",
    "we have received your resume",
)

JOB_UPDATE_PHRASES = (
    "interview invitation",
    "schedule an interview",
    "interview",
    "shortlisted",
    "next round",
    "online assessment",
    "coding assessment",
    "technical assessment",
    "coding challenge",
    "hackerrank",
    "codility",
    "karat",
    "hiring team",
    "hiring manager",
    "your application",
    "application status",
    "update on your application",
    "not moving forward",
)

DIGEST_NOISE_SIGNALS = (
    "job alert",
    "recommended jobs",
    "jobs you may like",
    "new jobs for you",
    "daily job alert",
    "weekly job",
    "jobs matching your",
)


def heuristic_classify(email_msg: EmailMessage) -> tuple[float, str, list[str]]:
    """Score an email from 0.0 to 1.0 for job offers, application confirmations, or job updates."""
    subject_l = email_msg.subject.lower()
    body_l = email_msg.body_text.lower()
    attachments_l = " ".join(email_msg.attachment_names).lower()
    attachment_body_l = " ".join(email_msg.attachment_texts).lower()
    combined_l = f"{subject_l}\n{body_l}\n{attachments_l}\n{attachment_body_l}"

    score = 0.0
    category = "none"
    reasons: list[str] = []

    noise_hits = [n for n in DIGEST_NOISE_SIGNALS if n in combined_l]
    strong_hits = [p for p in STRONG_OFFER_PHRASES if p in combined_l]

    if strong_hits:
        score += min(0.65, 0.40 + 0.12 * (len(strong_hits) - 1))
        category = "offer"
        reasons.append(f"strong phrases: {', '.join(strong_hits[:3])}")

    if any(p in subject_l for p in ("offer letter", "job offer", "employment offer", "formal offer")):
        score += 0.25
        category = "offer"
        reasons.append("offer phrase in subject")

    if any("offer" in name for name in email_msg.attachment_names if name.lower().endswith((".pdf", ".docx", ".doc"))):
        score += 0.25
        category = "offer"
        reasons.append("offer attachment")

    support_hits = [t for t in SUPPORTING_OFFER_TERMS if t in combined_l]
    if support_hits:
        score += min(0.30, 0.08 * len(support_hits))
        if category == "none" and len(support_hits) >= 2:
            category = "offer"
        reasons.append(f"offer terms: {', '.join(support_hits[:3])}")

    app_hits = [p for p in APPLICATION_SUBMITTED_PHRASES if p in combined_l]
    if app_hits and not noise_hits:
        app_score = min(0.85, 0.68 + 0.08 * (len(app_hits) - 1))
        if app_score > score:
            score = app_score
            if category == "none":
                category = "application_submitted"
        reasons.append(f"application submitted: {', '.join(app_hits[:2])}")

    job_hits = [p for p in JOB_UPDATE_PHRASES if p in combined_l]
    if job_hits and not noise_hits:
        job_score = min(0.85, 0.55 + 0.12 * len(job_hits))
        if job_score > score:
            score = job_score
            if category == "none":
                category = "interview" if any(k in combined_l for k in ("interview", "assessment", "hackerrank", "codility", "karat")) else "job_update"
        reasons.append(f"job update: {', '.join(job_hits[:3])}")

    if noise_hits and not strong_hits:
        score = max(0.0, score - min(0.60, 0.30 * len(noise_hits)))
        category = "none"
        reasons.append(f"job digest noise: {', '.join(noise_hits[:2])}")

    return max(0.0, min(1.0, round(score, 3))), category, reasons


def heuristic_score(email_msg: EmailMessage) -> tuple[float, list[str]]:
    """Backwards-compatible wrapper returning (score, reasons)."""
    score, _, reasons = heuristic_classify(email_msg)
    return score, reasons


class HybridOfferAnalyzer:
    """Two-stage analyzer: fast heuristic filter + optional Gemini LLM verification."""

    def __init__(
        self,
        gemini_api_key: str | None = None,
        gemini_model: str = "gemini-2.5-flash",
        min_confidence: float = 0.65,
        llm_candidate_threshold: float = 0.25,
    ) -> None:
        self.gemini_api_key = gemini_api_key
        self.gemini_model = gemini_model
        self.min_confidence = min_confidence
        self.llm_candidate_threshold = llm_candidate_threshold
        self._client = (
            genai.Client(api_key=gemini_api_key)
            if (gemini_api_key and genai is not None)
            else None
        )

    def analyze(self, email_msg: EmailMessage) -> OfferAnalysisResult:
        score, category, reasons = heuristic_classify(email_msg)

        if score < self.llm_candidate_threshold:
            return OfferAnalysisResult(
                is_offer=False,
                confidence=score,
                company="",
                role="",
                compensation="",
                reason="; ".join(reasons) or "No job-related signals detected",
                method="heuristic",
                category="none",
            )

        if self._client is not None:
            try:
                return self._analyze_with_gemini(email_msg, score, category)
            except Exception as exc:
                reason_prefix = f"Gemini fallback ({exc}); "
                matched = score >= self.min_confidence
                return OfferAnalysisResult(
                    is_offer=matched,
                    confidence=score,
                    company=self._guess_company(email_msg),
                    role="",
                    compensation="",
                    reason=reason_prefix + ("; ".join(reasons) or "heuristic match"),
                    method="heuristic-fallback",
                    category=category if matched else "none",
                )

        matched = score >= self.min_confidence
        return OfferAnalysisResult(
            is_offer=matched,
            confidence=score,
            company=self._guess_company(email_msg),
            role="",
            compensation="",
            reason="; ".join(reasons) or "heuristic match",
            method="heuristic",
            category=category if matched else "none",
        )

    def _analyze_with_gemini(
        self, email_msg: EmailMessage, stage1_score: float, stage1_category: str
    ) -> OfferAnalysisResult:
        attachment_preview = "\n".join(email_msg.attachment_texts)[:3000]
        prompt = (
            "You are an email classifier for job-hunting candidates.\n"
            "Set is_offer=true for ANY direct job-related email for the candidate, including:\n"
            "- 'offer': formal job offer letters or employment offers\n"
            "- 'application_submitted': confirmation that an application was submitted or received\n"
            "- 'interview': interview invitations, scheduling, or online/coding assessments\n"
            "- 'job_update': recruiter outreach or application status updates (including rejections)\n"
            "Set is_offer=false and category='none' for mass job-board digests, newsletters, or unrelated emails.\n\n"
            f"From: {email_msg.sender}\n"
            f"Subject: {email_msg.subject}\n"
            f"Attachments: {', '.join(email_msg.attachment_names) or 'None'}\n"
            f"Body:\n{email_msg.body_text[:5000]}\n\n"
            f"Attachment Text:\n{attachment_preview}\n\n"
            "Respond strictly as JSON with keys:\n"
            '{"is_offer": boolean, "category": "offer"|"application_submitted"|"interview"|"job_update"|"none", '
            '"confidence": number (0.0 to 1.0), '
            '"company": string, "role": string, "compensation": string, "reason": string}'
        )

        config = (
            types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1,
            )
            if types is not None
            else None
        )

        response = self._client.models.generate_content(
            model=self.gemini_model,
            contents=prompt,
            config=config,
        )
        raw_text = (response.text or "").strip()
        data = json.loads(raw_text)

        confidence = float(data.get("confidence", stage1_score))
        matched = bool(data.get("is_offer", False)) and confidence >= self.min_confidence
        category = str(data.get("category", stage1_category if matched else "none")).strip() or "job_update"

        return OfferAnalysisResult(
            is_offer=matched,
            confidence=round(confidence, 3),
            company=str(data.get("company", "")).strip() or self._guess_company(email_msg),
            role=str(data.get("role", "")).strip(),
            compensation=str(data.get("compensation", "")).strip(),
            reason=str(data.get("reason", "")).strip(),
            method="hybrid-gemini",
            category=category if matched else "none",
        )

    @staticmethod
    def _guess_company(email_msg: EmailMessage) -> str:
        match = re.search(r"@([A-Za-z0-9-]+)\.", email_msg.sender)
        if match:
            domain = match.group(1)
            if domain.lower() not in ("gmail", "outlook", "yahoo", "hotmail", "icloud"):
                return domain.capitalize()
        return ""
