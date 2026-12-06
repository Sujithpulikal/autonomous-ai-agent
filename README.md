# Autonomous Document Agent

A FastAPI app for drafting and revising Word documents through chat. Describe the document you need, review the agent’s task list and section headings, and select **Finalize** to export a downloadable `.docx`.

The app uses LangGraph to run the drafting workflow, SQLite to save conversation state, and python-docx to generate Word files. The web interface uses Jinja2 and vanilla JavaScript.

## Run locally

Create a virtual environment from the repository root and install the dependencies.

**Linux and macOS**

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

**Windows PowerShell**

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Create a `.env` file in the repository root, or update the existing one. Replace the placeholder with your Groq API key. Set `GEMINI_API_KEY` if you want the optional Gemini fallback.

```dotenv
GROQ_API_KEY=your_groq_api_key_here
# GEMINI_API_KEY=your_gemini_api_key_here
```

```bash
python -m uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000> for the chat interface or <http://127.0.0.1:8000/docs> for the interactive API documentation. You can also start the app with `python run.py` in the activated environment, `bash run.sh` on Linux or macOS, or `.\run.bat` on Windows.

## API authentication

Generate a signing secret with `python -c "import secrets; print(secrets.token_urlsafe(32))"` and add the output to the server's `.env` as `JWT_SECRET`. Restart the server. Keep the signing secret on the server and issue an eight-hour operator token from the activated environment.

```bash
python -m app.auth
```

Paste the token into the browser's **API access token** field, or send it in the `Authorization: Bearer <token>` header. Operator tokens grant access to the same drafts and downloads. The chat page, API documentation, and health endpoint are public. Chat, finalization, and document downloads require authentication.

## Draft and export a document

1. Describe the document, its audience, and any required sections. For example, ask for a three-month website redesign plan with milestones, owners, and risks.
2. Review the task statuses, section headings, and any open review issues. Ask for changes in the same conversation.
3. Select **Finalize**, then use the download link. Select **New conversation** to start a separate draft.

LangGraph classifies the request and plans a list of tasks for new drafts and revisions. Each task updates the structured draft. The review step combines rule-based checks with model feedback and can schedule additional revisions within the configured limit. Finalization converts the draft to Word with support for headings, paragraphs, lists, and tables.

SQLite checkpoints keep the draft and conversation state under a session ID. API clients can continue the conversation by reusing that ID. Browser reloads currently start a fresh chat because the session-history route is disabled.

## Configuration

Restart the server after changing environment settings. Relative storage paths resolve from the repository root.

| Variable | Default | Purpose |
| --- | --- | --- |
| `JWT_SECRET` | Unset | Signing secret for API authentication, at least 32 bytes. |
| `GROQ_API_KEY` | Required for drafting | Authenticates with the primary model provider. |
| `GEMINI_API_KEY` | Unset | Enables the optional fallback provider. |
| `GROQ_MODEL` | `llama-3.3-70b-versatile` | Primary model ID. |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Fallback model ID. |
| `LLM_TIMEOUT_SECONDS` | `60` | Timeout per provider attempt. |
| `LLM_MAX_RETRIES` | `2` | Retries per provider for transient errors. |
| `LLM_TEMPERATURE` | `0.3` | Sampling temperature. |
| `LLM_MAX_TOKENS` | `4096` | Maximum output tokens per model call. |
| `MAX_TASKS` | `6` | Maximum tasks in the initial plan. |
| `MAX_REVISIONS` | `2` | Maximum automatic revision passes per draft request. |
| `MAX_REQUEST_CHARS` | `6000` | Maximum length of the sanitized request. |
| `DB_PATH` | `data/agent_state.db` | SQLite checkpoint file. |
| `OUTPUT_DIR` | `generated_documents/` | Directory for Word exports. |

Groq runs first. If retries are exhausted for a transient error such as a timeout or rate limit, the app tries Gemini when configured. A provider HTTP 404 also triggers fallback when Gemini is configured. Authentication and invalid-request errors fail immediately.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/agent` | Start or continue a conversation, or finalize its draft. |
| `GET` | `/documents/{filename}` | Download a generated Word document. |
| `GET` | `/health` | Check server status and whether provider keys are configured. |

Set `TOKEN` to an issued access token and start a draft with a chat request.

```bash
curl -s http://127.0.0.1:8000/agent \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"request":"Create a three-month website redesign plan with milestones and risks."}'
```

Use the returned `session_id` in later chat requests and when finalizing. Replace the example ID below with the value from the response.

```bash
curl -s http://127.0.0.1:8000/agent \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"session_id":"replace_with_session_id","action":"finalize"}'
```

Responses include `response`, `session_id`, `status`, `todos`, `can_finalize`, `trace`, `sections`, `revision_count`, and `review_issues`. After export, `document` contains the filename and download URL.

If a drafting request returns HTTP 503 with a missing-key message, set `GROQ_API_KEY` and restart. The health endpoint reports configuration presence. A drafting request checks whether the provider accepts the configured key and model.
