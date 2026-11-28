import React, { useCallback, useEffect, useState } from "react";

const SESSION_KEY = "mailsaathi_session";

const PREVIEWS = {
  offer: {
    title: "Job Offer Detected: Acme Corp — Software Engineer",
    subject: "Official Offer of Employment",
    sender: "recruiting@acme.com",
    extra: "Compensation: $145,000 + Equity",
    tag: "96% confidence • Offer Letter",
  },
  submitted: {
    title: "Application Submitted: Stripe",
    subject: "Thank you for applying to Backend Engineer",
    sender: "no-reply@stripe.com",
    extra: "Status: Application received successfully",
    tag: "92% confidence • Confirmation",
  },
  interview: {
    title: "Interview / Assessment: Google",
    subject: "Invitation: Technical Interview Round 1",
    sender: "talent@google.com",
    extra: "Action: Schedule your interview slot",
    tag: "94% confidence • Interview",
  },
};

function getInitialSession() {
  const urlSession = new URLSearchParams(window.location.search).get("session");
  if (urlSession) {
    localStorage.setItem(SESSION_KEY, urlSession);
    return urlSession;
  }
  return localStorage.getItem(SESSION_KEY) || "";
}

function PrivacyPage() {
  return (
    <main className="card legal-card">
      <h1>Privacy Policy</h1>
      <div className="muted">Last updated: November 28, 2026</div>
      <p>
        MailSaathi helps you receive instant Telegram alerts when job-related emails
        (offer letters, application confirmations, interviews, and status updates) arrive in your Gmail inbox.
      </p>
      <h2>1. Google Data We Access</h2>
      <p>
        When you connect Gmail, MailSaathi requests read-only access (
        <code>https://www.googleapis.com/auth/gmail.readonly</code>) solely to scan incoming emails for job-related updates and offer letters.
      </p>
      <h2>2. What We Store vs. What We Never Store</h2>
      <ul>
        <li><strong>Stored:</strong> Your Gmail address, OAuth tokens, Telegram chat ID, and checked message IDs to avoid duplicate alerts.</li>
        <li><strong>Never stored:</strong> Email bodies, PDF attachments, or contacts are processed transiently in memory and never saved to disk.</li>
      </ul>
      <h2>3. Google API Limited Use</h2>
      <p>
        MailSaathi adheres to the{" "}
        <a href="https://developers.google.com/terms/api-services-user-data-policy" target="_blank" rel="noreferrer">
          Google API Services User Data Policy
        </a>
        , including the Limited Use requirements.
      </p>
      <h2>4. Revoking Access &amp; Deleting Data</h2>
      <p>
        Disconnect anytime using <strong>Disconnect</strong> on the dashboard, <code>/disconnect</code> in Telegram, or{" "}
        <a href="https://myaccount.google.com/permissions" target="_blank" rel="noreferrer">
          Google Account Permissions
        </a>.
      </p>
    </main>
  );
}

function TermsPage() {
  return (
    <main className="card legal-card">
      <h1>Terms of Service</h1>
      <div className="muted">Last updated: November 28, 2026</div>
      <p>By connecting your Gmail or Telegram account to MailSaathi, you agree to these Terms of Service.</p>
      <h2>1. Service Description</h2>
      <p>
        MailSaathi is an automated notification tool that scans your authorized Gmail inbox in read-only mode
        and forwards job-related alerts (offer letters, application confirmations, and interview updates) to your linked Telegram chat.
      </p>
      <h2>2. User Responsibilities</h2>
      <ul>
        <li>You may only connect Gmail and Telegram accounts that you own or are authorized to use.</li>
        <li>You agree not to abuse, overload, or attempt unauthorized access to the service or other users' sessions.</li>
      </ul>
      <h2>3. Accuracy &amp; Availability</h2>
      <p>
        Detection uses automated heuristics and AI classification and is provided on a best-effort basis.
        Always check your Gmail inbox directly for time-sensitive offers.
      </p>
      <h2>4. Termination</h2>
      <p>You may stop using the service and remove your credentials at any time using <code>/disconnect</code> or the web dashboard.</p>
    </main>
  );
}

export default function App() {
  const [route, setRoute] = useState(() => window.location.pathname || "/");
  const [session, setSession] = useState(getInitialSession);
  const [status, setStatus] = useState({
    connected_count: 0,
    bot_username: "MailSaathibot",
    step: "connect_gmail",
    email: null,
    telegram_link_url: null,
    last_scan_at: null,
  });
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [copied, setCopied] = useState(false);
  const [previewTab, setPreviewTab] = useState("offer");

  function navigate(path) {
    if (path === route) return;
    window.history.pushState({}, "", path);
    setRoute(path);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  useEffect(() => {
    const onPop = () => setRoute(window.location.pathname || "/");
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  const fetchStatus = useCallback(async (currentSession) => {
    const query = currentSession ? `?session=${encodeURIComponent(currentSession)}` : "";
    try {
      const res = await fetch(`/api/status${query}`);
      if (!res.ok) return;
      const data = await res.json();
      setStatus(data);
      if (currentSession && data.step === "connect_gmail") {
        localStorage.removeItem(SESSION_KEY);
        window.history.replaceState({}, "", "/");
        setSession("");
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchStatus(session);
  }, [session, fetchStatus]);

  useEffect(() => {
    if (status.step !== "link_telegram" || !session) return undefined;
    const pollIfVisible = () => {
      if (!document.hidden) fetchStatus(session);
    };
    const timer = setInterval(pollIfVisible, 2500);
    document.addEventListener("visibilitychange", pollIfVisible);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", pollIfVisible);
    };
  }, [status.step, session, fetchStatus]);

  async function handleScan() {
    if (!session) return;
    setBusy(true);
    setNotice("");
    try {
      const res = await fetch("/api/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session }),
      });
      const data = await res.json();
      if (res.ok) {
        setNotice(`Scan complete — ${data.offers_found} new alert(s) detected.`);
        fetchStatus(session);
      } else {
        setNotice(data.error || "Scan failed.");
      }
    } finally {
      setBusy(false);
    }
  }

  async function handleDisconnect() {
    if (!session) return;
    setBusy(true);
    try {
      await fetch("/api/disconnect", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session }),
      });
      localStorage.removeItem(SESSION_KEY);
      window.history.replaceState({}, "", "/");
      setSession("");
      setNotice("Disconnected cleanly.");
      fetchStatus("");
    } finally {
      setBusy(false);
    }
  }

  async function handleCopyLink() {
    if (!status.telegram_link_url) return;
    try {
      await navigator.clipboard.writeText(status.telegram_link_url);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  }

  const progressWidth = status.step === "active" ? "100%" : status.step === "link_telegram" ? "66%" : "33%";
  const step1Class = status.step === "connect_gmail" ? "step-pill active" : "step-pill done";
  const step2Class = status.step === "link_telegram" ? "step-pill active" : status.step === "active" ? "step-pill done" : "step-pill";
  const step3Class = status.step === "active" ? "step-pill done" : "step-pill";
  const activePreview = PREVIEWS[previewTab];

  return (
    <div className="wrap">
      <header className="nav">
        <button type="button" className="brand" onClick={() => navigate("/")}>
          <span className="dot"></span> MailSaathi
        </button>
        <div className="nav-right">
          <nav className="nav-links" aria-label="Main navigation">
            <button type="button" className={`nav-link ${route === "/" ? "active" : ""}`} onClick={() => navigate("/")}>Home</button>
            <button type="button" className={`nav-link ${route === "/privacy" ? "active" : ""}`} onClick={() => navigate("/privacy")}>Privacy</button>
            <button type="button" className={`nav-link ${route === "/terms" ? "active" : ""}`} onClick={() => navigate("/terms")}>Terms</button>
            <a className="nav-link" href={`https://t.me/${status.bot_username}`} target="_blank" rel="noreferrer">Telegram</a>
          </nav>
          <div className="pill">{status.connected_count} active</div>
        </div>
      </header>

      {route === "/privacy" && <PrivacyPage />}
      {route === "/terms" && <TermsPage />}

      {route !== "/privacy" && route !== "/terms" && (
        <>
          <section className="hero">
            <h1>Never miss a job update.</h1>
            <p>Connect Gmail first, then tap Start in Telegram. Instant alerts for offer letters, application confirmations, and interviews.</p>
          </section>

          <div className="layout">
            <section className="card">
              <div className="progress-track">
                <div className="progress-fill" style={{ width: progressWidth }}></div>
              </div>
              <div className="stepper">
                <div className={step1Class}>1. Gmail</div>
                <div className={step2Class}>2. Telegram</div>
                <div className={step3Class}>3. Live</div>
              </div>

              {loading && <p>Checking connection status...</p>}

              {!loading && status.step === "connect_gmail" && (
                <>
                  <h2>Connect your Gmail</h2>
                  <p>Sign in with Google using read-only access. No passwords are stored, and you can disconnect anytime.</p>
                  {notice && <div className="toast">{notice}</div>}
                  <div className="btn-row">
                    <a className="btn-primary" href="/connect">Connect Gmail</a>
                  </div>
                </>
              )}

              {!loading && status.step === "link_telegram" && (
                <>
                  <h2>Start alerts on Telegram</h2>
                  <div className="meta-box">
                    Gmail verified: <strong>{status.email || "Connected"}</strong><br />
                    Tap <strong>Start</strong> in @{status.bot_username} — this page updates automatically when you return.
                  </div>
                  <div className="btn-row">
                    <a className="btn-primary" href={status.telegram_link_url} target="_blank" rel="noreferrer">
                      Open @{status.bot_username} &amp; Start
                    </a>
                    <button className="btn-secondary" type="button" onClick={handleCopyLink}>
                      {copied ? "Copied Link" : "Copy Link"}
                    </button>
                  </div>
                </>
              )}

              {!loading && status.step === "active" && (
                <>
                  <h2>Monitoring active</h2>
                  <div className="meta-box">
                    Gmail: <strong>{status.email || "Connected"}</strong><br />
                    Bot: <strong>@{status.bot_username}</strong><br />
                    Last scan: <strong>{status.last_scan_at || "Scheduled"}</strong>
                  </div>
                  {notice && <div className="toast">{notice}</div>}
                  <div className="btn-row">
                    <button className="btn-primary" disabled={busy} onClick={handleScan}>
                      {busy ? "Scanning..." : "Scan Inbox Now"}
                    </button>
                    <button className="btn-danger" disabled={busy} onClick={handleDisconnect}>
                      Disconnect
                    </button>
                  </div>
                </>
              )}
            </section>

            <aside className="card">
              <div className="preview-label">Telegram Alert Preview</div>
              <div className="preview-tabs" role="tablist" aria-label="Alert types">
                <button type="button" className={`preview-tab ${previewTab === "offer" ? "active" : ""}`} onClick={() => setPreviewTab("offer")}>Offer</button>
                <button type="button" className={`preview-tab ${previewTab === "submitted" ? "active" : ""}`} onClick={() => setPreviewTab("submitted")}>Submitted</button>
                <button type="button" className={`preview-tab ${previewTab === "interview" ? "active" : ""}`} onClick={() => setPreviewTab("interview")}>Interview</button>
              </div>
              <div className="tg-bubble">
                <strong>{activePreview.title}</strong>
                Subject: {activePreview.subject}<br />
                From: {activePreview.sender}<br />
                {activePreview.extra}
                <span className="tg-tag">{activePreview.tag}</span>
              </div>
            </aside>
          </div>
        </>
      )}

      <footer className="trust">
        <span>Read-only Gmail scope</span>
        <span>•</span>
        <span>No email bodies stored</span>
        <span>•</span>
        <button type="button" onClick={() => navigate("/privacy")}>Privacy</button>
        <span>•</span>
        <button type="button" onClick={() => navigate("/terms")}>Terms</button>
      </footer>
    </div>
  );
}
