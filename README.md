# Autonomous Document Agent

A FastAPI app for drafting and revising Word documents through chat. Describe the document you need, review the agent’s task list and section headings, and select **Finalize** to export a downloadable `.docx`.

The app uses LangGraph to run the drafting workflow, SQLite to save conversation state, and python-docx to generate Word files. The web interface uses Jinja2 and vanilla JavaScript.

## Architecture

The app uses one document agent. LangGraph coordinates its planning, drafting, review, and finalization steps.

```mermaid
flowchart LR
    UI["Browser chat"] --> API["FastAPI"]
    API --> Agent["Document agent (LangGraph workflow)"]
    Agent <--> Models["LLM providers (Groq, optional Gemini fallback)"]
    Agent <--> State[("SQLite session state")]
    Agent --> Export["Word export"]
    Export -->|"Download via FastAPI"| UI
```

### Detailed workflow

```mermaid
flowchart TD
    Browser["Browser · Jinja2 and vanilla JavaScript"]
    API["FastAPI · JWT-protected agent and download routes"]
    Service["Agent service"]
    Database[("SQLite · session checkpoints")]
    Models["LLM service · Groq primary, Gemini fallback"]
    Word["python-docx"]
    Files[("Generated Word files")]

    Browser -->|"Chat or finalize · POST /agent"| API
    Browser -->|"Download · GET /documents/{filename}"| API
    API --> Service
    API -->|"Serves export"| Files

    subgraph Graph["LangGraph workflow"]
        Understand["Understand request"]
        Plan["Plan tasks"]
        Execute["Draft or revise sections"]
        Review["Review draft"]
        Route{"Review outcome"}
        Ready["Return draft summary"]
        Reply["Answer question"]
        Finalize["Finalize draft"]

        Understand -->|"Draft or revise"| Plan
        Understand -->|"Question"| Reply
        Understand -->|"Finalize action"| Finalize
        Plan --> Execute --> Review --> Route
        Route -->|"Issues remain and revisions available"| Execute
        Route -->|"Approved or revision limit reached"| Ready
    end

    Service --> Understand
    Graph <-->|"Save and load session state"| Database
    Graph -->|"Model calls"| Models
    Finalize --> Word --> Files
```

## What this project does

Use the agent to turn a short brief or rough notes into an editable Word document. It can draft project plans, meeting minutes, proposals, reports, and standard operating procedures. In the browser, you can see which tasks the agent completed, which sections it drafted, and which issues its review flagged. You can ask for changes in the same conversation before exporting the draft.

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

Create or update `.env` in the repository root. Generate an API signing secret and paste the output into `JWT_SECRET`. Add your Groq API key and, optionally, a Gemini fallback key.

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

```dotenv
JWT_SECRET=replace_with_generated_secret
GROQ_API_KEY=your_groq_api_key_here
# GEMINI_API_KEY=your_gemini_api_key_here
```

```bash
python -m uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000> for the chat interface or <http://127.0.0.1:8000/docs> for the interactive API documentation. You can also start the app with `python run.py` in the activated environment, `bash run.sh` on Linux or macOS, or `.\run.bat` on Windows.

## Authentication

When you open the app directly on localhost, the backend issues an eight-hour JWT in an HTTP-only cookie. The browser sends it automatically for chat, finalization, and downloads. Reload the page to renew the cookie.

Automatic browser sessions are limited to direct loopback requests. Remote API clients authenticate with a bearer token.


Issue an eight-hour operator token from the activated environment on the server. Clients use the issued token. Keep `JWT_SECRET` on the server.

```bash
python -m app.auth
```

Send the token in the `Authorization: Bearer <token>` header. Operator tokens grant access to the same drafts and downloads. The chat page, API documentation, and health endpoint are public. In the interactive API docs, select **Authorize** and enter the token. Generate a fresh token when it expires.

## Usage

For example, here's how to create a website redesign plan in the browser.

1. Open <http://127.0.0.1:8000> in your browser. The backend starts your local browser session automatically, so you can go straight to the chat.
2. Send this prompt in the chat.

   > Draft a three-month website redesign plan for the product team. Include objectives, milestones, owners, and a risk table. Use role names for owners where names are missing.

3. Check the task statuses, section headings, and review issues. To revise the draft, send a follow-up such as “Add an accessibility review before launch and assign it to the design lead.”
4. Select **Finalize to Word**, then **Download Word document**. Open the downloaded `.docx` in Word to review or edit it.
5. Select **New conversation** when you're ready to start a separate draft.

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

| Method | Path | Access | Purpose |
| --- | --- | --- | --- |
| `POST` | `/agent` | Local browser cookie or bearer token | Start or continue a conversation, or finalize its draft. |
| `GET` | `/documents/{filename}` | Local browser cookie or bearer token | Download a generated Word document. |
| `GET` | `/health` | Public | Check server status and whether provider keys are configured. |

On the server, issue a token and start a draft. The examples below use Bash.

```bash
TOKEN="$(python -m app.auth)"
curl -sS http://127.0.0.1:8000/agent \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"request":"Create a three-month website redesign plan with milestones and risks."}'
```

Use the returned `session_id` in later chat requests and when finalizing. Replace the example ID below with the value from the response.

```bash
curl -sS http://127.0.0.1:8000/agent \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"session_id":"replace_with_session_id","action":"finalize"}'
```

Responses include `response`, `session_id`, `status`, `todos`, `can_finalize`, `trace`, `sections`, `revision_count`, and `review_issues`. After export, `document` contains the filename and download URL.

Download the export using the relative path from `document.download_url`.

```bash
curl --fail --show-error \
  -H "Authorization: Bearer $TOKEN" \
  -o draft.docx "http://127.0.0.1:8000/documents/replace_with_filename.docx"
```

## Troubleshooting

| Response | What to check |
| --- | --- |
| HTTP 401 | Reload the local browser app to renew its cookie. API clients can issue a fresh bearer token. |
| HTTP 503 with an authentication configuration error | Set `JWT_SECRET` to a generated secret of at least 32 bytes and restart. |
| HTTP 503 with a missing Groq key error | Set `GROQ_API_KEY` and restart. |

`/health` reports whether provider keys are configured. A drafting request checks whether the provider accepts the configured key and model.
