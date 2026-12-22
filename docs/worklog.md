# Worklog

Dated narrative of what changed and why. `CLAUDE.md` holds the distilled current
state; this file holds the story. Newest entries at the top.

## 2026-12-20 — Corpus Analytics: complete cross-tabs; controlled vocabularies

Two analyses run in the app with Opus (singular vs. processual work;
practice-based research vs. practice-as-research) were reviewed against the
system. Most of their weak points came from the inputs: the analytics function
sent per-field totals and top-5/top-6 lists only, so overlaps were bracketed,
trends inside journals could not be separated from changes in journal mix, and
a theme "dropping out of the top six" was a cut-off. Both also reported values
outside the defined vocabularies (`poetry`, `hermeneutic`, framing terms used as
approaches). The prompts for approach and medium invite extras ("Add others if
clearly applicable"); framing says "E.g.".

**Step 1, analytics:** a CROSS-TABULATIONS section for the peer-reviewed subset:
works by journal × year; every field by year, by journal and by journal ×
period (≤2014, 2015–18, 2019–22, 2023–26); label pairs (approach × approach,
framing × framing, approach × framing, approach × medium, framing × medium,
themes × approach, themes × framing, impact × approach); off-vocabulary values.
Existing trends are now complete instead of top-N. "6 journals" corrected to 7
(ARJAZZ). The system prompt tells the model to check journal mix before reading
a trend as a change in the field, and to flag groups under ~30 works. Measured on
synthetic data: ~26k tokens of input instead of ~4k, sent once per conversation.

**Step 2, vocabularies:** `vocab_split` in the pipeline keeps only defined values
in the array columns (spelling variants mapped) and moves the rest to
`custom_metadata.off_vocab`, on every new extraction. `clean_vocab.py` + the
"Vocabulary clean-up" workflow do the same for stored v2.4 codings (dry run by
default; v1 codings untouched). `search` now ignores a filter whose stored value
is not a list. Tested: 13/13 against a fake DB; Deno type check adds no errors.

**Applied.** The first dry run showed impact, themes and reach already clean,
and most strays in medium: real media missing from the list (film 54, music 46,
music composition 20, dance 18). With the user's agreement, music, film and dance
were added to the medium vocabulary, with a `synonyms` map for unambiguous
variants (16 entries); ambiguous ones (composition, moving image, animation) stay
aside. Applied: 469 rows written (medium 369, framing 95, approach 48); 47 values
mapped via synonyms; 487 medium, 112 framing and 50 approach values moved to
`off_vocab`. A repeat dry run finds 0 rows to change. The app's medium filter lists
the three new values.

**Then: analytics timed out (504) with Opus** on the first question after the
cross-tabs went live. The answer now streams: the function forwards Claude's
text as NDJSON lines (keep-alive every 10 s of silence, continuations included),
and the app renders it as it arrives and keeps a partial answer if the
connection is cut. The non-streaming JSON mode stays for old cached copies of
the app. Tested locally with Supabase and Anthropic faked (7/7); production
build passes. Supabase's limits page could not be fetched from the session, so
whether a hard wall-clock cap (rather than the response-start timeout) applies
is still to be seen in use.

**Then: methods note + provenance.** Comparing three answers to the same
practice-based vs. practice-as-research question showed the counted facts
stable once the cross-tabs were in (answers 2 and 3 agree on every shared
figure; the first, without them, had read a journal-mix effect as a turn in the
field). What remained was overreach the model cannot see from the counts: a
"within journals" claim its own per-journal figures did not support, impact
evidence level read as documentation of practice, and no caveat that "year" is
the RC record's creation date. So the instructions now carry `METHODS_NOTE` and
claim rules, and every answer returns what the model was given; the Download
adds it as an appendix. Follow-ups no longer send the stored statistics back.
Tests 11/11 (fakes); build passes. The year field itself is still unchecked
against publication dates.

**Then: periods and the mix split.** Answer 4 (with the methods note) stated
its caveats well and got the arithmetic right, but built its year table on a
selection of years (leaving out 2012, which contradicts its start point) and
guessed that "roughly half" of the trend was journal mix. The stats now add
every field BY PERIOD (all journals pooled) and CHANGE OVER TIME split exactly
into within-journal change, journal mix and new journals, from ≤2014 and from
2015–18 to 2023–26; two new claim rules point the model at them. Checked on the
appendix counts: 2015–18 → 2023–26, practice-based +18.2 pts (within +7.0, mix
+12.3, new −1.0), theoretical −15.5 (within −8.7), autoethnographic +19.2
(within +18.7). Adds ~5k tokens (~31k in all).

**Then: groups over time and a baseline rule.** Answer 5 used the period and mix
tables correctly (every split figure checked), but headlined changes from ≤2014
where they were largest (epistemic impact +18.0 from ≤2014, +4.6 from 2015–18),
and noted it could not follow label combinations over time. Added: the
practice-based × theoretical groups by period and by journal × period, ten key
label pairs by period, and a computed note naming the baseline to headline
(2015–18) with the caveat for the other (≤2014: 63% JAR, no VIS). ~33k tokens.

**Then: the baseline note itself.** Answer 6 got every figure right and found
the hybrid (practice + theory) group stable at about a third, and performative
framing flat since 2011. But following the note it headlined a "collapse" of
theoretical-only work (32.5% → 16.5% from 2015–18) that is really the JSS bulge
receding: from ≤2014 it is 17.3% → 16.5%. The note flagged one-journal
dominance only for the other baseline. Now it lists each period's largest
journal, flags any at ≥40% (≤2014 JAR 63%, 2015–18 JSS 48%), warns when the
headline baseline is one of them, and asks the model to read all periods before
calling a change a trend.

## 2026-12-20 (later) — Year = journal issue date; editorials out

Answers 6 and 7 agreed on the findings, so the analytics tuning stopped and the
data limits came next, starting with the year. RC's master list gives each
work's `issue` and a `published` date; works in one issue share it (a few later
re-publications aside), while `created` precedes it by 0–2 years.
`pipeline/issue_dates.py` (workflow "Issue dates"; weekly step too) stores
`custom_metadata.issue` with the issue date (the date most of its works share).
Applied: 876 of 899 peer-reviewed works written (23 no longer in the master
list keep `created`); 128 change period (mostly one period later); a second dry
run finds 0 to write. The analytics now dates by issue, leaves out 29
editorials and 3 JSS site pages, and flags JSS issues 1–6 (51 works), whose RC
dates are their 2018 move onto RC — the user chose to keep those dates, flagged,
rather than mark them undated. Then (2026-12-21) the user supplied the journal's
issue list: JSS 1–2 2012, 3–5 2013, 6 2014. Issues 7–15 on it match the dates
computed from RC, so the method holds; 1–6 now carry those years (year only,
`date_source` set), moving 51 JSS works from 2015–18 to ≤2014.

## 2026-12-18 — GDPR: draft checked against the system; code fixes

**Input.** A Claude-drafted GDPR package (13 Dec, Icelandic + English, kept
outside the repo): a privacy notice and a balancing/proportionality assessment
for the University of Iceland DPO. Legal basis Art. 6(1)(e) (research is a
statutory task under Act 85/2008), three-part balancing kept because Art. 21
applies, pseudonymisation as the least intrusive route.

**Review** (`docs/gdpr-review.md`). The legal frame holds, but about ten of the
draft's *factual* claims about the system weren't true. Among them: author
names were sent in every extraction prompt; anyone could filter the app by
impact type + evidence level and get named authors with a judgement (the risk the
assessment itself calls the main one); no affiliation is stored at all; the app
does show excerpts and thumbnails; Supabase is missing from the processors list,
and GitHub Actions does the weekly indexing in the US; the "local model" is the
not-yet-running Elja plan; `search` and the old `swift-processor` served names
and text without the passphrase.

**Found along the way** (from the 14 Dec weekly-run log):
- Withdrawn works (404 on RC) were only flagged; their text stayed searchable.
- The weekly indexer has no Anthropic key, so new works are embedded but never
  coded. (The corpus master list is now 6,869.)
- **The stored extraction schema had reverted to v1** ("5 array + 7 text + 6
  custom"). The app's schema builder fell back to a hard-coded v1 core when
  nothing was stored, appended the custom dimensions and saved the result.
  `load_schema()` preferred the stored copy, so any extraction run since would
  have coded with the v1 vocabulary. Worth checking whether the 2026-09-02 top-up
  (228 rows) ran before or after that happened.

**Fixed (code):** author out of the extraction prompt; impact dims aggregate-only
(app + `search`); passphrase on `search` POST; `swift-processor` → 410 stub (now
in the deploy list); dead Vercel `api/` removed; withdrawn works purged on 404 +
`sweep_withdrawn()` in full runs (guarded against a truncated master list,
purges only on a confirmed 404); `load_schema()` = local core + stored customs
only; schema builder stores customs only and keeps classifier `filter_config`
entries; personal-data rule in the extraction system prompt and the image
prompts (`PEOPLE_RULE`), not yet applied to already-coded rows; the app's
built-in core filters win over stale stored copies.

**Verified:** production build passes; the changed edge functions add no Deno
type errors (two pre-existing `err: unknown` errors remain); `search` run locally
(OpenAI and Supabase stubbed): 401 without or with a wrong key, impact filters
ignored, theme filters still applied; pipeline logic unit-tested against a fake
DB (11/11): prompt without author, local core + merged customs, purge scope,
sweep guard and 404 confirmation. Not tested against the live DB.

**Later the same day: weekly indexer.** `EXTRACTION_MODEL` now defaults to
`claude-sonnet-4-6` (it was still Haiku). `update-index.yml` passes `--model
claude-sonnet-4-6`, warns in the run summary when `ANTHROPIC_API_KEY` is
missing, and gains a `pending_only` input (default true) for manual
`extract_only` runs. Without it, a manual extract-only run would have swept
the ~3.6k v1 rows (~$150). What's left: add the repo secret, then do one
manual pending-only run for the backlog. The GDPR draft's wording was also
revised (outside the repo) to match the system.

**Then: backlog run, core only.** The `ANTHROPIC_API_KEY` repo secret is set. A
5-work test run (pending-only) coded cleanly with Sonnet 4.6 and the v2.4 core.
It also showed a bug: the extract path *overwrote* `custom_metadata`, which holds
the SDG labels as well as the custom dimensions, so those 5 works may have lost
their labels. Fixed: both write paths now merge into the stored
`custom_metadata`. New `--core-only` flag leaves the 6 stored custom dimensions
out of extraction (core v2.4 only); the weekly workflow now always passes it,
and gains a step that runs `--classify-only` after indexing, so works without
SDG labels (including those 5) get them. Then a manual pending-only run for the
~363-work backlog.

**Result (2026-12-19, run 50478254693):** 363 coded, 0 failed, core v2.4 only
(log: "leaving 6 custom dimension(s) out"). The SDG step did nothing: the
classifier endpoint stored in `pipeline_config.classifier_config` now answers
403 from openalex.org (the old Aurora service seems to redirect there), so all
422 works without `sdg_labels` stayed unlabelled, among them 3 of the 5 test
works (4769129, 4714107, 820973). SDG labels for newer works have probably not
been added for a while. Left as it is for now; the step fails harmlessly.

## 2026-10-02 → 10-31 — UI fixes, capped enrichment cost, grant text, Elja HPC

**UI fixes (shipped to `main`).** `f05478c`: the Filters panel was illegible in
dark mode (light-mode colours with no `prefers-color-scheme: dark` override) —
added a dark block to `style.css` matching the existing palette. `46b101a`: Corpus
Analytics showed a blank "Analytics error:" when Supabase's hard **150 s gateway
timeout** cut off a long answer (non-JSON body, empty HTTP/2 `statusText`). The
frontend now falls back to `HTTP <status>` and gives a timeout-specific hint
(504/522/524 → try Sonnet/Haiku or a narrower question). Not done: lowering
`MAX_CONTINUATIONS`/`MAX_TOKENS` in `analytics/index.ts` so the timeout is hit
less often — left open.

**Multimodal enrichment, real capped cost.** `cap_cost.py` on the saved cohort at
the default cap of 8 images/exposition: **Opus $130.94 / Sonnet $81.07 / Haiku
$31.20** (vs $654/$399/$143 uncapped). Recommendation: Opus at cap 8. Still not
launched — and the Elja route below may make it free.

**Grant application (small grant to continue the project).** Rewrote the
state-of-knowledge section and drafted the methodology section (Icelandic, ≤2,500
characters). Framing that stuck: the literature says LLMs code reliably against
an explicit codebook but poorly on latent meaning — the schema's
explicit-claim-only rule and closed, corpus-derived vocabulary are a direct
response. Proposed grant deliverables: (a) finish image analysis of the
peer-reviewed set, (b) a **validation study** — expert coding of a sample
compared with the LLM coding via Cohen's κ, benchmarked against the 0.71–0.92
range in the cited literature. Two accuracy notes for that text: Claude Code
built the tool, while the analysis itself is Claude Sonnet + OpenAI embeddings;
and the corpus count should be checked (CLAUDE.md says ~6,671, the draft said
"nearly 6,900" — possibly growth since the last index).

**Elja HPC (IREI, University of Iceland).** The user has an account (no SSH key
uploaded yet). Elja has 9 A100 GPU nodes, including an 8×A100 machine; IT asked
how a local/open LLM would be used. Plan sent: replicate the pipeline with open
weights on Elja — open embeddings (e.g. BGE-M3 / multilingual-e5), a 70B-class
model under vLLM for codebook extraction (compared with the existing Claude
coding of the 889 peer-reviewed expositions — an agreement study in its own
right), and an open vision-language model (e.g. Qwen-VL) for image
description/OCR, where HPC saves the most (~26.6k images). Questions sent to IT:
A100 40 vs 80 GB, whole-node jobs, Slurm/Apptainer, compute-node internet access
(Hugging Face, RC), storage quota. On personal data: the corpus is published
expositions (author names, possibly images of people, no special-category data)
— worth confirming the SAR access covers only public expositions. IT also asked
about the backend host: Supabase, reported to IT as Frankfurt (AWS
eu-central-1; not checked in the dashboard).

**Collaboration lead.** Anda Baklāne (National Library of Latvia, digital research
services; DHNB board; coordinates the Baltic Summer School of DH) visits Iceland
for a week in November. Closest overlap: her computational work on Latvian
literary corpora and the GLAM Labs / "Collections as Data" framing, which fits
this project — more than the photo-archive CLIP paper that first surfaced her.

## 2026-09-18 — Full multimodal enrichment: cohort sized, capped-cost tool added

Sized a full multimodal enrichment of the peer-reviewed corpus (not just the
sparse-text rescue cohort) ahead of deciding whether to run it.

**Tooling added.** `scope_rescue.py` gained `--peer-reviewed` (scope the free
sizing report to the ~889 peer-reviewed expositions via a new
`peer_reviewed_exposition_ids()`, reusing `pipeline.is_peer_reviewed()` +
`pipeline.fetch_all_expositions_from_db()`) and documented that pairing it
with an absurdly high `--max-words` disables the sparseness filter, sizing a
full enrichment instead of just the rescue cohort. Added
`pipeline/peer_reviewed_ids.py` (writes the 889 ids as the `{"rc_id": ...}`
JSONL `rc_inventory.py` expects) and `pipeline/cap_cost.py` (recomputes cost
from an already-fetched cohort file with a real `--max-images` cap applied —
see below for why that matters).

**Measured, full scan** (`--peer-reviewed --max-words 999999999 --full`, ~3.5
min on the server): of 889 peer-reviewed expositions, **805 are image-bearing**;
**26,649 fetchable images total (uncapped)**, mean **33.1**/median **13** per
exposition. Uncapped cost: Opus $654.42 / Sonnet $398.59 / Haiku $142.76;
~29.6h wall-clock.

**This is far denser than the earlier 10-exposition pilot's 6.4 images/exposition
average** — expected in hindsight, since the peer-reviewed set includes the
visual- and sonic-arts journals (VIS, RUUKKU, Journal of Sonic Studies), not a
general corpus spread.

**The uncapped number overstates real cost.** `rc_multimodal.py` caps at
`--max-images` (default 8) per exposition; the median exposition here already
has 13, well over that. `cap_cost.py` re-derives the true capped total from
the saved cohort file (`output/pr_enrichment_cohort.jsonl`) with zero network
calls, so the real cost at the default cap — or any other cap — can be checked
instantly before committing spend.

**Status: not yet run.** Next step is deciding a describe model and
`--max-images` value from the capped numbers, not the uncapped ceiling above.

## 2026-09-16 — RC/KOBI interoperability, lens presets, deadline retired

**Deadline retired.** There is no longer a fixed 12 September 2026 presentation
date; the project continues as an ongoing research tool. Scrubbed the deadline
from `CLAUDE.md` (intro + the security note) and left a one-line note that the
date is retired.

**Analysed RC's own tooling against ours**, prompted by exposition **4667244** —
the COST Action "Artistic Intelligence" Training School (Daniele Pozzi + ~20
coauthors, Rome Fine Arts Academy, June 2026; WG3 "Reference Frameworks"). Worked
from the exposition's full RCdata JSON and from screenshots of the live
`map.rcdata.org` interface (both hosts are egress-blocked in the build
environment, so nothing could be fetched directly).

- **RCdata Search** is pure metadata string-match (title/author/keyword/abstract
  + portal/status/date) — no semantic layer, no content facet. A weaker retrieval
  model than ours by design.
- **Keyword Map** is a flat, uncontrolled folksonomy of **~11,005** author tags.
  Its genuine head independently reproduces our `research_themes` (sound, voice,
  dance, embodiment, memory, …) — a *third* human corroboration of the
  BERTopic-derived vocabulary (after the corpus itself and the 4667244 blackboard
  cloud).
- **Folksonomy-pollution finding.** Below the head sits an unnatural plateau of
  ~40 terms at an identical ~59–61 count — self-referential author epithets
  (`dorian vale`, `founder of post-interpretive criticism`, `custodian of witness
  aesthetics`, …) plus coined neologisms (`hauntmark theory`, `aesthetic
  recursion`, …). Almost certainly one contributor stuffing a fixed tag-set
  across ~60 works (≈2,400 tag instances). Inference from the pattern; checkable
  by filtering the Keyword Map to `dorian vale`. It's the clearest empirical
  argument for a curated, corpus-derived vocabulary over an open folksonomy.
- **KOBI** ("Knowledge Universe" lemma-graph, AR constellation view) ≈ our
  authority-file mapping + pgvector similarity, but manual/intentional vs.
  automatic/inferred. KOBI internals stay marked **inferred** — unverified.

**Seed docs written** (toward the technical report):
- `docs/rc-crosswalk.md` — the 16-value `research_themes` ↔ RC folksonomy bridge
  (7 direct / 2 partial / 1 weak / 6 tail-only), the discipline/method/noise
  orphans the schema excludes, and the pollution cluster.
- `docs/rc-kobi-comparison.md` — the three-tool comparison (RCdata / KOBI / us) on
  a divergent-serendipity → convergent-verify axis, point-by-point table,
  interoperability plan, and an explicit auditability §0 (verified vs. inferred).

**Shipped: the ten reflective lenses as search presets.** Recovered the exact
lens wording from 4667244 (Resonance, Ambiguity, Locality, Transfer, Connections,
Bodies, Perspective, Moving, Transition, Tool) and wired them into the Custom
semantic categories panel as one-click preset chips (`LENS_PRESETS` in
`src/App.js`, styles in `src/style.css`). Design decision: each lens's original
second-person *workshop question* is kept as the chip tooltip, but the embedded
`description` is rewritten **declaratively** so it matches against third-person
exposition prose/abstracts/image-text (the query side, not extraction). A preset
becomes a normal custom category (stable `lens:<name>` id, persisted, toggleable,
deletable) and drops out of the preset row once added. They **re-rank** via the
existing 50/50 blend in the `search` function — no backend change, no
edge-function redeploy. Verified with `CI=false` and `CI=true` production builds.

**Merge/deploy.** PR #10 → `main` (rebased onto latest `main` first, since the
`claude/docs-review-qbbjh9` branch name had been reused through PRs #4–#9). Two
red **Vercel** checks were noise — this project deploys to **GitHub Pages**, not
Vercel; the "Deploy to GitHub Pages" workflow ran green on the merge commit.

## 2026-09-02 — Multimodal micro-pilot (validated end-to-end)

Validated the image pipeline (`rc_multimodal.py` → `load_multimodal.py`) end to
end — inventory → vision describe/OCR → facet extract → embed/load → live
semantic retrieval — before committing to a full rescue run.

**Smoke test** (`--only 281999`): 8/8 images described faithfully; facets
(sound art, field recording, site-specific, walking/site-based methods) extracted
from the images *alone* for an exposition with no title in the DB, each tagged
`modality_source=image` with verbatim evidence. ~$0.11.

**Sample of 10** (`--sample 10 --ocr` → `output/multimodal_ocr.jsonl`): 10/10 ok,
64 images described, **$1.26** (so ~$0.11–0.13/exposition at 8 images). Loaded
8 expositions, 103 chunks, 64 media rows — 2 records had 0 *fetchable* images
(external embeds, not RC-hosted) and contributed nothing, correctly skipped.

**Anti-confabulation safeguard holding**: 7/10 records carry `illegible` markers
— the vision step flags unreadable text rather than inventing it (overview §7).

**Showcase / validated case = `2064153`** — Fabio Bonizzoni, *"With trumpets? The
use of trumpets in Roman Sinfonie around 1700"*. OCR recovered the designed-in
title-page text **and** a faithful transcription of a 1720 primary source
(*Notizie Istoriche degli Arcadi Morti*, Roma, Stamperia di Antonio de Rossi — the
Arcangelo Corelli biography), period Italian intact, incl. a "HARVARD JUL 2"
library stamp. In-app: a semantic search surfaces it with the images +
"Text in image" panel populated. Caveat: this exposition also has prose, so that
hit matched on text; retrieval *only* possible via recovered text is cleanest on a
text-sparse work (search e.g. "Vallemani" to isolate the image-text path, or a
future `scope_rescue.py` rescue cohort).

**Fix during the pilot**: `_images_described` was written per-record from a
module-level counter that accumulates across expositions (hence nonsensical
`38/0`); now derived per-record from the exposition's own `image_descriptions`.

**Next**: `scope_rescue.py` (free) to size the text-sparse + image-bearing cohort
and project a full-rescue cost from the ~$0.12/exposition calibration; look into
the 2 non-fetchable-embed cases if image coverage matters.

## 2026-09-02 — Analytics subset scope, UI for sharing, and a pending-extraction top-up

Ahead of sharing the app with colleagues (and before the multimodal test).

**Corpus Analytics — subset scope filter.** Added a **Whole corpus / Peer-reviewed
journals** selector to the analytics tab. When a subset is chosen, *every*
dimension — impact, medium, SDG, research themes, relevance reach, and all
by-year / by-journal trends — is computed and denominated over that subset alone,
so there is a single honest denominator instead of the whole-corpus-vs-peer-reviewed
split. It threads through all three surfaces:
- **Claude Q&A** — `analytics/index.ts` `buildStats(rows, scope)` and the system
  prompt are now scope-aware; in peer-reviewed mode the two-denominator caveat
  collapses into one. The function returns `scopedTotal` + `scope`; a `scope`
  arg was also wired into the `mode:"stats"` probe.
- **Chart Builder + SDG Explorer** — a client-side `scopedRows` memo filters
  `corpusRows` by the selected scope; every count/chart/denominator follows.
- Changing scope starts a fresh analytics thread (stats live only in the first
  message, so an in-place switch would otherwise be silently ignored). Built so
  more subsets are a one-line addition.

**UI polish for a wider audience.** Collapsible **About** panel at the top
(purpose + what each approach is good for; open by default, dismissal persisted).
Model buttons now show versions (**Haiku 4.5 / Sonnet 4.6 / Opus 4.7**). Refreshed
the (i) "How it works" panels: complete Semantic filter list and accurate two-tier
extraction-coverage wording in place of the stale "~96%". Verified with a prod
build; merged to `main` (PR #3) → Pages; `analytics` edge function redeployed.

**Pending-extraction top-up (+228).** Corpus Analytics reported ~397 "pending".
Root-caused the number: analytics defines pending as *no `research_approach`*,
but the pipeline's `--extract-only` resume filter treats *any* row missing
`research_themes` as needing work — which would have swept in the ~2,700 non-PR
v1 rows (they have `research_approach` but not the v2.4 themes), turning a top-up
into a near-full re-extraction.
- Added **`--pending-only`** to `pipeline.py`: with `--extract-only`, it targets
  *only* rows with no `extracted_at` (and not unavailable) — the genuinely
  never-extracted set. That came to **228**, not 397; the ~169 gap is rows that
  carry an `extracted_at` but an empty `research_approach` (extracted before,
  returned nothing) — left as-is for now, a separate re-extract question.
- Ran `--extract-only --pending-only --model claude-sonnet-4-6`: **228 processed
  (5 test + 223), 0 failed** (~$6, extract-only so no embeddings). Rows that
  404'd on RC were auto-marked `unavailable` rather than extracted.
- Consequence: these ~228 (mostly non-peer-reviewed) now carry `research_themes` /
  `relevance_reach` too. The peer-reviewed analytics scope is unaffected (it
  filters by venue, not by whether themes exist); whole-corpus theme charts are
  now a bit more populated. Denominator caveat in `CLAUDE.md` updated.

## 2026-09-01 — Corpus Analytics: research-themes temporal view, truncation fix

**The symptom.** Asking Corpus Analytics for a *temporal* analysis of research
themes (scoped to the ~889 peer-reviewed) got a "the theme-by-year breakdown is
not available" hedge, and long answers broke off mid-sentence, needing a manual
"please continue".

**Root cause — analytics never aggregated the theme dims.** The `analytics`
edge function selected `research_themes` / `relevance_reach` into `FIELDS` but
`buildStats()` built *no* distribution for them — no overall, no by-year, no
by-journal. Only `impact_types` and SDG had by-year cross-tabs, all corpus-wide.
So a temporal theme question had literally zero theme-with-time data, and the
year totals the model saw were whole-corpus (6,722), not peer-reviewed — the two
things the model's answer complained about. (Its earlier claim that themes
existed "per journal" was a confabulation; nothing of the sort was in the stats.)

**Fixes (all in `supabase/functions/analytics/index.ts`):**
- Ported `PEER_REVIEWED_VENUE_PHRASES` + an `isPeerReviewed()` helper (kept in
  sync with `pipeline.py`) and emitted, scoped to and denominated by the
  peer-reviewed subset: research-themes and relevance-reach distributions,
  **RESEARCH THEMES BY YEAR**, RELEVANCE REACH BY YEAR, PEER-REVIEWED
  EXPOSITIONS BY YEAR (the denominator), and RESEARCH THEMES BY JOURNAL.
- Rewrote the system prompt to separate the two denominators (corpus-wide
  impact/SDG/year vs peer-reviewed-only theme/reach) so the model stops
  conflating them, and to state that a theme-by-year breakdown *is* available.
- **Truncation:** the Claude call was capped at `max_tokens: 2048` and took
  `content[0].text` without checking `stop_reason`, so long analyses returned
  half-finished. Raised the ceiling to 8192 and added auto-continuation — on
  `stop_reason:"max_tokens"` feed the partial back and ask it to continue
  seamlessly, concatenated with no separator, guarded by `MAX_CONTINUATIONS`.
  Response now also carries a `truncated` flag.
- Added a `mode:"stats"` diagnostic branch that returns the exact stats string
  with no Anthropic call — for confirming which build is live.

**Chart Builder parity (`src/App.js`).** Surfaced the same views client-side.
Two correctness gaps fixed: `crossTab` took the top-N years by frequency,
unordered, so a themes×year heatmap showed ~8 arbitrary non-chronological
columns — year is now a temporal axis (every year, chronological); and
charts over `research_themes` / `relevance_reach` (bar, trend, either heatmap
axis) are now scoped to the peer-reviewed subset with a denominator note,
instead of sitting against the whole-corpus base. Verified with a prod build.

**Debugging note — the fix looked broken twice because the function wasn't
deployed.** Edge functions don't auto-deploy (only the frontend does, via
Pages), and the server's checkout was behind the branch, so early tests hit the
old build. The `mode:"stats"` probe made this visible: `{"error":"question is
required"}` = old build lacking the branch; once the checkout was synced and
`analytics` redeployed, the stats showed a populated RESEARCH THEMES BY YEAR
(2011–2026) and the app produced a real year × theme table with per-year
percentages. Confirmed live.

**Known wrinkle (left as-is).** RESEARCH THEMES BY JOURNAL lists 8 rows, not 6:
a few peer-reviewed expositions are co-listed with non-PR portals (Konstfack
n=6), and ARJAZZ (n=5) is caught by the `"journal for artistic research"`
substring. The pipeline uses the identical phrase list, so the edge function and
the extracted data *agree* — tightening it means realigning both together,
deliberately, not as a drive-by. 5–6 of 889; negligible for trends.

**Deploy state.** `analytics` edge function deployed and confirmed live; branch
merged to `main` (frontend auto-deploys to Pages).

## 2026-09-01 — Impact/relevance schema finalised (v2.4) and full re-extraction run

**Extraction quality tuning (eyeball-driven).** Ran two-model tests and a curated
peer-reviewed eyeball. Findings and fixes:
- Confirmed **Sonnet** over Opus (Opus under-tagged defensible impacts to empty).
- Impact was being **inferred from subject matter**; sharpened so impact is only
  an EXPLICIT claim (empty is the right answer for many works) — fixed spurious
  "asserted".
- `epistemic / methodological` over-applied; reserved for distinctive nameable
  contributions.
- `impact_scope_domain` judged by the **target of change**, not the register of
  the writing (societal vs field-internal).

**Inclusion scope.** Restricted analysis to the **six peer-reviewed journals**
(~889 of the corpus) via `pipeline.is_peer_reviewed()` + `PEER_REVIEWED_VENUE_PHRASES`.
Added a `--peer-reviewed` flag to the extract path and fixed the test sampler to
draw across all years (was locked to the earliest ids).

**Relevance axis — three iterations to something useful:**
1. `relevance_type` (extends/challenges/reframes/bridges/recovers) — **saturated**
   (nearly every work got most values); useless as a filter. Dropped.
2. `fields_engaged` (academic-discipline taxonomy) — discriminated, but **too
   academic / humanities-flavoured** for artistic research. Dropped.
3. **`research_themes`** — 16-theme vocabulary **derived from the corpus itself**
   via BERTopic (`pipeline/topic_model.py`, KMeans over multilingual embeddings of
   the 889 abstracts), then curated. Native to AR (sound/listening, voice, place,
   body, ecology, archive, …). Kept. Plus `relevance_reach` (mono-/cross-/trans-
   disciplinary). Relevance carries **no evidence level** by design.
Tightened `artistic-research method & pedagogy` after it drifted toward a
near-universal tag (same failure mode as epistemic/methodological).

**Bugs found and fixed during the run:**
- Extract-only DB write was **hardcoded and stale** — wrote the dropped
  `impact_scope` column (400 on every row), wrote `impact_evidence_level` as a
  string not an array, and omitted all v2.4 fields. `test_extraction.py` never
  caught it because it doesn't write to the DB. Made the write schema-driven.
- Two duplicate old-code runs were left running in parallel (nohup), burning
  paid Sonnet calls to write nothing — killed with `pkill -f pipeline.py`.
- Anthropic credits ran dry mid-run (~603 of 889 written). Enabled auto-reload.
- **Resume skipped stale rows**: the non-force filter treated any row with an
  `extracted_at` as done, but ~286 rows had OLD v1 extractions (timestamp set,
  no v2.4 fields). Fixed the filter to also re-do rows missing `research_themes`.
  Resume then correctly picked up the 287 stragglers.

**Result.** 888/889 peer-reviewed rows carry the full two-axis scheme (verified
by SQL count). `analytics` + `search` edge functions redeployed. Frontend merged
to `main` → Pages auto-deploy. Migrations run: `supabase_migration_relevance.sql`
(v2.4).

**Follow-ups noted:** analytics mixes whole-corpus legacy impact data with
peer-reviewed-only new dims (differing denominators); technical report still to
write; Supabase `service_role` key still unrotated.

**Post-deploy testing (same day).** Two analytics gaps found and fixed while
testing the live Q&A:
- The Q&A "Analyse" path builds a separate stats summary (`buildStats`) that the
  Chart Builder doesn't use — it never included the v2.4 dims, so Claude reported
  it had no research-themes data. Added research_themes/relevance_reach/evidence/
  scope + a themes-by-journal cross-tab + a scope note (peer-reviewed vs
  whole-corpus base).
- The themes-by-journal used the corpus-wide top-8 journals, dropping HUB and
  ArteActa. Scoped it to all peer-reviewed journals via `isPeerReviewed()`.
- Confirmed by SQL: all six journals extracted (ArteActa 24/24). The
  "journal for artistic research" phrase also matches **ARJAZZ – Journal for
  Artistic Research in Jazz** (5) — kept deliberately, so scope = 7 journals /
  889. No false positives among other performing-arts portals (0 themed).

## 2026-12-21 (later) — Validation sample script

- `pipeline/validation_sample.py` + workflow "Validation sample (dry run)": seeded stratified draw for the Jan–Feb 2027 validation study (120 core + 15 calibration). Tested on synthetic data with the run-8 cell sizes: allocation matches the plan; group shares in the sample within 0.5 points of the corpus; the draw is identical whatever the row order. `--write` (server only) produces the expert coding sheets, the text the model saw, a private snapshot of the model's labels and a manifest.
- Later the same day: the study became two parts (Part 1 Jan–Feb: 100 works, 2 coders, seven fields from the excerpt; Part 2 autumn: v2.5 on 60 fresh works + search). Script defaults set to Part 1; coding sheets now carry one yes/no column per schema value of the seven fields (53), plus role of practice and a "missing values" column; `--exclude <manifest>` keeps Part 1's works out of Part 2. Tested on synthetic data (Part 1 draw, then a Part 2 draw with no overlap).

## 2026-12-22 — Validation coding sheets in Excel

- `pipeline/validation_sheets.py`: coding workbooks (Read me, Coding, Example,
  Codebook, Role of practice), with 1/empty validation, a role-of-practice list,
  and a Checks column (two values for reach or evidence; evidence or scope set
  without an impact type; role of practice missing). `read_workbook()` reads a
  returned workbook, refusing it if the columns were changed.
- `validation_sample.py --write` now writes one workbook per coder and set
  instead of the CSVs: 50 shared core works (drawn systematically across journal
  × period × group) plus 25 each, every coder in their own random order; all
  coders code the 10 calibration works. Assignment and titles go in the
  manifest, so `--sheets <draw> --codebook <file>` can rebuild the coding
  workbooks with the frozen codebook after calibration. New options: `--coders`,
  `--overlap`, `--study`.
- Tested on synthetic rows: 75 + 75 works, 50 shared, 100 covered; round-trip
  read; rebuild with a codebook; formulas evaluate (LibreOffice, 0 errors).
