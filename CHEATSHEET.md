# BidIQ command cheatsheet

How the pipeline was built: **[FLOW.md](FLOW.md)** (Team-Zero).

All commands are **PowerShell**, from `C:\Users\user\Desktop\BidIQ`.

---

## 1. First-time setup

```powershell
cd C:\Users\user\Desktop\BidIQ
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
copy .env.example .env
```

If activation is blocked:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
.\.venv\Scripts\Activate.ps1
```

Edit `.env` and set **one** provider:

```
BIDIQ_LLM_PROVIDER=openai
OPENAI_API_KEY=your_key_here
BIDIQ_LLM_MODEL=gpt-4o-mini
```

Groq:

```
BIDIQ_LLM_PROVIDER=groq
GROQ_API_KEY=your_key_here
BIDIQ_LLM_MODEL=llama-3.3-70b-versatile
```

Google Gemini:

```
BIDIQ_LLM_PROVIDER=google
GOOGLE_API_KEY=your_key_here
BIDIQ_LLM_MODEL=gemini-2.0-flash
```

Optional:

```
BIDIQ_COMPANY_NAME=NovaGen Consulting Services
```

---

## 2. Every session (daily)

Do **not** run `streamlit` from system PowerShell — it is only installed in `.venv`.
If `Activate.ps1` is blocked, skip activation and call the venv Python:

```powershell
cd C:\Users\user\Desktop\BidIQ
.\.venv\Scripts\python.exe -m streamlit run ui\streamlit_app.py
```

Optional: allow scripts for this user, then activate:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
.\.venv\Scripts\Activate.ps1
streamlit run ui\streamlit_app.py
```

Open http://localhost:8501

Stop the app: `Ctrl+C` in that terminal.

Deactivate venv (only if you activated):

```powershell
deactivate
```

---

## 3. Knowledge base

Ingest current DOCX pack (skip files already indexed):

```powershell
.\.venv\Scripts\Activate.ps1
python -m app.knowledge
```

Rebuild from scratch after you replace / rename docs:

```powershell
python -c "from app.knowledge import ingest_knowledge_base; print(ingest_knowledge_base(rebuild=True))"
```

Check chunk count:

```powershell
python -c "from app.knowledge import collection_count; print(collection_count())"
```

Smoke-test retrieval:

```powershell
python -c "from app.knowledge import retrieve; hits=retrieve('ISO 27001 GenAI Azure healthcare', k=5); [print(h.source, h.document_type, h.relevance) for h in hits]"
```

Also available in the Streamlit sidebar: **Ingest / update knowledge base** and **Rebuild knowledge base**.

---

## 4. Run the app (variants)

Default (browser opens, usually http://localhost:8501):

```powershell
streamlit run ui\streamlit_app.py
```

Specific port:

```powershell
streamlit run ui\streamlit_app.py --server.port 8501
```

Do not auto-open browser:

```powershell
streamlit run ui\streamlit_app.py --server.headless true
```

---

## 5. Tests

Scoring tests (no pytest required):

```powershell
python -c "from tests.test_scoring import test_mandatory_veto_is_nogo, test_unknown_is_not_not_met; test_mandatory_veto_is_nogo(); test_unknown_is_not_not_met(); print('ok')"
```

If pytest is installed:

```powershell
pip install pytest
python -m pytest tests\test_scoring.py -q
```

---

## 6. Dependencies

Install / refresh:

```powershell
pip install -r requirements.txt
```

Freeze what is actually installed:

```powershell
pip freeze
```

---

## 7. Git (only when you want it)

```powershell
git status
git add app ui tests requirements.txt .env.example .gitignore CHEATSHEET.md
git commit -m "Add BidIQ ingest, extract, fit, generate, and Streamlit UI."
```

Do **not** commit `.env` or `.bidiq\`.

---

## Useful paths

| What | Where |
| --- | --- |
| Knowledge docs | `Documents_team-zero-20260817T052208Z-1-001\Documents_team-zero\` |
| Vector index | `.bidiq\chroma\` |
| Uploaded RFPs | `.bidiq\uploads\` |
| Env file | `.env` |
| UI | `ui\streamlit_app.py` |
| App log | `.bidiq\logs\bidiq.log` |
| Per-run cost JSON | `.bidiq\runs\` |

---

## 8. Logs and cost

Tail the log:

```powershell
Get-Content .bidiq\logs\bidiq.log -Tail 80
```

List saved runs (tokens + estimated USD):

```powershell
Get-ChildItem .bidiq\runs\ | Sort-Object LastWriteTime -Descending
```

Watch live:

```powershell
Get-Content .bidiq\logs\bidiq.log -Wait -Tail 20
```

Costs are **estimates** from published $/1M token rates (Groq Llama 3.3 70B: $0.59 in / $0.79 out). Free-tier Groq still reports tokens; USD is what it would cost on paid usage.

After you update Word docs, re-run `python -m app.knowledge` (or Rebuild in the sidebar).
