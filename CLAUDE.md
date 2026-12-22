# Excavating Artistic Research — project brief

AI/RAG search-and-analysis tool over the **Research Catalogue** (RC,
researchcatalogue.net) corpus of ~6,671 artistic-research expositions. This file
is the durable state so a fresh session starts up to speed — keep it concise;
update it when a decision or milestone lands, not on a clock. Put dated narrative
in `docs/worklog.md`, not here.

(There is no fixed deadline; the 12 September 2026 presentation date is retired.
Work continues as an ongoing research tool.)

## Architecture

- **Frontend** — Create React App (`src/App.js`, `src/style.css`). Built with
  `npm run build`; deployed to GitHub Pages at base path `/react-hee2rtww/`
  (`npm run deploy`, gh-pages). Talks to the backend via a semantic-search URL +
  an `x-app-key` header (value = `APP_PASSPHRASE`); there is no Supabase JWT.
- **Backend** — Supabase Postgres + pgvector, plus Deno **edge functions** in
  `supabase/functions/`: `search`, `analytics`, `claude`, `media`,
  `schema-builder`, `rc-proxy`. All deployed `--no-verify-jwt`.
  Project ref: `tnxmralkmylmkeesblvj`.
- **Pipeline** — Python in `pipeline/`, run on a Hetzner server in Frankfurt
  (collection; holds `~/rc-keys.env`) and weekly on GitHub Actions. `pipeline.py` is the indexer/extractor;
  supporting scripts alongside it (see below). Embeddings: OpenAI
  `text-embedding-3-small` (1536-dim). Extraction: Claude (see decisions).
- **Data** — `expositions` table (metadata + extracted dimensions),
  `exposition_chunks` (embedded text, `source` tag), `pipeline_config`
  (filter_config etc.). Vector search via the `match_exposition_chunks` RPC.
- **What semantic search covers**: everything embedded in `exposition_chunks` —
  prose (`source` = `text`/`abstract`) **plus** multimodal text: per-image
  **descriptions** (`source=image`) and **OCR'd designed-in text**
  (`source=image-text`), all via the same `text-embedding-3-small` index. So
  descriptions *and* OCR are searchable. Retrieval is **text-mediated, not
  visual** — no pixel/CLIP embedding; an image is found only through the text
  generated about it. `exposition_media` is **display-only** (per-image
  description + OCR + thumbnail for the app panel), never embedded.

### Search function name
The app's semantic-search URL now points **directly at the `search` function**
(`…/functions/v1/search`) — so deploy `search` for search changes:
`npx supabase@latest functions deploy search --no-verify-jwt --project-ref tnxmralkmylmkeesblvj`.
(Historically the live function was named `swift-processor`; the app was
repointed to `search` in early Sept 2026. Since 2026-12-18 `swift-processor` is
a stub answering **410 Gone**: the old copy served data without the passphrase.)
`search` **POST requires `x-app-key`** (GET, the public filter config, does
not). **Impact type / evidence level / impact scope are aggregate-only**: they are
not per-work filters, in the app (`AGGREGATE_ONLY_FILTERS`) or server-side, so
the app never lists named authors next to an impact judgement (GDPR).
Each result also carries `media_count` (count of `exposition_media` rows for
that exposition), so the app flags works with analysed images/recovered text.

## Extraction schema (`pipeline/extraction_schema.json`) — current: **v2.4**

Schema-driven: `array_dimensions` become filter chips + Chart Builder dims;
`text_dimensions` are searchable text; `nested_dimensions` are grouped records.
**The local file is the only source of the core schema.** `load_schema()` takes
the core from it and merges in only `custom_dimensions` from
`pipeline_config.extraction_schema`. The schema builder stores custom dimensions
only. (Before 2026-12-18 the stored copy won outright, and the schema builder had
re-saved a **v1** core there; see `docs/gdpr-review.md` §3.) The system prompt
carries a **personal-data rule** (no sensitive traits, no private individuals
named). The image prompts in `rc_multimodal.py` carry the matching `PEOPLE_RULE`.

**Two axes, by deliberate design:**
- **IMPACT** = a *claimed kind of change* the work produces. Must be an EXPLICIT
  claim in the text — never inferred from subject matter; empty is the right
  answer for many works. Fields: `impact_types` (11 values),
  `impact_evidence_level` (asserted → documented → externally validated — the
  strongest tier that the impact ITSELF occurred), `impact_scope_domain`
  (field-internal vs societal, judged by the *target* of change, not the
  register of the writing), and nested `impact_potential` / `impact_actual`.
- **RELEVANCE** = the work's *positioning in the field's concerns*. Carries NO
  evidence level (positioning is textually self-evident, not something that
  "occurs"). Fields: `research_themes` (16-value vocabulary **derived from the
  877 peer-reviewed expositions themselves** via BERTopic, then curated — the
  AR concerns a work engages, e.g. sound/listening, voice, place/site,
  body/embodiment, ecology, memory & archive), `relevance_reach` (mono- /
  cross- / transdisciplinary), and the `debates_addressed` text.

**Controlled vocabularies (since 2026-12-20):** array columns hold only the
values defined in the schema (spelling variants mapped onto them,
`pipeline.vocab_split`); anything else the coder returns goes to
`custom_metadata.off_vocab[<field>]`, kept but never counted. Applies to every new
extraction; `pipeline/clean_vocab.py` (workflow "Vocabulary clean-up", dry run by
default) brings stored v2.4 codings into line. v1 codings are left untouched.
Applied 2026-12-20: 469 of the 1,461 v2.4 rows changed. `artistic_medium` gained
**music, film, dance** (frequent real media the coder kept returning) plus a
`synonyms` map in the schema for unambiguous variants (music composition, opera,
documentary film, choreography…); the prompt text is unchanged, so codings stay
comparable. Still set aside: 487 medium values (205 distinct, e.g. field
recording, collage, animation, voice, poetry), 112 framing, 50 approach values.

Extraction window is title + author + abstract[:800] + body[:6000]
(`EXTRACT_TEXT_MAX`) — abstract + opening sections, not full text.

## Decisions that stuck

- **Extraction model = Claude Sonnet** (`claude-sonnet-4-6`), chosen over Haiku
  (under-calibrated) and Opus (over-strict) by two-model eyeball tests.
  `EXTRACTION_MODEL` in code now defaults to it (since 2026-12-18), and the
  weekly workflow passes `--model claude-sonnet-4-6` explicitly. Keep it pinned:
  a different model would mix codings in the analytics. (Still on the current
  API model list as of Dec 2026.)
- **Analysis scope = peer-reviewed journals only** (889 of ~6,700, ~13%).
  Matched by distinctive name-phrase in `pipeline.is_peer_reviewed()` /
  `PEER_REVIEWED_VENUE_PHRASES` (mirrored in the analytics fn): Journal of Sonic
  Studies, Journal for Artistic Research, RUUKKU, VIS, HUB, ArteActa — **plus
  ARJAZZ – Journal for Artistic Research in Jazz** (5 expositions), which the
  "journal for artistic research" phrase also matches. ARJAZZ is genuine
  peer-reviewed AR and is **kept deliberately**, so the effective set is 7
  journals / 889 expositions. (Stray university portals showing a few themed
  rows are multi-`published_in` overlaps of the same expositions, not extras.)
- **Relevance evolution**: relevance_type (saturated → useless) → fields_engaged
  (too academic) → **research_themes** (corpus-derived, current). See git log.
- **SDG** classification (Aurora) exists across the corpus; SDG Explorer +
  general Chart Builder in Corpus Analytics; semantic filters + explorer are
  collapsible, closed by default.

## Key commands

```bash
source ~/rc-keys.env          # ANTHROPIC/OPENAI/SUPABASE keys (on the server, not in repo)

# Curated extraction eyeball (peer-reviewed, no DB writes)
python3 pipeline/test_extraction.py --limit 8

# Topic modelling (needs the venv: ~/bertopic-venv, CPU-only torch)
~/bertopic-venv/bin/python pipeline/topic_model.py

# Full re-extraction, scoped to the 877 peer-reviewed expositions
python3 pipeline/pipeline.py --extract-only --force --peer-reviewed --model claude-sonnet-4-6

# Top up ONLY never-extracted rows (no extracted_at) — not the broad resume
# filter, which also re-does older-schema rows missing research_themes
python3 pipeline/pipeline.py --extract-only --pending-only --model claude-sonnet-4-6

# Frontend
CI=false npm run build

# Manual edge function deploy (fallback only — see auto-deploy note below)
npx supabase@latest functions deploy <name> --no-verify-jwt --project-ref tnxmralkmylmkeesblvj
```

**Deploys are now automatic** (since 2026-09-18): pushing to `main` triggers
`.github/workflows/deploy.yml` (frontend → GitHub Pages) and
`.github/workflows/deploy-functions.yml` (all 7 edge functions incl. the
`swift-processor` stub, whenever
`supabase/functions/**` changed) via a `SUPABASE_ACCESS_TOKEN` repo secret.
The manual command above is now only a fallback for a broken Action or a
one-off out-of-band deploy — no need to SSH into the server after a merge.

## Full re-extraction runbook (completed 2026-09-01; kept as reference)

1. Run the DB migration(s) in the Supabase SQL editor — latest is
   `pipeline/supabase_migration_relevance.sql` (v2.4: drops relevance_type +
   fields_engaged; adds research_themes + relevance_reach). "Success. No rows
   returned" is the expected result for these DDL batches.
2. Redeploy the search function (reads the new filter columns).
3. Full extraction with Sonnet, scoped by `--peer-reviewed` so it runs ~877
   (~$20, <1h) not all 6,671 (~$150). Use `nohup`/`screen`; needs all keys
   sourced:
   `python3 pipeline/pipeline.py --extract-only --force --peer-reviewed --model claude-sonnet-4-6`
4. Frontend auto-deploys via Pages; hard-refresh to see new filters/dims.

## Status

- **Full re-extraction DONE** (v2.4, Sonnet, peer-reviewed): 888/889 have
  `research_themes`, 887 `relevance_reach` (one journal home-page legitimately
  empty). `analytics` + `search` edge functions redeployed; frontend on `main`
  (auto-deploys to Pages). See `docs/worklog.md` for the day-by-day.
- **Corpus Analytics cross-tabulations** (2026-12-20): the stats sent to the
  model now include complete (not top-N) counts for the peer-reviewed subset:
  works by journal × year, every field by year, by journal and by journal ×
  period, label pairs, and the off-vocabulary values. About 25k tokens of input
  instead of ~4k. Prompted by two Opus tests (singular vs. processual work;
  practice-based vs. practice-as-research) that had to guess at overlaps.
  Since the same day the model also gets a **methods note** (`METHODS_NOTE`:
  what "year" is, the coder's reading window, impact = explicit claims only,
  evidence level ≠ documentation, off-vocab, SDG gaps, v1 vs v2.4) and rules for
  claims (cite per-journal figures before saying "within journals"; show the
  parts of any index). Also (same day): every field **by period** for all journals pooled, and the change between periods **split exactly into within-journal change, journal mix and new journals** (from ≤2014 and from 2015–18 to 2023–26), so the model quotes the mix share instead of guessing it; then the **practice-based × theoretical groups** by period and by journal × period, **key label pairs by period**, and a **baselines note** (headline the change from 2015–18, the first period with all long-running journals; flags any period ≥40% one journal — ≤2014 is 63% JAR, 2015–18 is 48% JSS — and asks the model to read all periods before calling a change a trend); ~33k tokens. Each answer returns its **provenance** (model, time,
  instructions, statistics); the app's Download appends it as an appendix.
- **Year = journal issue date** (2026-12-20): `pipeline/issue_dates.py` (workflow "Issue dates", dry run by default; also a weekly step) stores `custom_metadata.issue` = {id, number, title, date, date_source?, kind?} from RC's master list. The issue date is the `published` date most of the issue's works share (RC `created` precedes it by ~1 year; 14% of works change period). The analytics uses it as the year (fallback: `created`), leaves out **editorials (29) and JSS site pages (3)**, and dates **JSS issues 1–6** (51 works, moved onto RC in 2018) by their original year from the journal's issue list (1–2: 2012, 3–5: 2013, 6: 2014; year only, `date_source` set; issues 7–15 on that list match the RC-derived dates).
- **Validation study, two parts** (plan: Claude Doc "Validation study in two parts, 2027"): Part 1 Jan–Feb 2027 tests coding v2.4 (approach, framing, themes, reach, impact type/evidence/scope; role of practice as pilot) with 2 coders on 100 works from the model's excerpt; v2.5 is built from its findings Mar–Aug and frozen; Part 2 (autumn) tests v2.5 on 60 fresh works plus semantic search. `pipeline/validation_sample.py` draws the sample, seeded (default 20270104; defaults = Part 1: 100 core, ≥3 per journal × period cell, 10 calibration; Part 2: `--n 60 --min-per-cell 2 --calibration 5 --exclude <Part 1 manifest.json>`). Coding sheets are **Excel workbooks** (`pipeline/validation_sheets.py`), one per coder and set (`sheets/calibration_A.xlsx`, `coding_A.xlsx` …): one 1/empty column per schema value of the coded fields, role of practice as a list, a Checks column, a worked example on its own tab, the codebook. Each coder gets the `--overlap` shared works (default half the core: 50) plus half the rest, in their own random order; all code the calibration set. After calibration, `--sheets output/validation --codebook <filled codebook.xlsx>` rebuilds the coding workbooks with the frozen codebook (no DB access); `read_workbook()` reads returned ones back, checking the columns. Needs openpyxl on the server. Dry run by default (workflow "Validation sample (dry run)", counts only); `--write` on the server writes the workbooks, a `codebook_draft.xlsx`, the model's input texts, a private `model_labels.json` snapshot and a manifest to `output/validation/` (git-ignored; never as an Actions artifact, the repo is public). No database writes.
- **Corpus Analytics subset scope** (2026-09-02): a **Whole corpus / Peer-reviewed
  journals** selector scopes every question, chart, and count to the chosen slice
  with a single denominator. Frontend `scopedRows` + scope-aware `buildStats(rows,
  scope)` in `analytics/index.ts`; the peer-reviewed scope filters by *venue*
  (`isPeerReviewed`), not by whether theme fields exist.
- **Analytics scope caveat**: `impact_types` etc. are populated corpus-wide
  (~3.6k rows) from an OLD v1 run. `research_themes`/`relevance_reach` were v2.4
  extractions: the ~889 peer-reviewed, **plus ~228 mostly-non-PR rows from the
  2026-09-02 pending top-up**. So whole-corpus theme charts are partial (that
  ~1.1k, not the full corpus) while impact/SDG span ~3.6k — mind the differing
  denominators, or use the peer-reviewed scope for a clean one. (A clean fix
  later: finish extracting or clear the remaining non-peer-reviewed rows.)
- **RC / KOBI interoperability + lens presets** (2026-09-16): compared RC's own
  tooling — the RCdata metadata search (`map.rcdata.org`), the ~11k-term keyword
  folksonomy, and the KOBI referencing "Knowledge Universe" — against our layers,
  read through exposition **4667244** (the COST Action "Artistic Intelligence"
  Training School). Two seed docs landed: `docs/rc-crosswalk.md` (the 16-value
  `research_themes` ↔ RC folksonomy vocabulary bridge, including the
  single-contributor folksonomy-pollution finding) and `docs/rc-kobi-comparison.md`
  (the full three-tool comparison — KOBI-internals claims marked *inferred*, since
  the hosts are egress-blocked). Also shipped the ten reflective **lenses** from
  4667244 (Resonance, Ambiguity, Locality, Transfer, Connections, Bodies,
  Perspective, Moving, Transition, Tool) as one-click custom-category presets in
  the search UI (`LENS_PRESETS` in `src/App.js`) — they re-rank via the existing
  50/50 blend in the `search` function, so **no backend change** was needed.

## Pending / open

- **Technical report** covering what's been built (later — this file is its seed;
  `docs/status-and-feasibility.md` and `docs/excavating-artistic-research-overview.md`
  are drafts toward it, and `docs/rc-kobi-comparison.md` + `docs/rc-crosswalk.md`
  seed the "vs. RC's own tooling / interoperability" section).
- **~169 extracted-but-empty rows**: carry an `extracted_at` but an empty
  `research_approach` (extracted before, returned nothing). They're the gap
  between the analytics "pending" count (~397, keyed off `research_approach`) and
  the never-extracted set the 2026-09-02 top-up cleared (228). Decide per-row
  whether they're legitimately thin or an old Haiku under-tag worth a Sonnet
  re-extract (would want a `--reextract-empty` targeting mode).
- **Multimodal**: pipeline validated end-to-end via a 10-exposition micro-pilot
  (2026-09-02) — describe/OCR → facet → embed → live search, ~$0.12/exposition
  at 8 images; showcase recovery = exposition 2064153 (Corelli/Roman-trumpets,
  text recovered from scanned title pages).
  **Full-enrichment cohort sized (2026-09-18)**: `scope_rescue.py --peer-reviewed
  --max-words 999999999 --full` over all 889 peer-reviewed expositions found
  805 image-bearing, **26,649 fetchable images uncapped** (mean 33.1, median
  13/exposition — far denser than the 10-exposition pilot's 6.4 average; the
  peer-reviewed journals include the visual/sonic-arts ones). Uncapped cost:
  Opus $654 / Sonnet $399 / Haiku $143; ~30h wall-clock. Since `rc_multimodal.py`
  caps at 8 images/exposition by default and the median already exceeds that,
  the real capped cost is materially lower — `pipeline/cap_cost.py` recomputes
  it instantly from the saved cohort file (`output/pr_enrichment_cohort.jsonl`)
  without re-fetching. At the default cap of 8 it gives **Opus $130.94 / Sonnet
  $81.07 / Haiku $31.20** (recommended: Opus, cap 8). The full run itself is still
  not started — it may move to Elja (below) instead of the API.
- **Elja HPC / open-weight route** (2026-10): the user has an account on Elja
  (IREI, University of Iceland; A100 GPU nodes incl. an 8×A100 machine), with the
  SSH key still to be uploaded. Plan: replicate the pipeline with open models —
  open embeddings, a 70B-class extractor under vLLM compared with the Claude
  coding of the 889 (an agreement study), and an open VLM for image
  description/OCR. Waiting on IT for GPU memory (40/80 GB), Slurm/Apptainer,
  compute-node egress and storage quota.
- **Grant application** (2026-10, small continuation grant): state-of-knowledge
  + methodology text drafted in Icelandic. Proposed deliverables: finish image
  analysis of the peer-reviewed set, plus a **validation study** (expert vs LLM
  coding on a sample, Cohen's κ). The validation study is no longer just
  "deferred" — it's the grant's centrepiece.
- **Analytics timeout**: Supabase's gateway answers 504 when a response has not
  started in time; after the 2026-12-20 cross-tabs (~25k tokens of input) Opus
  hit it on the first question. Since then the answer **streams** (app sends
  `stream: true`; NDJSON lines `{t}`/`{p}` keep-alive/`{done}`/`{error}`), and the
  app shows it as it is written. If a hard wall-clock cap still cuts a long
  answer, the app keeps the partial text with a note. Not yet verified live; the
  exact Supabase limits for this project's plan are unchecked.
- **Collaboration**: Anda Baklāne (National Library of Latvia, DHNB) visits
  Iceland for a week in November — overlap is computational corpus analysis +
  GLAM Labs / Collections-as-Data framing.
- Deferred: BERTopic prototype done for vocabulary; full multimodal rescue run.
  (Validation study → see Grant application above.)
- **Security**: the Supabase `service_role` key was pasted in chat earlier and
  has not been rotated. Rotating regenerates all project keys (disruptive) —
  still worth doing; time it deliberately on a stable connection (update
  `~/rc-keys.env`, re-set the edge-function secrets, **and the GitHub repo secret
  `SUPABASE_SERVICE_KEY` used by `update-index.yml`**, redeploy).
- **GDPR** (2026-12): a privacy notice + balancing/proportionality assessment
  (IS/EN, Art. 6(1)(e)) was drafted outside the repo for the University of
  Iceland DPO. `docs/gdpr-review.md` checks its claims against the system. Code
  fixes have landed; still open: the draft's wording (affiliation, "not
  republished", processors incl. **Supabase** and GitHub Actions, Elja instead of
  "own equipment", app users), the DPAs (hosting confirmed 2026-12-20: Supabase DB in
  Ireland, the Hetzner collection server in Frankfurt; both EU), the retention
  period, the DPO review, and a privacy panel in the app.
- **Withdrawn works**: a 404 from RC now **purges** the work's chunks, media,
  author/title/abstract and free-text fields, keeping the id, flag and
  categorical codes (`mark_unavailable`). Full weekly runs also call
  `sweep_withdrawn()`, which re-checks indexed ids missing from RC's master list
  and purges only on a confirmed 404.
- **Weekly indexer coding**: `update-index.yml` codes new works with Sonnet 4.6
  (`ANTHROPIC_API_KEY` repo secret set 2026-12-18) and passes `--core-only`: the
  stored custom dimensions are left out of extraction, only the v2.4 core is
  coded. A final step runs `--classify-only` for SDG labels, **but the
  classifier endpoint is dead** (403 from openalex.org, 2026-12-19): 422 works
  lack `sdg_labels`, and new works won't get them until it is replaced. Parked.
  Extraction now *merges* into `custom_metadata` (it used to overwrite it, wiping
  `sdg_labels`). Manual `extract_only` runs default to `pending_only=true`;
  `pending_only=false` would also re-code the ~3.6k old v1 rows (~$150).

## Conventions

- **Merge to `main` directly once work is verified** (production build passes
  for App.js changes; no known regressions). No standing feature branch — the
  old `claude/rag-research-catalogue-interface-HTls8` convention is retired
  (that branch diverged from `main` for weeks and had to be reconciled back in
  on 2026-09-18; don't recreate that split). Still ask first for anything
  destructive, ambiguous, or explicitly flagged as needing review.
- Migrations are hand-run in the Supabase SQL editor (files in `pipeline/*.sql`,
  idempotent). No automated migration runner.
- **Keep `vercel.json` (root and `public/`).** It only holds `git.deploymentEnabled: false`: the repo is still connected to two Vercel projects, and without it every push to `main` or `gh-pages` triggers a failing Vercel deploy (and an email). Deleting it on 2026-12-18 caused exactly that until 2026-12-20.
- **No secrets in the repo.** Keys live in `~/rc-keys.env` on the server.
- Verify App.js changes with a production build before committing (a prior
  hook-ordering bug shipped a blank page).
