# GDPR draft vs. the system as built

*Review of the draft "Persónuvernd – greining á Research Catalogue" (13 Dec 2026:
privacy notice IS/EN + balancing and proportionality assessment IS/EN), checked
against the code on `main` (`74d6da8`) and the GitHub Actions logs, 2026-12-18.*

The draft's legal frame holds up: Art. 6(1)(e) via Act 85/2008, the three-part
balancing kept because Art. 21 applies, Art. 89 research exemptions,
pseudonymisation as the least intrusive route. The problem is that several of its
**factual statements about the system are not true yet**. The DPO will read them as
safeguards that are already in place, so each one below needs either a code change
or a rewording before the draft goes to the DPO.

Nothing here could be checked against the live database: the Supabase host is not
reachable from this session. The SQL in §5 fills those gaps.

### Status of the code fixes (2026-12-18)

| Finding | Status |
|---|---|
| #1 author name sent in extraction prompts | **Fixed.** `build_extraction_prompt` no longer sends it. Names are still stored in `expositions.author` for citation, so the draft's "stored separately" wording still needs rewording; a separate table is not done. |
| #2 names listed next to impact judgements | **Fixed.** Impact type, evidence level and impact scope are no longer per-work filters, either in the app or server-side in `search`. They stay in Corpus Analytics as totals. |
| #7 people in images, sensitive traits | **Fixed for future runs.** Personal-data rule added to the v2.4 extraction system prompt and to the image-description prompts. Already-coded rows are unchanged. |
| #10 open data endpoints | **Fixed:** `search` requires the passphrase for queries; `swift-processor` is retired (answers 410). `rc-proxy` was a false alarm: it only forwards to two public RC addresses and exposes nothing from our database. **Still open:** rotate the `service_role` key. |
| #5 dead Vercel code | **Removed** (`api/`). A minimal `vercel.json` stays, holding only `deploymentEnabled: false`: the repo is still connected to two Vercel projects, and without it every push triggered a failing Vercel deploy (restored 2026-12-20). |
| §2 withdrawn works still searchable | **Fixed.** A 404 now purges the work's chunks, media, author/title/abstract and free-text fields (the categorical codes stay, so totals don't shift). Each full weekly run also re-checks indexed works that have left RC's master list; purges happen only on a confirmed 404, and never if the master list looks truncated. The first weekly run after deploy also cleans the rows already flagged. |
| §3.2 stored v1 schema overriding v2.4 | **Fixed.** The pipeline always uses the local v2.4 core and merges in only the stored custom dimensions. The schema builder now stores custom dimensions only, and no longer wipes classifier filters (SDG). |
| §3.1 weekly indexer never codes new works | **Open:** your decision (add the Anthropic secret with `--model claude-sonnet-4-6`, or keep weekly runs embedding-only). |
| #3, #4, #6, #8, #9 | Wording in the draft. Not code. |

---

## 1. Claims in the draft that the system doesn't meet

| # | Draft says | What the system does | Fix the system, or reword |
|---|---|---|---|
| 1 | Names and affiliations are **stored separately**; analysis runs on RC identifiers. | `expositions.author` sits in the same row as every extracted dimension. The author name is sent to Anthropic in **every extraction prompt** (`pipeline/pipeline.py:346`) and in every Q&A context (`src/App.js:184`). Embedded chunks are full text and contain names anyway. | **Code, small:** drop `Author:` from the extraction prompt (no analytic need). **Code, medium:** move `author` to an `authors` table joined only for display. **Or reword** to "results are reported on RC identifiers; names are kept only for citation". |
| 2 | Results in aggregate; **[app does not show names / shows names only as a reference]**. | Every result card shows the author. Filters let anyone list works by *Impact type* + *Evidence level*, which produces a list of **names paired with a classification**. That is the risk the assessment itself calls the main one. Downloads (`App.js:991, 1012`) export title + author. | Decide (it's on the draft's checklist). Recommendation: keep names as a citation linked to RC, but take **impact type / evidence level out of per-work filters**, so they stay aggregate-only in Corpus Analytics. Research themes, medium and approach are descriptive, not evaluative, and can stay. |
| 3 | **Institutional affiliation** is processed and is a "core variable". | No affiliation is stored anywhere. `published_in` is the RC **portal/journal**; some portals belong to universities, but that is the institution of *publication*, not the author's affiliation. | **Reword:** remove "affiliation" from the notice and the necessity table, or replace it with "portal/journal of publication". If affiliations are wanted later (e.g. via OpenAlex), add them back then. Dropping them also makes the necessity argument easier. |
| 4 | **Content is not republished**; the app links to the source. | The app shows abstracts, matched text passages, image **thumbnails hotlinked from RC**, AI image descriptions and transcribed in-image text (`exposition_media`). | **Reword:** "short excerpts and thumbnails are shown to support search, always with a link to the source in RC". That is defensible (quotation, research purpose). "Not republished" is not. |
| 5 | Processors: **Anthropic, OpenAI, GitHub**. | **Supabase is missing.** It holds everything (DB, embeddings, edge functions, logs). Its region was reported to IT as Frankfurt; **confirmed 2026-12-20: the database is in Ireland (EU)**. The Hetzner server that collects the works is in Frankfurt (EU) and belongs in the processor list too, so no transfer outside the EEA. GitHub does more than host the app: the weekly **`update-index.yml` workflow fetches and chunks the full text on GitHub's US runners**. `api/search.js` + `vercel.json` are dead code (Vercel deploys disabled, app doesn't call it). | Add Supabase (DPA; region Ireland, EEA → no transfer) and Hetzner (Frankfurt). Describe GitHub as "hosting of the app **and scheduled indexing**". Delete `api/` and `vercel.json` so no one has to explain Vercel. |
| 6 | Part of the analysis runs on a **local model on the researcher's own equipment**, so data don't leave Iceland. | Today only BERTopic (topic modelling on the server) runs locally. The open-weight plan is **Elja (University of Iceland HPC)**, which is not running yet: SSH key not uploaded, still waiting on IT. | **Reword** to the future tense and name Elja ("planned: analysis on the University of Iceland's Elja HPC with open models; data stay in Iceland"). Model downloads from Hugging Face are fine; check that no inference calls go out. |
| 7 | The schema **doesn't extract special-category data or data about third parties**. | No field *targets* that, but: `theoretical_refs` records theorists' and artists' names (third-party personal data, though public figures); `impact_actual` asks for named communities and partners; the image prompt asks for "subjects" and lists "a person" as a role, with no instruction not to identify people or infer traits; OCR transcribes any visible text, including names. | **Code, small:** add to both the extraction system prompt and `DESCRIBE_PROMPT` in `rc_multimodal.py`: *"Do not identify or name people shown; describe them generically. Do not infer or record health, ethnicity, religion, sexuality or political views of any person."* Do this **before** the full multimodal run (26.6k images). **Reword** the draft: "does not target … and is instructed not to record …". |
| 8 | Scale: about **[6,000]** expositions. | The RC master list has **6,869** (weekly run, 14 Dec 2026); CLAUDE.md says 6,671. Depth varies: full v2.4 coding for the **889 peer-reviewed** (+~228), legacy v1 coding for ~3.6k, embeddings for all. | State it as: about 6,900 indexed for search; in-depth coding of the 889 peer-reviewed expositions. Author count: SQL below. |
| 9 | The notice covers **authors** only. | App users are data subjects too: search queries go to OpenAI (embedding) and questions to Anthropic; Supabase and GitHub Pages log IP addresses. Also, the app is passphrase-gated, so it is not the "open analysis app" the draft describes. | Add a short "If you use the app" paragraph. Fix the "open app" wording, or open the app. |
| 10 | **Access to raw data is limited to the research team** (an Art. 32 safeguard). | `search` and the deprecated `swift-processor` had **no passphrase check**: anyone with the URL can pull titles, authors and text passages. The `service_role` key was pasted into a chat and is **still unrotated**. Pipeline output files (`pipeline/output/*.jsonl`) hold copies on the server. | Add the `x-app-key` check to `search` (the app already sends it to the other functions); retire `swift-processor`. **Rotate the key**, and remember the GitHub secret `SUPABASE_SERVICE_KEY` that `update-index.yml` uses. Include `pipeline/output/` in the retention plan. |

## 2. A gap the draft doesn't cover: withdrawn expositions

When an exposition returns 404 on RC (the author withdrew or unpublished it), the
pipeline only sets `expositions.unavailable = true` (`pipeline.py:280`). Its
**chunks, image descriptions, author and abstract stay**, and `search` doesn't
filter on `unavailable`, so the withdrawn text **is still served**. The weekly run
on 14 Dec 2026 flagged one more. This goes against what the draft says about
authors' expectations and about data minimisation.

**Fix (code, small):** on a confirmed 404, delete that exposition's
`exposition_chunks` and `exposition_media` rows and blank `author`/`abstract`. Keep
the id and the flag so the statistics can still say "N withdrawn". Also run a
one-off cleanup for rows already flagged.

## 3. Data-analysis problems found along the way (not GDPR, but urgent)

1. **The weekly indexer embeds new works but never codes them.** `update-index.yml`
   has no `ANTHROPIC_API_KEY` secret ("metadata extraction will be skipped"), and
   if it had one, it would use the **Haiku** default (`pipeline.py:87`), which was
   rejected as under-calibrated. New expositions therefore pile up as "pending".
   Decide: either add the secret plus `--model claude-sonnet-4-6`, or keep weekly
   runs embedding-only and top up the coding by hand.
2. **The stored extraction schema is back, and it's v1.** The same log says
   *"Loaded extraction schema from Supabase — 5 array + 7 text + 6 custom
   dimensions"*. v2.4 has 9 array + 6 text. Cause: the app's schema builder
   (`supabase/functions/schema-builder/index.ts:68,205`) falls back to a hard-coded
   **v1 `DEFAULT_SCHEMA`** when nothing is stored, adds the custom dimensions, and
   saves the result. `load_schema()` prefers the stored copy, so **any extraction
   run now (the planned `--reextract-empty`, a top-up, the Elja agreement study)
   would silently code with the v1 vocabulary**. Fix: `load_schema()` always takes
   the core dimensions from the local `extraction_schema.json` and merges only the
   stored `custom_dimensions`; the schema builder does the same. Until then, don't
   run extractions. Also check whether the 2026-09-02 top-up (228 rows) ran
   before or after this happened (compare `extracted_at` with when the custom
   dimensions were added).

## 4. Draft checklist: suggested order

1. Code fixes that make the draft's claims true: #1 (prompt), #2 (filters), #7
   (prompts), #10 (passphrase on `search`), §2 (withdrawn works). All small.
2. Rotate the `service_role` key (plus the GitHub secret).
3. ~~Check the Supabase region~~ (Supabase Ireland, Hetzner Frankfurt — done 2026-12-20); get DPAs/transfer terms for Supabase, Anthropic,
   OpenAI and GitHub (each provider's current commercial/API terms, including
   API data retention).
4. Revise the wording (#3–#6, #8, #9), then send to the DPO and register in the
   University of Iceland's record of processing.
5. Retention period: decide, and add `pipeline/output/` and the API providers'
   retention to it.
6. Publish the notice in the app (an "About / Privacy" panel) before anything is
   presented publicly.

## 5. SQL to fill in the blanks (Supabase SQL editor)

```sql
-- Expositions and distinct author strings, whole corpus vs peer-reviewed scope
select count(*)                          as expositions,
       count(distinct author)            as author_strings,
       count(*) filter (where unavailable) as withdrawn
from expositions;

-- Withdrawn works whose text is still searchable
select count(distinct c.exposition_id)
from exposition_chunks c join expositions e on e.id = c.exposition_id
where e.unavailable;

-- What schema is stored, and since when
select key, updated_at,
       jsonb_array_length(value->'array_dimensions')  as array_dims,
       jsonb_array_length(value->'custom_dimensions') as custom_dims,
       value->>'version' as version
from pipeline_config where key = 'extraction_schema';
```

(`author` holds co-authors as one string, so `author_strings` overstates
individuals slightly. It's good enough for the "[number] authors" blank.)
