# Autonomous Document Agent

A single-agent FastAPI app. You describe a document in plain language; one LangGraph workflow
understands the request, writes its own TODO list, drafts the content, reviews its own work,
revises (bounded), and exports a real `.docx` when you finalize.

- LLMs: Groq (primary) with automatic Google Gemini fallback for transient failures
- Memory: LangGraph state persisted by an async SQLite checkpointer (`data/agent_state.db`)
- UI: Jinja2 + vanilla JS chat at `/`, backed by the real API

## Setup

Python 3.11 or 3.12 is required.

**Linux / macOS**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

**Windows (PowerShell)**
```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

Edit `.env` and set your keys:

| Variable | Required | Purpose |
|---|---|---|
| `GROQ_API_KEY` | yes | Primary provider. Without it `/agent` returns HTTP 503 with a clear message. |
| `GEMINI_API_KEY` | no | Fallback provider. If empty, the app runs Groq-only. |
| `GROQ_MODEL` / `GEMINI_MODEL` | no | Defaults: `llama-3.3-70b-versatile`, `gemini-2.5-flash`. Change them if a provider retires a model. |
| `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES` | no | Per-call timeout and retries per provider (defaults 60 / 2). |
| `MAX_REVISIONS`, `MAX_TASKS` | no | Bounds for self-review loops (2) and planned tasks (6). |

## Run

```bash
uvicorn app.main:app --reload
```

Then open http://127.0.0.1:8000. Alternatives: `./run.sh` (Linux/macOS), `run.bat` (Windows) or
`python run.py`. The scripts only activate `.venv` and start the server; they never install
packages or touch `.env`.

## How it works

Graph: `understand -> plan -> execute -> review -> route -> (execute | end)`, plus `finalize`.

- **understand** classifies the message (new document, revision, question, finalize) and extracts requirements.
- **plan** creates a dynamic TODO list; **execute** runs each task and applies the result with the `update_document_draft` tool.
- **review** combines the rule-based `review_document` tool with an LLM check; **route** adds a revision task (at most `MAX_REVISIONS`) or finishes.
- **finalize** runs only on the Finalize button (`action: "finalize"`) or an explicit request, calling `generate_word_document`.

If a provider call fails for good, the node records the error, the workflow stops, and the draft and
task statuses already saved stay in the session so you can retry. Ordinary chat never creates a file.

## API

| Method | Path | Notes |
|---|---|---|
| `POST` | `/agent` | `{"request": "...", "session_id": "optional", "action": "chat" \| "finalize"}` |
| `GET` | `/agent/session/{session_id}` | Restores messages and state (used by the UI after a reload) |
| `GET` | `/documents/{filename}` | Downloads a generated `.docx` (strict filename check, no path traversal) |
| `GET` | `/health` | Status and booleans for configured providers; never returns keys |

`POST /agent` returns: `response`, `session_id`, `status`, `todos`, `document` (`filename`, `download_url`), plus `can_finalize`, `trace`, `sections`, `revision_count`, `review_issues`.

```bash
curl -s localhost:8000/agent -H 'content-type: application/json' \
  -d '{"request":"Project plan for a website redesign, 3 months","action":"chat"}'
```

## Safety notes

- Keys are read only from `.env`/environment and are never logged or returned.
- Inputs are length-limited and control characters are stripped. Prompt-injection phrases, secret-extraction requests and arbitrary file-path writes are refused.
- Files are written only to `generated_documents/` with generated names (`xb` mode, so nothing is overwritten) and are re-opened to verify they are valid DOCX.

## Troubleshooting

- **"GROQ_API_KEY is not set"**: create `.env` from `.env.example` and restart.
- **Model not found / HTTP 404 from Groq**: the model ID isn't available to your key. List what your key can use and set `GROQ_MODEL` to one of them:
  `curl -s https://api.groq.com/openai/v1/models -H "Authorization: Bearer $GROQ_API_KEY"` (look at each `id`). If `GEMINI_API_KEY` is set, the app falls back to Gemini on a 404 automatically; check `GEMINI_MODEL` the same way. The server log shows the provider's exact error message.
- **400 / 401 / 403**: invalid request or key; these fail immediately and do not fall back.
- **Everything times out**: raise `LLM_TIMEOUT_SECONDS`, or check your network and provider rate limits.
- **Start fresh**: click "New conversation", or delete `data/agent_state.db` while the app is stopped.
