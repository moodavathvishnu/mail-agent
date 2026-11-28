import React, { useCallback, useEffect, useState } from "https://esm.sh/react@18.3.1";
import { createRoot } from "https://esm.sh/react-dom@18.3.1/client";
import htm from "https://esm.sh/htm@3.1.1";

const html = htm.bind(React.createElement);
const SESSION_KEY = "mailsaathi_session";

function getInitialSession() {
  const urlSession = new URLSearchParams(window.location.search).get("session");
  if (urlSession) {
    localStorage.setItem(SESSION_KEY, urlSession);
    return urlSession;
  }
  return localStorage.getItem(SESSION_KEY) || "";
}

function App() {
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

  const previews = {
    offer: {
      title: "Job Offer Detected: Acme Corp — Software Engineer",
      subject: "Official Offer of Employment",
      sender: "recruiting@acme.com",
      extra: "Compensation: \$145,000 + Equity",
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
  const activePreview = previews[previewTab];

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
        setNotice(`Scan complete — ${data.offers_found} new offer(s) detected.`);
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

  const progressWidth =
    status.step === "active" ? "100%" : status.step === "link_telegram" ? "66%" : "33%";
  const step1Class = status.step === "connect_gmail" ? "step-pill active" : "step-pill done";
  const step2Class =
    status.step === "link_telegram"
      ? "step-pill active"
      : status.step === "active"
        ? "step-pill done"
        : "step-pill";
  const step3Class = status.step === "active" ? "step-pill done" : "step-pill";

  return html`
    <div className="wrap">
      <header className="nav">
        <a className="brand" href="/"><span className="dot"></span> MailSaathi</a>
        <div className="nav-right">
          <nav className="nav-links" aria-label="Main navigation">
            <a href="/">Home</a>
            <a href="/privacy">Privacy</a>
            <a href="/terms">Terms</a>
            <a href=${`https://t.me/${status.bot_username}`} target="_blank" rel="noreferrer">Telegram</a>
          </nav>
          <div className="pill">${status.connected_count} active</div>
        </div>
      </header>

      <section className="hero">
        <h1>Never miss a job update.</h1>
        <p>Connect Gmail first, then tap Start in Telegram. Instant alerts for offer letters, application confirmations, and interviews.</p>
      </section>

      <div className="layout">
        <section className="card">
          <div className="progress-track">
            <div className="progress-fill" style=${{ width: progressWidth }}></div>
          </div>
          <div className="stepper">
            <div className=${step1Class}>1. Gmail</div>
            <div className=${step2Class}>2. Telegram</div>
            <div className=${step3Class}>3. Live</div>
          </div>

          ${loading && html`<p>Checking connection status...</p>`}

          ${!loading && status.step === "connect_gmail" && html`
            <h2>Connect your Gmail</h2>
            <p>
              Sign in with Google using read-only access. No passwords are stored, and you can disconnect anytime.
            </p>
            ${notice && html`<div className="toast">${notice}</div>`}
            <div className="btn-row">
              <a className="btn-primary" href="/connect">Connect Gmail</a>
            </div>
          `}

          ${!loading && status.step === "link_telegram" && html`
            <h2>Start alerts on Telegram</h2>
            <div className="meta-box">
              Gmail verified: <strong>${status.email || "Connected"}</strong><br />
              Tap <strong>Start</strong> in @${status.bot_username} — this page updates automatically when you return.
            </div>
            <div className="btn-row">
              <a
                className="btn-primary"
                href=${status.telegram_link_url}
                target="_blank"
                rel="noreferrer"
              >
                Open @${status.bot_username} & Start
              </a>
              <button className="btn-secondary" type="button" onClick=${handleCopyLink}>
                ${copied ? "Copied Link" : "Copy Link"}
              </button>
            </div>
          `}

          ${!loading && status.step === "active" && html`
            <h2>Monitoring active</h2>
            <div className="meta-box">
              Gmail: <strong>${status.email || "Connected"}</strong><br />
              Bot: <strong>@${status.bot_username}</strong><br />
              Last scan: <strong>${status.last_scan_at || "Scheduled"}</strong>
            </div>
            ${notice && html`<div className="toast">${notice}</div>`}
            <div className="btn-row">
              <button className="btn-primary" disabled=${busy} onClick=${handleScan}>
                ${busy ? "Scanning..." : "Scan Inbox Now"}
              </button>
              <button className="btn-danger" disabled=${busy} onClick=${handleDisconnect}>
                Disconnect
              </button>
            </div>
          `}
        </section>

        <aside className="card">
          <div className="preview-label">Telegram Alert Preview</div>
          <div className="preview-tabs" role="tablist" aria-label="Alert types">
            <button
              type="button"
              className=${`preview-tab ${previewTab === "offer" ? "active" : ""}`}
              onClick=${() => setPreviewTab("offer")}
            >Offer</button>
            <button
              type="button"
              className=${`preview-tab ${previewTab === "submitted" ? "active" : ""}`}
              onClick=${() => setPreviewTab("submitted")}
            >Submitted</button>
            <button
              type="button"
              className=${`preview-tab ${previewTab === "interview" ? "active" : ""}`}
              onClick=${() => setPreviewTab("interview")}
            >Interview</button>
          </div>
          <div className="tg-bubble">
            <strong>${activePreview.title}</strong>
            Subject: ${activePreview.subject}<br />
            From: ${activePreview.sender}<br />
            ${activePreview.extra}
            <span className="tg-tag">${activePreview.tag}</span>
          </div>
        </aside>
      </div>

      <footer className="trust">
        <span>Read-only Gmail scope</span>
        <span>•</span>
        <span>No email bodies stored</span>
        <span>•</span>
        <a href="/privacy">Privacy</a>
        <span>•</span>
        <a href="/terms">Terms</a>
      </footer>
    </div>
  `;
}

createRoot(document.getElementById("root")).render(html`<${App} />`);
