# MailSaathi — Job & Offer Mail Agent

A lightweight, production-ready email watcher that monitors Gmail (via **Gmail API OAuth2** or **IMAP**) for **job offer letters**, **application submission confirmations**, **interview/assessment invitations**, and **job status updates**—delivering instant alerts via **Telegram Bot** and **Windows Toast Notifications**.

Includes a **React + Vite** web onboarding portal so public users can connect their Gmail in one click and link their Telegram account seamlessly.

## Features

- **Two-Stage Hybrid Classification (`analyzer.py`):**
  - **Stage 1 (Heuristics):** Fast keyword, subject, and PDF attachment scoring across `offer`, `application_submitted`, `interview`, and `job_update` categories while filtering out mass job-digest newsletters.
  - **Stage 2 (Gemini AI):** Optional Gemini verification that extracts `company`, `role`, `compensation`, and `reason`.
- **Gmail OAuth2 + IMAP Fallback (`mail_client.py`):**
  - Read-only `gmail.readonly` OAuth2 flow with automatic token refresh.
  - Resilient `IMAPMailClient` with socket timeouts and automatic retries.
- **Public Multi-User Web + Telegram Mode (`--serve`):**
  - **React + Vite UI** (`web/`): Gmail-first OAuth onboarding, live Telegram linking status, interactive alert preview, `/privacy`, and `/terms`.
  - **Telegram Bot Commands:** `/start`, `/status`, `/scan`, `/disconnect`.
- **Production Hardened:**
  - Security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`), `/healthz` endpoint, `PORT` env support, and multi-stage `Dockerfile`.

## Quick Start (Local)

1. **Configure environment:**
   ```powershell
   Copy-Item .env.example .env
   ```
   Fill in `.env` with your `GMAIL_OAUTH_CLIENT_ID`, `GMAIL_OAUTH_CLIENT_SECRET`, `TELEGRAM_BOT_TOKEN`, and optionally `GEMINI_API_KEY`.

2. **Install Python dependencies:**
   ```powershell
   pip install -r requirements.txt
   ```

3. **Build the React frontend (optional if `web/dist/` is already built):**
   ```powershell
   cd web
   npm install
   npm run build
   cd ..
   ```

4. **Run in Public Multi-User Mode:**
   ```powershell
   python main.py --serve
   ```
   Open `http://localhost:8765`.

## CLI Modes (Single-User)

- Authorize Gmail OAuth2 once in your browser:
  ```powershell
  python main.py --auth-gmail
  ```
- Send a test notification (Windows Toast + Telegram):
  ```powershell
  python main.py --test-notify
  ```
- Run a single dry-run scan:
  ```powershell
  python main.py --once --dry-run
  ```
- Run continuous single-user polling:
  ```powershell
  python main.py
  ```

## Docker

Build and run the containerized public server:

```bash
docker build -t mail-agent .
docker run -d -p 8765:8765 --env-file .env --name mail-agent mail-agent
```

Health check endpoint: `GET /healthz`

## Testing

```powershell
python -m unittest test_agent.py
```

## Project Structure

```text
.
├── analyzer.py        # Two-stage heuristic + Gemini email classifier
├── config.py          # Environment & configuration loader
├── mail_client.py     # Gmail API OAuth2 & IMAP clients
├── main.py            # CLI entrypoint (--serve, --once, --auth-gmail, --test-notify)
├── notifier.py        # Telegram Bot & Windows Toast notifications
├── public_server.py   # Multi-user HTTP server, OAuth callback, Telegram bot poller
├── user_store.py      # Thread-safe JSON store for connected users & pending links
├── test_agent.py      # Unit tests
├── Dockerfile         # Multi-stage Node + Python production image
├── requirements.txt   # Python dependencies
├── static/            # Fallback static HTML pages
└── web/               # React + Vite frontend
```
