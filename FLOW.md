# How Team-Zero built the BidIQ flow

This is the build record for BidIQ: an evidence-backed RFP → bid engine.  
It answers three questions: **Should we bid?** / **What to propose?** / **Did we answer?**

Hackathon team: **Team-Zero**.  
Commands live in `CHEATSHEET.md`. The original 47-section problem brief is `readme.md`; this file is what we actually shipped.

---

## 1. What we chose not to build

The brief describes many thin agents (intake, eligibility, competitive intel, pricing, legal, etc.). We collapsed that into **one sequential pipeline** so a demo can finish in a few minutes with Groq.

MVP is:

1. Upload / pick an RFP  
2. Extract atomic requirements  
3. Retrieve evidence from our DOCX pack (RAG)  
4. Score bid fit (capability check)  
5. Generate a proposal (LLM + citations)  
6. Reverse-RFP validation (did the bid answer the RFP?)

Deferred on purpose: FastAPI, Postgres, reranker, multi-agent swarm, human-in-the-loop editor.

---

## 2. Stack

| Piece | Choice |
| --- | --- |
| UI | Streamlit (`ui/streamlit_app.py`) |
| Orchestration | LangGraph (`app/workflow.py`) |
| LLM | Groq Llama 3.3 70B (also OpenAI / Gemini via sidebar) |
| Structured output | Prompt for JSON + Pydantic (`app/json_llm.py`) |
| Knowledge index | Chroma + MiniLM (`DefaultEmbeddingFunction`) |
| Documents | `python-docx` |
| Identity in bids | `BIDIQ_COMPANY_NAME` (default NovaGen Consulting Services) |

Incoming RFPs are **inputs**. Capability / case study / compliance / past bid / resource docs are **evidence**. Past RFPs in the pack are **demo inputs**, not retrieved as proof that we can meet the new RFP.

---

## 3. Knowledge pack (how RAG was created)

Source folder:

`Documents_team-zero-20260817T052208Z-1-001/Documents_team-zero/`

| Folder | Indexed as | Used as evidence? |
| --- | --- | --- |
| `Capability_docs` | `capability` | Yes |
| `Casestudies` | `case_study` | Yes |
| `Compliance_docs` | `compliance` | Yes |
| `Past bids` | `past_bid` | Yes |
| `Resource_profiles` | `resource` | Yes |
| `Past_rfps` | `past_rfp` | **No** (sample RFPs only) |

Ingest (`app/knowledge.py`):

1. Walk every `.docx`  
2. Split text (~1100 chars, 180 overlap)  
3. Embed locally and store in `.bidiq/chroma/`  
4. Metadata: filename, folder type, relative `document_id`

First successful index: **661 chunks**.

Create / refresh:

```powershell
.\.venv\Scripts\python.exe -m app.knowledge
```

Or Streamlit sidebar: **Ingest / update knowledge base**. Rebuild wipes the collection first.

Known pack issues we left as-is for the demo:

- Capability docs are mostly aviation/Azure, with `(1)/(2)` duplicate files  
- Compliance files are policy templates, not certificate PDFs  
- Names mix **NovaGen / KnovaGEN** (capabilities, cases) and **CodeForge Dynamics** (past bids + roster)

---

## 4. End-to-end flow

```mermaid
flowchart LR
  A[RFP DOCX] --> B[extract]
  B --> C[retrieve]
  C --> D[fit]
  D --> E[generate]
  E --> F[validate]
  F --> G[Streamlit tabs]

  subgraph kb [Knowledge base]
    D1[Capability]
    D2[Case studies]
    D3[Compliance]
    D4[Past bids]
    D5[Resources]
  end

  kb --> C
```

LangGraph graph (`app/workflow.py`):

`START → extract → retrieve → fit → generate → validate → END`

Demo RFPs (intended order):

1. `01_Gamma_Agentic_AI_RFP.docx` — stronger match  
2. Fizer healthcare — mixed  
3. JPM KYC — weaker  

When the selected RFP sits inside the pack, its `document_id` is **excluded** from retrieval so the engine cannot quote the incoming RFP as if it were our past work.

---

## 5. Step by step (how each stage was built)

### 5.1 Extract — LLM prompt

File: `app/extract.py`

One prompt asks the model to:

- Pull client, project, deadline, objective  
- Split compound asks into **atomic** requirements (`REQ-001` …)  
- Classify category, mandatory, priority  
- Cap at 40 requirements  

Output is validated as `RfpExtraction` (`app/models.py`).

Groq Llama 3.3 does **not** support `json_schema` structured output. We:

- Use JSON object mode  
- Coerce aliases (`id` → `requirement_id`, `description` → `requirement`)  
- Do **not** retry parse errors three times (that wasted tokens on the first Gamma run)

### 5.2 Retrieve — no LLM

File: `app/knowledge.py` + `retrieve_for_requirements` in `app/fit.py`

For each requirement, query = `{category} {requirement text}`.  
Filter to evidence types only. Keep top **5** hits (cosine similarity on MiniLM).

This is the only place company knowledge enters the rest of the pipeline.

### 5.3 Fit — LLM prompt + Python scoring

File: `app/fit.py`

Requirements are judged in batches of **6**. The prompt says:

- Score **only** from retrieved excerpts  
- Never use world knowledge  
- `FULLY_MET` / `PARTIALLY_MET` / `NOT_MET` / `UNKNOWN`  
- Absence of evidence is **UNKNOWN**, not `NOT_MET`

Python then scores:

| Status | Points |
| --- | --- |
| FULLY_MET | 1.0 |
| PARTIALLY_MET | 0.5 |
| UNKNOWN | 0.25 |
| NOT_MET | 0.0 |

Mandatory items get weight 5. Any mandatory `NOT_MET` → **NO-GO**. Mandatory unknown/partial → **PROCEED WITH CONDITIONS**. Else score ≥ 80% PROCEED, ≥ 55% conditions, else NO-GO.

First live Gamma run: **57% fit, NO-GO**, driven by `REQ-027`.

### 5.4 Generate — LLM prompt (the final bid)

File: `app/generate.py`

This is **not** a filled Word template. It is **one prompt** that asks the model to write a proposal as JSON sections:

- Executive summary  
- Client understanding  
- Proposed solution  
- Architecture and technology  
- Relevant experience  
- Security and compliance  
- Delivery and resources  
- Risks and assumptions  
- Citations (filenames)

The prompt is filled with:

- Client / project / objective / deadline from extract  
- Bid-fit recommendation and overall %  
- Up to 40 lines: `REQ-001 [FULLY_MET] … | evidence: filename.docx`

Hard rules in that prompt:

- Only claim what the evidence filenames / statuses support  
- If status is UNKNOWN or NOT_MET, admit the gap  
- Cite filenames in parentheses  
- No invented pricing  

Python then renders markdown: heading, recommendation line, then each section. That is what the **Generated bid** tab shows.

System message (all JSON calls, `app/json_llm.py`): return JSON only, exact snake_case field names. A coerce layer maps Groq camelCase if the model ignores that.

### 5.5 Validate — second LLM prompt

File: `app/validate.py`

Does **not** rewrite the bid. It reads the generated markdown and the requirement list and returns:

- Per-requirement PASS / WARNING / FAIL  
- Unsupported claims (numbers, certs, SLAs not grounded in evidence notes)

Coverage is a simple average (PASS=1, WARNING=0.5, FAIL=0). Gamma first run: **25%** coverage — generate is one pass and often omits requirements.

---

## 6. User interface

Streamlit app: `ui/streamlit_app.py`  
Theme: `.streamlit/config.toml` + `ui/styles.css`

Sidebar:

- Team-Zero branding  
- Bidding as NovaGen  
- Provider + model + API key (session, optional save to `.env`)  
- Ingest / rebuild knowledge base  

Main:

- Sample RFP or upload  
- Run pipeline with live step status  
- Tabs: Requirements, Bid fit, Traceability, Generated bid, Validation, Logs & cost  

Each run is saved under `.bidiq/runs/` with token counts and estimated USD (list price, even on Groq free tier). Logs: `.bidiq/logs/bidiq.log` (API keys redacted).

---

## 7. File map

```
app/
  workflow.py      LangGraph: extract → retrieve → fit → generate → validate
  extract.py       RFP → requirements (prompt)
  knowledge.py     ingest + retrieve
  fit.py           RAG query loop + fit prompt + score
  generate.py      bid prompt → markdown
  validate.py      reverse-RFP prompt
  json_llm.py      Groq JSON, coerce, retries
  llm.py           groq / openai / google clients
  models.py        Pydantic schemas
  documents.py     DOCX text
  config.py        paths, weights, company / team name
  errors.py        PARSE / RATE_LIMIT / LLM
  logging_setup.py rotating log + secret redact
  usage.py         token → USD estimate
ui/streamlit_app.py
tests/             scoring, coerce, observability
```

---

## 8. Design rules we kept

1. **Fit is evidence-only.** The judge prompt forbids world knowledge.  
2. **UNKNOWN ≠ NOT_MET.** Missing RAG hits are a gap, not a hard fail — unless we later mark it NOT_MET from contradicting text.  
3. **Mandatory veto.** One unmet shall/must can NO-GO the deal even if overall % looks middling.  
4. **Incoming RFP is not evidence.** Exclude its `document_id` at retrieve time.  
5. **Generate must honor fit.** The bid prompt includes the recommendation so a NO-GO is visible in the executive summary, not hidden by sales prose.  
6. **Validate is a critic, not an editor.** It scores coverage; a human would fix the markdown next.

---

## 9. First successful end-to-end run

| | |
| --- | --- |
| RFP | `01_Gamma_Agentic_AI_RFP.docx` |
| Extract | 40 requirements, Gamma Air Lines |
| Retrieve | 5 hits × 40 requirements from 661 chunks |
| Fit | 57%, NO-GO (`REQ-027`) |
| Generate | 8 proposal sections |
| Validate | 25% coverage, 3 unsupported claims |
| Cost | ~$0.027 estimated · ~43k tokens · ~10 LLM calls · ~2.7 min |

That run proved the wiring: parse bugs on extract/generate were coerced, RAG returned real filenames, and the UI could show traceability plus a downloadable `proposal.md`.

---

## 10. What a teammate should demo

1. Ingest if chunks = 0  
2. Sidebar LLM = Groq (key already in `.env` or pasted)  
3. Sample RFP = Gamma → Run  
4. Walk tabs: requirements → fit chart → open a full-met vs unknown expander → generated bid citations → validation FAILs  

Then optionally Fizer / JPM to show mixed vs weak evidence, without claiming the knowledge pack is a complete bid library.
