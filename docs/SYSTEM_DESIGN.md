# System Design Document — Mermaid Maritime Signal Engine

**Status:** Proof of Concept · **Author:** Candidate work sample · **Date:** 2026-07-17

## 1. Purpose and scope

Mermaid Maritime is building an AI-driven top-of-funnel sales engine: join purchased
maritime market data with the group's own emails, CRM knowledge and call
transcripts to detect buying triggers and hand qualified leads to its
business units (ECS — container services; Mermaid Maritime Vietnam — ship
management, crewing, marine services).

This PoC implements the full logical pipeline end-to-end on realistic sample
data: **ingest → extract → resolve → qualify → serve**, with Claude as the
primary decision-maker at every semantic step. It is intentionally small in
infrastructure (SQLite, local FastAPI) and intentionally serious about the
parts that are hard to retrofit later: the LLM task contracts, the entity
resolution design, the audit trail, and testability without credentials.

Out of scope for the PoC (covered in §8–§12 as production design): real
connectors, EU cloud deployment, vector retrieval / RAG, speech-to-text,
human-review UI.

## 2. Assumptions

The job description leaves several requirements open; per instructions, each
assumption is documented and the code references them by ID.

| ID | Assumption | Rationale / impact |
|----|-----------|--------------------|
| **A1** | Email arrives via **Microsoft Graph** `/messages` payloads with application permissions; the PoC fixture mirrors that JSON shape. | Swapping the fixture read for a Graph delta query changes the connector, not the data model. |
| **A2** | CRM data is available as **CSV exports** (accounts + contacts), not a live API. | The JD says "CRM exports". Contact email domains are folded into accounts to enable deterministic domain matching. |
| **A3** | Call transcripts arrive **already transcribed and diarized** (speech-to-text is an upstream concern, listed as nice-to-have in the JD). | The transcript loader consumes speaker turns; an Azure AI Speech / Whisper stage slots in front without changing anything downstream. |
| **A4** | Purchased market data provides (a) a **company registry** and (b) a **vessel event stream** (port calls, acquisitions) keyed by **IMO number**. | Modeled on Lloyd's List Intelligence / MarineTraffic-style feeds. IMO is the one globally reliable join key in maritime data — the design leans on it. |
| **A5** | The lead destinations are business units (**ECS**, **Mermaid Maritime Vietnam**, and **Offshore**); routing granularity is business unit, not product line. | Five group companies exist; the JD names ECS and Mermaid, Offshore was added as a worked example. Adding a BU = one `BusinessUnit` enum member + one qualifier prompt block (the schema derives its enum from the model, so there is a single source of truth). |
| **A6** | A "buying trigger" requires **private signal** (email/call/CRM evidence of intent). | Prevents spamming sales with every port call. See A7. |
| **A7** | **Public market activity alone is context, not a lead.** A company with a scheduled Vietnam port call but no private signal is not qualified (verified by test). In production this becomes a configurable "watchlist" tier instead of a hard drop. | Keeps precision high for a two-person team's credibility with sales; the data is retained so the rule can be relaxed later. |
| **A8** | **Lead scoring blends four factors**: explicitness of intent, corroboration between private and public signal, existing relationship strength (dormant/active > cold), recency. Exact weights are the LLM's judgment guided by the prompt, not a hand-tuned formula. | LLM-first requirement; weights can later be constrained once a labeled outcome set exists (§11). |
| **A9** | An **"uncertain" entity-resolution verdict routes to human review** rather than being auto-merged or auto-dropped. The PoC persists the verdict; the review UI is roadmap. | Wrong merges poison the graph and are expensive to unwind; the prompt explicitly instructs the model to prefer `uncertain` over guessing. |
| **A10** | EU hosting targets **Azure** (region *West Europe* or *Sweden Central*). | The group's email is Microsoft 365, so Graph auth, identity (Entra ID) and data residency line up naturally. AWS/GCP equivalents are noted in §8. |
| **A11** | Model default is **`claude-opus-4-8`**; cost tiering (e.g. Haiku for first-pass extraction) is an optimization to be justified by evals, not a starting assumption. | Start with maximum quality, measure, then tier down where evals prove it safe. |
| **A12** | Demo data is **synthetic but structurally realistic** (name variants, HTML email bodies, dormant accounts, spam). No real personal data is used in the PoC. | GDPR-safe development; the messiness patterns are what the pipeline must actually survive. |

## 3. Architecture (PoC)

```mermaid
flowchart TD
    subgraph sources [Data sources]
        A1[Microsoft Graph email JSON]
        A2[CRM export CSV]
        A3[Call transcripts JSON]
        A4[Market data: registry + vessel events]
    end
    subgraph ingest [1. Ingestion / normalization]
        B[SourceDocument / CanonicalCompany / VesselRecord / MarketEvent]
    end
    subgraph llm [LLM-first core - Claude, JSON-schema structured outputs]
        C[2. Extract entities + buying signals]
        D[3. Entity resolution: blocking then LLM adjudication]
        E[4. Qualify: signals JOIN market events per company]
    end
    F[(SQLite: documents, companies, signals, resolutions, leads)]
    G[FastAPI: /leads /resolutions /signals /stats]
    sources --> B --> C --> D --> E --> F --> G
```

**Stage boundaries are typed** (Pydantic models), so every stage is unit
testable and every artifact is serializable to storage and to the API.

## 4. LLM-first design

The JD screens explicitly for an LLM-first mindset. Concretely, in this PoC
the LLM **is** the extractor, the resolution adjudicator and the qualifier —
there is no traditional NER model, no rules engine making final calls.

Three Claude tasks share one backend interface (`llm.py`):

| Task | Input | Output (JSON-schema enforced) |
|---|---|---|
| `extract` | one normalized document | entities + typed buying signals, each with a **verbatim evidence quote** and confidence |
| `resolve` | one mention + blocked candidate shortlist | `match / no_match / uncertain`, candidate id, confidence, written rationale |
| `qualify` | one company: CRM context + private signals + joined market events | qualified?, trigger type, business unit, 0–100 score, sales-ready summary, next action |

Implementation choices:

- **Structured outputs** (`output_config.format` with `json_schema`) —
  guarantees parseable, schema-valid responses; no regex post-processing of
  model output.
- **Stop-reason handling** — `refusal` and `max_tokens` raise typed errors
  rather than silently producing partial data.
- **Deterministic short-circuits where certainty is cheap** — exact email
  domain and exact IMO matches never call the model. LLM-first means the
  model owns the *judgment calls*, not that every trivial lookup burns tokens.
- **Offline mock backend** — the same interface backed by regex/string
  similarity so the pipeline runs in CI and demos without credentials. It
  pins the *contract* (schemas, evidence quotes, "newsletters produce no
  signals"), not model quality. Task-level payloads are passed alongside the
  rendered prompt so the mock never re-parses prompt text.
- **Prompts encode domain judgment** — e.g. the resolution prompt warns that
  shared generic tokens ("Pacific", "Ocean", "Lines") are not evidence of
  identity, and instructs the model to prefer `uncertain` over guessing (A9).

## 5. Entity resolution (the core technical challenge)

The hard join is *public market signal ↔ private relationship data*. The same
organization appears as `Baltic Bridge Shipping A/S` (CRM), `Baltic Bridge
Shipping` (email signature), `BalticBridge Shipping` (transcribed speech) and
as the operator of IMO 9412345 (market feed).

Resolution ladder — cheapest certainty first:

1. **Exact email-domain match** — sender domain equals a registry domain
   (seeded from CRM contacts). Deterministic, confidence 0.99.
2. **Exact IMO match** — vessel mentions resolve through the vessel registry
   to the operator company. IMO numbers are globally unique (A4).
3. **Exact normalized-name match** — legal suffixes (A/S, Pte Ltd, JSC, …)
   stripped, casing/punctuation normalized.
4. **Blocking + LLM adjudication** — candidate generation (token overlap +
   character similarity, recall-oriented threshold) bounds cost to
   O(mentions × shortlist); Claude makes the final call with a persisted
   rationale.

Design properties:

- **Auditability** — every decision (including the deterministic ones) is a
  `Resolution` row: mention, verdict, confidence, method, rationale. Served
  at `/resolutions`. When sales asks "why did this lead appear?", the answer
  is queryable.
- **Asymmetric error costs** — a false merge poisons the company graph; a
  missed merge only delays a lead. Hence the `uncertain` verdict + human
  review route (A9) and a conservative match threshold in the mock. The
  sample data carries a deliberate near-collision: `Pacific Star Maritime
  Co` (KR) and `Pacific Star Shipping Pte Ltd` (SG) are two distinct
  entities sharing the generic tokens "Pacific Star". A market event
  (EVT-005) whose feed reports the operator as the unqualified "Pacific
  Star" resolves to `uncertain` — blocking shortlists both, adjudication
  refuses to guess — and is visible at `/resolutions`, while the two full
  names resolve deterministically and apart.
- **Registry growth** — market-registry companies that normalize to an
  existing CRM account become aliases; genuinely new companies (Meridian)
  enter the registry so private signals can attach to them even before any
  CRM record exists.
- **Caching** — resolution decisions are cached per normalized mention within
  a run; in production this becomes a persistent decision store so the same
  alias is never adjudicated twice.
- **Semantic blocking at scale** — rung 4's candidate generation upgrades from
  token/character similarity to embedding k-NN (§8 retrieval layer), so
  variants that share no characters — mis-transcribed, translated or
  abbreviated names — still surface as candidates. The LLM adjudication and the
  `uncertain` route are unchanged: this only raises shortlist recall, it never
  auto-merges. Near-collisions like the two "Pacific Star" entities are pushed
  *into* the shortlist for the model to keep apart, not merged by similarity.

## 6. Trigger detection and lead scoring

Signals are typed (`rfq_intent`, `service_need`, `capacity_constraint`,
`crewing_need`, `route_expansion`, `dissatisfaction_with_incumbent`,
`dry_docking_plan`) and grouped by resolved company. Qualification then joins them with the
company's market events and CRM relationship, and the LLM decides trigger,
business unit, score and recommended action (A8).

Every lead carries an **evidence list** spanning sources — market events,
document quotes, CRM context — so a salesperson (and later, an eval harness)
can verify the trigger in one glance. The Baltic Bridge lead in the demo
cites an email, a call, a port-call event and the CRM prospect record.

At scale, qualification becomes **retrieval-augmented**: before scoring a
company the pipeline pulls that company's most relevant historical documents
and signals from the vector store (§8) and adds them to the qualify prompt with
citations — answering the JD's "what else do we know about this company?"
without every relevant fact having to sit in the current batch. Retrieved
chunks keep their `document_id`, so they extend the same evidence list rather
than becoming unsourced context, and the model still owns the trigger / BU /
score decision.

## 7. Data model

Logical model (physical: SQLite in the PoC, Postgres in production):

- `documents` — normalized unstructured items (email, transcript, CRM note)
- `companies` — canonical registry (CRM-seeded, market-enriched; aliases + domains)
- `vessels` — IMO-keyed registry linking vessels to operators
- `market_events` — purchased feed events
- `signals` — extracted buying signals with evidence quotes (FK → documents)
- `resolutions` — the ER audit trail (FK → documents/companies)
- `leads` — scored output with the full evidence list
- `embeddings` — vectors of documents/signals and normalized company names for
  retrieval (FK → source row; `embedding_model_version`; EU-resident, cascades
  on deletion). PoC has none; production adds this via `pgvector` (§8).

## 8. Production architecture (EU)

Target: Azure, region West Europe / Sweden Central (A10).

```mermaid
flowchart LR
    subgraph azure [Azure EU region]
        subgraph ingestion [Ingestion]
            GR[Graph delta sync - Mail.Read app permission]
            CRM[CRM export drop - Blob + Data Factory]
            STT[Call audio - Azure AI Speech STT]
            MKT[Market data API poller]
        end
        Q[Queue - Service Bus]
        W[Pipeline workers - Container Apps jobs]
        PG[(Azure PostgreSQL + pgvector - Flexible Server)]
        EMB[Embedding API - Azure OpenAI / multilingual]
        KV[Key Vault]
        API[Lead API + review UI - Container Apps]
        MON[Monitor / Log Analytics]
    end
    CL[Claude API - Anthropic]
    CRMOUT[CRM / sales inbox]
    ingestion --> Q --> W
    W <--> CL
    W <--> EMB
    W <--> PG
    API --> PG
    API --> CRMOUT
    KV -.secrets.-> W
    W -.traces.-> MON
```

Key decisions:

- **Batch-first cadence.** Top-of-funnel leads do not need sub-minute
  latency. Hourly incremental syncs (Graph delta tokens; market feed polls)
  keep the system simple, idempotent and cheap. Anthropic **Message Batches**
  (50% cost) fit the extraction workload naturally.
- **LLM data flow.** Claude API calls carry only the minimum document text
  needed per task. Options for EU processing are a commercial decision to
  make with the CEO: Anthropic API with a data-processing addendum and
  region controls where available, or Claude via a cloud provider's EU
  regions. The backend interface isolates this choice to one class.
- **Idempotency & replay.** Every source item has a stable id; pipeline
  stages upsert. Re-running a day is safe — required for backfills and for
  prompt-version migrations.
- **Prompt/versioning discipline.** Task prompts and schemas are code,
  reviewed in PRs; each stored decision records the backend + model version
  so results are attributable (PoC stores `method`; production adds
  `model_id`, `prompt_version`).

AWS/GCP equivalents: SQS/PubSub, ECS/Cloud Run jobs, RDS/Cloud SQL,
Secrets Manager — the design is provider-portable; A10 picks Azure for the
Microsoft 365 gravity.

### Speech-to-text (call transcription)

The PoC assumes transcripts arrive already transcribed and diarized (A3); in
production this is a real ingestion stage. The design intent is that **STT
slots in front of the existing transcript loader without changing anything
downstream** — the contract between the two is diarized-turns JSON, exactly
the shape `load_transcripts` already consumes (`call_id`, `occurred_at`,
`duration_minutes`, `turns: [{speaker, text, start, end}]`).

```mermaid
flowchart LR
    AUD[Call audio - blob / recording API] --> STT[Azure AI Speech - batch transcription]
    STT --> DIA[Diarization - speaker turns]
    DIA --> J[Diarized-turns JSON - stable call_id]
    J --> LT[load_transcripts - unchanged]
    LT --> EX[extract - §4]
```

Key decisions:

- **Backend.** **Azure AI Speech batch transcription** is the default — it fits
  the Microsoft 365 / Azure gravity (A10), does speaker diarization in one
  service, and keeps audio in-region. The portable alternative is **Whisper**
  (self-hosted) for transcription plus **`pyannote.audio`** for diarization.
  Either way it sits behind **one class, exactly as `llm.py` isolates the Claude
  backend** — swapping providers touches one file.
- **Multilingual.** The corpus spans Vietnamese / Danish / English (same note as
  the embedding backend in the retrieval layer), so the transcription model must
  be multilingual and language-detected per call, not English-only.
- **Timestamps are captured up front.** Each turn carries `start`/`end` even
  though the current loader ignores them — this lets a lead's evidence quote
  deep-link back to the exact audio offset when a salesperson verifies a trigger
  (extends the §6 evidence list to the audio source).
- **Transcription quality is an ER input, not just a transcript concern.** Company
  names spoken over a phone line come through mis-spelled — the design's worked
  example is `BalticBridge Shipping` (§5). This is precisely why rung 4 of the
  resolution ladder upgrades to **semantic blocking** (§5, retrieval layer) and
  why the `uncertain` route (A9) exists: STT noise surfaces as a resolution
  problem, and the pipeline is already built to absorb it rather than to trust a
  clean string match.
- **Idempotency & replay.** The stage emits a stable `call_id`; downstream stages
  upsert, so re-transcribing a call (e.g. after a model upgrade) is a safe
  backfill — mirroring the idempotency discipline above. Each transcript records
  the STT `model_version`, matching the `model_id` / `prompt_version` attribution
  pattern.
- **GDPR.** Raw call audio is personal data of both employees and counterparties
  (§9): it is EU-resident, access is restricted to data engineering, and it gets
  its own retention clock (shorter than the derived transcript — the audio is the
  most sensitive artifact and the least reused once turns exist).
- **Evaluation.** STT quality feeds the §11 eval suite: word error rate and
  diarization error rate on a labeled call set, plus the end-to-end effect on
  extraction precision — a transcript is only "good enough" when the signals
  extracted from it match the signals a human hears.

### Retrieval layer (vector store & RAG)

Three points in the pipeline gain from semantic retrieval once data volume
grows. The invariant across all three: **retrieval widens what the model sees;
it never makes the final merge or qualify decision.** This keeps the LLM-first,
deterministic-where-cheap discipline of §4 intact — RAG enters only where the
value is *judgment over more context*, never where an exact key (domain, IMO,
normalized name) already answers deterministically.

| Where | What retrieval adds | Guardrail |
|---|---|---|
| `resolve` (§5, rung 4) | **Semantic blocking** — ANN k-NN over normalized company-name embeddings recalls variants that share no characters (transcription errors, translations, abbreviations) that token/char similarity misses. | Only expands the shortlist; LLM adjudication + `uncertain` (A9) still decide. The "Pacific Star" near-collision is pushed *into* the shortlist, never merged by similarity. |
| `qualify` (§6) | **RAG context** — retrieve top-k historical documents/signals about the company being scored and add them, with citations, to the qualify prompt ("what else do we know about this company?"). | Each retrieved chunk carries its `document_id`, so it lands in the lead's evidence list — no unsourced context. |
| `extract` | **Few-shot retrieval** — once a golden set exists (§11), retrieve the most similar labeled extractions as in-context examples for unusual documents. | Examples only; the JSON-schema-enforced output contract is unchanged. |

Infrastructure decisions:

- **Store.** `pgvector` on the same Azure PostgreSQL Flexible Server — vectors
  live beside the rows they describe, with no new datastore to operate. A
  dedicated engine (Azure AI Search, Qdrant) is justified only past ~10M
  vectors or when hybrid lexical+vector ranking is needed.
- **Embedding backend.** Anthropic exposes no embedding endpoint, so embeddings
  come from a separate model (Azure OpenAI `text-embedding-3`, or a multilingual
  model — the corpus spans Vietnamese / Danish / English). It sits behind **one
  class, exactly as `llm.py` isolates the Claude backend**; swapping providers
  touches one file.
- **Indexing.** Embedding runs as a Container Apps worker off the same Service
  Bus queue — idempotent and replayable via stable source ids. Re-embedding on
  a model change is a backfill job. Each vector stores `embedding_model_version`
  for attribution, mirroring the `model_id` / `prompt_version` discipline above.
- **Retrieval quality is evaluated, not assumed.** Retrieval hit-rate and the
  end-to-end effect on ER recall and lead precision go into the §11 eval suite
  before RAG is trusted in the qualify path.

## 9. Security & GDPR

Emails and transcripts are personal data of employees and counterparties;
purchased feeds may include names of crew/contacts. Controls, in order of
leverage:

1. **Purpose limitation & minimization** — only sales-relevant mailboxes are
   in scope (Graph application permission scoped with an application access
   policy to named shared mailboxes, not org-wide `Mail.Read`). Extraction
   stores signals + short verbatim quotes, not full bodies, once the
   pipeline is trusted; raw documents get a retention clock (e.g. 90 days).
2. **EU residency** — all storage and compute in EU regions (A10); LLM
   processing per the §8 decision, under a DPA with subprocessor review.
3. **Access control** — Entra ID; sales sees leads and evidence, only data
   engineering sees raw documents; service identities are managed
   identities, secrets in Key Vault.
4. **Auditability** — the resolutions/leads tables double as the processing
   record; every automated decision about a person/company is explainable
   (rationale text) — useful for both GDPR Art. 22-adjacent questions and
   sales trust.
5. **Data-subject requests** — deletion cascades from `documents` via FKs;
   canonical companies (legal entities) survive personal-data deletion.
   Embeddings (§8 retrieval layer) are personal data too: they are EU-resident
   and cascade with their source row, so an erased document leaves no vector
   behind.
6. **Secrets hygiene** — no keys in code or prompts; `.env` is git-ignored;
   the PoC reads `ANTHROPIC_API_KEY` from the environment only.

## 10. Cost & performance controls

- **Blocking** bounds resolution calls; **exact paths** (domain, IMO) cost
  zero tokens; **decision caching** dedupes repeated aliases.
- **Prompt caching**: the long task system prompts are stable by design
  (documents go in the user turn) → cache hits on every call.
- **Message Batches API** for the nightly/hourly extraction fan-out (−50%).
- **Model tiering** only after evals (A11): if Haiku matches Opus on the
  extraction golden set, tier extraction down; keep the highest-capability
  model on resolution adjudication, where errors compound.
- **Embeddings** (§8 retrieval layer) are cheap relative to generation and are
  cached by `(source_id, embedding_model_version)`, so re-embedding happens only
  on a model change — the retrieval layer adds context without adding LLM spend.

## 11. Evaluation strategy

The pipeline is only trustworthy if measured:

- **Golden sets**: ~200 labeled documents (signals) and ~300 labeled mention
  pairs (ER) drawn from real data once access exists; the sample fixtures
  seed the format. Track extraction precision/recall per signal type and ER
  precision/recall per method rung.
- **Regression gate in CI**: prompts/schemas/models change → eval suite runs
  → diffs reported before merge. The mock-backed tests already gate the
  plumbing contract offline.
- **Outcome feedback loop**: sales accepts/rejects leads in the review UI;
  that label stream becomes the scoring calibration set (A8).

## 12. Roadmap (post-PoC)

1. Real connectors: Graph delta sync, market-data API client, CRM export automation.
2. Human review UI for `uncertain` resolutions and lead accept/reject (the A9 route).
3. Persistent ER decision store + company graph (mention → alias → entity history).
4. Speech-to-text stage (Azure AI Speech) in front of the transcript loader (§8, A3).
5. Retrieval layer (§8): a `pgvector` store powering, in this order, **semantic
   blocking** for ER (§5), **retrieval-augmented qualification** (§6 — the JD's
   "what else do we know about this company?"), and **few-shot retrieval** for
   extraction. Semantic blocking ships first (it directly lifts ER recall, §11);
   RAG qualify follows once the embedding backend and eval hooks are in place.
6. Eval harness + golden sets (§11); then model tiering (A11).
7. Lead delivery integration (CRM task creation / Teams notification).
