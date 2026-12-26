# Agent Desk

React 18, JavaScript, JSX, Vite and Tailwind. This local owner interface uses the Flask API and MongoDB. All device delivery remains simulated.

## Startup

Run from the project root in PowerShell. Start MongoDB and Ollama and check that Qwen3:4b is installed. See [OPERATIONS.md](../OPERATIONS.md) for model caching, indexes and backup instructions.

```powershell
backend\venv\Scripts\python.exe backend/setup_owner.py
backend\venv\Scripts\python.exe backend/app.py
```

In another terminal run the following.

```powershell
cd frontend
npm ci
npm run dev
```

Open http://127.0.0.1:5176 and enter the value of USER_API_TOKEN from backend/.env without surrounding quotes. Do not enter the device token. The setup command fills missing credentials and preserves existing ones, including a legacy webhook credential. Keep .env private. No token goes in Vite configuration. VITE_API_BASE_URL selects the Flask origin for the dev and preview proxies. The default is http://127.0.0.1:5000. Use npm run build and npm run preview for local production assets after stopping the development server.

## Implementation and inventory

Conversations opens the incoming feed. It shows saved Android notifications newest first, including messages awaiting analysis. The latest feed page, conversation list and open thread refresh every five seconds while visible. Older pages stay fixed while you read. Imported chats appear in thread history only.

- main.jsx handles session gating, the error boundary, hash routes, responsive navigation, owner confirmations and overview refresh. shared.jsx supplies cancellable reads, polling, pagination, search and IST formatting. The browser polls the overview every 15 seconds while visible. The session lasts eight hours at most.
- src/api/client.js centralizes Axios. The resource modules are dashboard, conversations, assistant, drafts, profiles, memories, tasks, alerts, imports, analytics, settings, health and dispatches.
- Overview.jsx retains the SVG character in mascot/Mascot.jsx, emotions.js and particles.jsx with hooks/useLife.js. components/Surface.jsx, desk.css and style.css provide the shared visual treatment. The lightning button and Ctrl/Cmd+K open overview shortcuts.
- Conversations.jsx, Source.jsx, Approvals.jsx and Dispatches.jsx handle history, evidence, revisions and simulations. Assistant.jsx, Import.jsx, Tasks.jsx, Settings.jsx, Contact.jsx, Alerts.jsx and Analytics.jsx provide the other workflows. Recharts loads with the analytics route.
- Replaced the old TypeScript demo, its dummy data, configuration and mock browser specs with JSX, vite.config.js, playwright.config.js and tests/integration.spec.js. Updated index.html, Tailwind configuration, package.json and package-lock.json.
- Backend changes cover api.py, app.py, services/automation.py, services/reminders.py, services/analytics.py, intelligence/workflow.py and preprocessing/historical_importer.py. Added setup_owner.py, browser_fixture.py and tests/test_desk.py. Updated the root API and operations guides.

## Verification

Run backend\\venv\\Scripts\\python.exe -m pytest tests -q from the root. In frontend, set $env:BROWSER_CHANNEL = "msedge" and run npx playwright test. The Windows fixture starts an isolated Flask server and a random MongoDB database. It substitutes assistant inference and runs no background workers. Run backend\\venv\\Scripts\\python.exe backend/live_pipeline.py separately for cached embeddings, local Chroma, real Qwen inference and a simulated device report.

### Manual checklist

- [ ] Reject a wrong credential. Sign in, refresh, sign out and confirm private pages disappear.
- [ ] Check the overview against MongoDB. Decline a permission change, then confirm a pause and clear it. Check that a selected-only rule survives a temporary pause.
- [ ] Drop two synthetic exports, check owner, dates, matched identity, sensitive exclusions and duplicate counts. Commit one and preview it again. Check IST chronology and multiline text.
- [ ] Open a source link, verify contact permissions, correct a memory, delete it and inspect the conversation summary.
- [ ] Edit a draft in one tab and try approving its previous version in another. Expect a conflict. Approve the reviewed revision, then cancel or use the isolated simulated pipeline. Verify the incoming item stays unresolved until explicitly dismissed.
- [ ] Create an assistant chat, check sources, reopen and delete it. Create a task, set an IST reminder, complete or cancel it, and review alerts.
- [ ] Compare analytics filters and CSV totals. Check narrow screens, keyboard controls, reduced motion, server loss and reconnection.

## Limits

Local single-process simulation only. The emergency switch blocks dispatch while analysis workers continue. A selected list restricts eligible conversations without granting access. Only recognized commands request changes. Other text goes to the read-only assistant. Reminders are local and checked on dashboard or alerts requests. Session history is capped at 12 messages. Buffer values are read-only and configured through the backend environment. Preview hiding is visual only.

Imported aliases are verified for each upload. Matching an existing conversation adds history to that ID. Only UTF-8 text exports are supported. Malformed date-like lines can be ambiguous with multiline text, and the sensitive filter may exclude ordinary four-to-eight-digit numbers. Parsing failures count unmatched leading lines and invalid recognized timestamps. Upload progress measures transfer, with indexing continuing in background jobs.

Alert rules are heuristic and can miss threats or flag benign requests. Unknown identity is a review cue. Security counts include review alerts and exclude new reminder alerts. Dispatch history uses stored timestamps and current status, without a complete event ledger. Old records can lack reasons. Manual outgoing history is incomplete, so response-time pairs and topic coverage are approximate. Analytics limits are documented in [API.md](../API.md).


