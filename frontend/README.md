# IncidentForge Frontend

IncidentForge is a React/TypeScript control-room frontend for the incident-investigator agent. It follows the supplied design direction: cream dotted canvas, black condensed headings, yellow action states, service cards, live trace panels, scenario editing, results, and benchmark comparison.

## Run locally

```bash
npm install
npm run dev
```

Open `http://localhost:3000`.

The current build runs in **demo mode**. It does not start target services or call Groq. This makes it safe to review the UI and interaction flow without consuming provider quota.

## Routes

- `/` — Incident Control Room dashboard
- `/scenario` — Simple and Advanced scenario builder
- `/investigation` — Streamed investigation presentation with HITL approval controls
- `/results` — Root cause, evidence, actions, charts and final report
- `/benchmarks` — Baseline vs multi-agent benchmark lab and provider-limit banner

## Connect the real backend

See [`backend/README.md`](./backend/README.md) for the required FastAPI endpoints and SSE event contract. The backend should expose a small adapter/router over the existing agent and benchmark code. Do not let the browser edit real repository configuration or call remediation tools directly.

## Main files

- `src/App.tsx` — UI routes, demo state, interactions and screen components
- `src/styles.css` — design system and responsive layout
- `public/manus-routes.json` — managed preview route manifest
- `backend/README.md` — backend adapter contract
