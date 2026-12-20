// Supabase Edge Function — Corpus Analytics
// Fetches all exposition metadata, computes aggregated statistics,
// then asks Claude to interpret them in response to a natural-language question.
//
// Secrets required (Supabase dashboard → Edge Functions → Secrets):
//   ANTHROPIC_API_KEY   the shared Anthropic key
//   APP_PASSPHRASE      shared passphrase users enter once in app settings

const CORS = {
  "Access-Control-Allow-Origin":  "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type, x-app-key",
  "Access-Control-Max-Age":       "86400",
};

const FIELDS = "created_at,published_in,research_approach,artistic_medium," +
               "methodological_framing,geographic_context,impact_types," +
               "impact_evidence_level,impact_scope_domain,research_themes,relevance_reach,language," +
               "custom_metadata,unavailable";

// Peer-reviewed scope — kept in sync with pipeline.PEER_REVIEWED_VENUE_PHRASES.
// research_themes / relevance_reach were only extracted for these ~889 venues,
// so any theme/reach trend must be computed and denominated over this subset.
const PEER_REVIEWED_VENUE_PHRASES = [
  "sonic studies",                              // Journal of Sonic Studies
  "journal for artistic research",              // Journal for Artistic Research (JAR + ARJAZZ)
  "ruukku",                                     // RUUKKU – Studies in Artistic Research
  "nordic journal for artistic research",       // VIS – Nordic Journal for Artistic Research
  "journal of research in art, design and society", // HUB
  "arteacta",                                   // ArteActa
];

function isPeerReviewed(row: any): boolean {
  const v = row?.published_in;
  if (!v) return false;
  const names = Array.isArray(v) ? v : [v];
  for (let name of names) {
    if (name && typeof name === "object") name = name.name ?? "";
    const low = String(name || "").toLowerCase();
    if (PEER_REVIEWED_VENUE_PHRASES.some((p) => low.includes(p))) return true;
  }
  return false;
}

// True if a single published_in NAME (not a whole row) is itself a
// peer-reviewed venue — used to drop stray institutional-portal tags that
// ride along on an otherwise peer-reviewed row's multi-valued published_in.
function isPeerVenue(name: string): boolean {
  const low = String(name || "").toLowerCase();
  return PEER_REVIEWED_VENUE_PHRASES.some((p) => low.includes(p));
}

async function fetchAllExpositions(supabaseUrl: string, headers: Record<string, string>) {
  const PAGE = 1000;
  let all: any[] = [];
  let from = 0;
  while (true) {
    const res = await fetch(
      `${supabaseUrl}/rest/v1/expositions?select=${FIELDS}&order=id`,
      { headers: { ...headers, Range: `${from}-${from + PAGE - 1}`, "Range-Unit": "items" } }
    );
    if (!res.ok) break;
    const rows = await res.json();
    if (!Array.isArray(rows) || rows.length === 0) break;
    all = all.concat(rows);
    if (rows.length < PAGE) break;
    from += PAGE;
  }
  return normaliseRows(all);
}

// Dating and exclusions, from custom_metadata.issue (pipeline/issue_dates.py):
// - the year is the publication date of the work's journal issue where known;
//   the RC record-creation date is only the fallback (it often precedes
//   publication). created_at is overwritten here so every count and chart uses
//   it; the original stays in record_created_at.
// - editorials and journal site pages are not research expositions: they are
//   left out of every count and chart.
let EXCLUDED = { editorial: 0, site_page: 0 };
function normaliseRows(rows: any[]): any[] {
  EXCLUDED = { editorial: 0, site_page: 0 };
  const out: any[] = [];
  for (const r of rows) {
    const iss = r.custom_metadata?.issue;
    if (iss?.kind === "editorial" || iss?.kind === "site_page") { EXCLUDED[iss.kind as "editorial" | "site_page"]++; continue; }
    out.push(iss?.date ? { ...r, created_at: iss.date, record_created_at: r.created_at, year_source: "issue" }
                       : { ...r, year_source: "created" });
  }
  return out;
}

function yearSourceLine(rows: any[]): string {
  const byIssue = rows.filter((r) => r.year_source === "issue").length;
  const per: Record<string, number> = {};
  for (const r of rows) {
    if (!r.custom_metadata?.issue?.jss_migrated) continue;
    const y = extractYear(r.created_at || "");
    if (y) per[periodOf(y)] = (per[periodOf(y)] || 0) + 1;
  }
  const mig = Object.entries(per).map(([p, n]) => `${p} ${n}`).join(", ");
  return `YEAR SOURCE: ${byIssue} of ${rows.length} works are dated by their journal issue's publication date; ${rows.length - byIssue} by the RC record's creation date (no issue date known).` +
    (mig ? ` JSS issues 1–6 carry the date of their 2018 move onto RC, not their original issue date: ${mig}.` : "") +
    ` Left out as not research expositions: ${EXCLUDED.editorial} editorials, ${EXCLUDED.site_page} journal site pages.`;
}

function dist(rows: any[], key: string, isArray = false): [string, number][] {
  const counts: Record<string, number> = {};
  for (const row of rows) {
    const v = row[key];
    if (!v) continue;
    const vals = isArray ? (Array.isArray(v) ? v : []) : [String(v)];
    for (const x of vals) if (x) counts[x] = (counts[x] || 0) + 1;
  }
  return Object.entries(counts).sort((a, b) => b[1] - a[1]);
}

function extractYear(s: string): string | null {
  if (!s) return null;
  const m = s.match(/(\d{4})/);
  return m ? m[1] : null;
}

function fmt(data: [string, number][], n = 20): string {
  return data.slice(0, n).map(([k, v]) => `  ${k}: ${v}`).join("\n");
}

// ── Cross-tabulations (peer-reviewed subset) ────────────────────────────────
// Complete counts, never top-N, so the model does not have to guess at
// overlaps, trends inside a journal, or values that a cut-off hid.

// One short name per peer-reviewed journal; order matters (the VIS and ARJAZZ
// names also contain "journal for artistic research").
const PR_JOURNALS: [string, string][] = [
  ["ARJAZZ", "journal for artistic research in jazz"],
  ["VIS", "nordic journal for artistic research"],
  ["JAR", "journal for artistic research"],
  ["JSS", "sonic studies"],
  ["RUUKKU", "ruukku"],
  ["HUB", "journal of research in art, design and society"],
  ["ArteActa", "arteacta"],
];

function journalOf(row: any): string | null {
  const v = row?.published_in;
  const names = (Array.isArray(v) ? v : [v]).map((n: any) =>
    String((n && typeof n === "object" ? n.name : n) || "").toLowerCase());
  for (const [short, phrase] of PR_JOURNALS) {
    if (names.some((n) => n.includes(phrase))) return short;
  }
  return null;
}

function vals(v: any): string[] {
  if (Array.isArray(v)) return v.filter(Boolean).map(String);
  return v ? [String(v)] : [];
}

// "a 12, b 9, …" — every value, zeros omitted.
function countLine(rs: any[], key: string): string {
  const c: Record<string, number> = {};
  for (const r of rs) for (const x of new Set(vals(r[key]))) c[x] = (c[x] || 0) + 1;
  const parts = Object.entries(c).sort((a, b) => b[1] - a[1]).map(([k, n]) => `${k} ${n}`);
  return parts.length ? parts.join(", ") : "—";
}

function periodOf(y: string): string {
  const n = Number(y);
  if (n <= 2014) return "≤2014";
  if (n <= 2018) return "2015–18";
  if (n <= 2022) return "2019–22";
  return "2023–26";
}

const CROSS_FIELDS: [string, string][] = [
  ["research_approach", "RESEARCH APPROACH"],
  ["methodological_framing", "METHODOLOGICAL FRAMING"],
  ["artistic_medium", "ARTISTIC MEDIUM"],
  ["research_themes", "RESEARCH THEMES"],
  ["relevance_reach", "RELEVANCE REACH"],
  ["impact_types", "IMPACT TYPES"],
  ["impact_evidence_level", "IMPACT EVIDENCE LEVEL"],
  ["impact_scope_domain", "IMPACT SCOPE"],
];

// Label pairs between two fields: for each value of `a`, how many works also
// carry each value of `b` (same field: unordered pairs).
function pairLines(rs: any[], a: string, b: string): string {
  const out: string[] = [];
  const aVals = [...new Set(rs.flatMap((r) => vals(r[a])))].sort();
  for (const x of aVals) {
    const withX = rs.filter((r) => vals(r[a]).includes(x));
    const c: Record<string, number> = {};
    for (const r of withX) {
      for (const y of new Set(vals(r[b]))) {
        if (a === b && y <= x) continue;
        c[y] = (c[y] || 0) + 1;
      }
    }
    const parts = Object.entries(c).sort((p, q) => q[1] - p[1]).map(([k, n]) => `${k} ${n}`);
    if (parts.length) out.push(`  ${x} (n=${withX.length}) + ${parts.join(", ")}`);
  }
  return out.join("\n") || "  —";
}

// How much of a change between two periods happens inside journals and how
// much comes from which journals publish most. Exact split of the change in a
// label's share (p2 − p1), in percentage points:
//   within  = Σ_j w1_j·(r2_j − r1_j)   journals of the base period, base-period weights
//   mix     = shifts in weight among those journals in the later period
//   new     = journals that publish only in the later period
// r_j is the label's share in journal j, w1_j the journal's share of the base period.
function decompose(base: any[], later: any[], key: string, label: string) {
  const has = (r: any) => vals(r[key]).includes(label);
  const group = (rs: any[]) => {
    const g: Record<string, any[]> = {};
    for (const r of rs) (g[journalOf(r) || "other"] ||= []).push(r);
    return g;
  };
  const g1 = group(base), g2 = group(later);
  const share = (rs: any[]) => rs.filter(has).length / rs.length;
  const p1 = share(base), p2 = share(later);
  let atBaseMix = 0;
  for (const [j, rs] of Object.entries(g1)) {
    const r2 = g2[j] ? share(g2[j]) : share(rs); // journal gone: count as unchanged
    atBaseMix += (rs.length / base.length) * r2;
  }
  const old = later.filter((r) => g1[journalOf(r) || "other"]);
  const atLaterMix = old.length ? share(old) : atBaseMix;
  return {
    p1, p2,
    within: atBaseMix - p1,
    mix: atLaterMix - atBaseMix,
    fresh: p2 - atLaterMix,
  };
}

const MIX_FIELDS: [string, string][] = [
  ["research_approach", "RESEARCH APPROACH"],
  ["methodological_framing", "METHODOLOGICAL FRAMING"],
  ["artistic_medium", "ARTISTIC MEDIUM"],
  ["research_themes", "RESEARCH THEMES"],
  ["relevance_reach", "RELEVANCE REACH"],
  ["impact_types", "IMPACT TYPES"],
];

function mixAdjusted(coded: any[], periods: string[]): string {
  if (periods.length < 2) return "";
  const rowsIn = (p: string) => coded.filter((r) => {
    const y = extractYear(r.created_at || ""); return y && periodOf(y) === p;
  });
  const last = periods[periods.length - 1];
  const later = rowsIn(last);
  const bases = periods.slice(0, -1).slice(0, 2).map((p) => [p, rowsIn(p)] as [string, any[]]);
  const pct = (x: number) => `${(100 * x).toFixed(1)}%`;
  const pp = (x: number) => `${x >= 0 ? "+" : "−"}${Math.abs(100 * x).toFixed(1)}`;
  const jn = (rs: any[]) => [...new Set(rs.map((r) => journalOf(r) || "other"))].join(", ");
  const head = `CHANGE OVER TIME, SPLIT INTO WITHIN-JOURNAL CHANGE AND JOURNAL MIX (percentage points; computed, not estimated).
For each label: its share of all works in each period, then the change to ${last} split exactly into
  within = change inside the journals of the earlier period, holding their earlier mix fixed;
  mix = change from those journals' shares of output shifting;
  new journals = effect of journals with no works in the earlier period.
The three parts sum to the total. Journals per period: ${[...bases, [last, later] as [string, any[]]].map(([p, rs]) => `${p} (n=${rs.length}): ${jn(rs)}`).join("; ")}.
Labels on fewer than 10 works across these periods are left out.
${baselineNote(bases, later, last)}`;
  const sections = MIX_FIELDS.map(([k, label]) => {
    const all = [...new Set([...bases.flatMap(([, b]) => b), ...later].flatMap((r) => vals(r[k])))].sort();
    const lines = all.map((v) => {
      const count = [...bases.flatMap(([, b]) => b), ...later].filter((r) => vals(r[k]).includes(v)).length;
      if (count < 10) return null;
      const parts = bases.map(([p, b]) => {
        const d = decompose(b, later, k, v);
        return `from ${p} ${pct(d.p1)}: ${pp(d.p2 - d.p1)} = within ${pp(d.within)}, mix ${pp(d.mix)}, new journals ${pp(d.fresh)}`;
      });
      return `  ${v} (${last} ${pct(later.filter((r) => vals(r[k]).includes(v)).length / later.length)}) — ${parts.join(" · ")}`;
    }).filter(Boolean);
    return lines.length ? `${label}:\n${lines.join("\n")}` : null;
  }).filter(Boolean);
  return `${head}\n\n${sections.join("\n\n")}`;
}

// Which earlier period to headline a change from: the first one in which
// every journal that publishes in both earlier periods is present. An earlier
// base that lacks some of them, or is dominated by one journal, is flagged.
function baselineNote(bases: [string, any[]][], later: any[], last: string): string {
  if (!bases.length) return "";
  const js = (rs: any[]) => new Set(rs.map((r) => journalOf(r) || "other"));
  const laterJ = js(later);
  const full = bases.find(([, b]) => {
    const bj = js(b);
    return bases.every(([, o]) => [...js(o)].every((j) => !laterJ.has(j) || bj.has(j)));
  }) || bases[bases.length - 1];
  // Largest journal's share of a period; 40% or more is flagged as dominance.
  const top = (rs: any[]) => {
    const c: Record<string, number> = {};
    for (const r of rs) { const j = journalOf(r) || "other"; c[j] = (c[j] || 0) + 1; }
    const [j, k] = Object.entries(c).sort((x, y) => y[1] - x[1])[0];
    return { j, share: Math.round(100 * k / rs.length), c };
  };
  const describe = (p: string, rs: any[]) => {
    const t = top(rs);
    return `${p} (n=${rs.length}): largest journal ${t.j} ${t.share}%${t.share >= 40 ? " — DOMINATED BY ONE JOURNAL" : ""}`;
  };
  const notes = bases.filter(([p]) => p !== full[0]).map(([p, b]) => {
    const { c } = top(b);
    const missing = [...js(full[1])].filter((j) => !c[j] && laterJ.has(j));
    return missing.length
      ? `${p} has no ${missing.join(", ")} works, so ${missing.join(", ")} ${missing.length > 1 ? "count as new journals" : "counts as a new journal"} in changes from it`
      : null;
  }).filter(Boolean);
  const fullTop = top(full[1]);
  return `BASELINES. Composition of each period: ${[...bases, [last, later] as [string, any[]]].map(([p, rs]) => describe(p, rs)).join("; ")}.
Headline the change from ${full[0]}, the first period with all the long-running journals, and show the change from the other period(s) as well${notes.length ? ` (${notes.join("; ")})` : ""}. Where they disagree in size or direction, say so.` +
    (fullTop.share >= 40 ? `
Caution: ${full[0]} itself is ${fullTop.share}% ${fullTop.j}, so changes from it partly measure ${fullTop.j}'s shrinking share rather than a trend.` : "") + `
Before calling a change a collapse, surge, turn or trend, read the label across ALL periods (the BY PERIOD and GROUPS BY PERIOD tables). If the baseline period is the odd one out and the latest period is back near the earlier level, call it a temporary rise or dip that receded, not a trend.`;
}

// The practice-based × theoretical split (the four groups a practice-based /
// practice-as-research question needs), and a few key label pairs, over time.
function groupLine(rs: any[]): string {
  const has = (r: any, l: string) => vals(r.research_approach).includes(l);
  let a = 0, b = 0, c = 0, d = 0;
  for (const r of rs) {
    const pb = has(r, "practice-based"), th = has(r, "theoretical");
    if (pb && th) b++; else if (pb) a++; else if (th) c++; else d++;
  }
  const f = (k: number) => `${k} (${(100 * k / rs.length).toFixed(1)}%)`;
  return `practice-based only ${f(a)}, both ${f(b)}, theoretical only ${f(c)}, neither ${f(d)}`;
}

const KEY_PAIRS: [string, string, string, string][] = [
  ["research_approach", "practice-based", "research_approach", "autoethnographic"],
  ["research_approach", "practice-based", "research_approach", "performative"],
  ["research_approach", "practice-based", "methodological_framing", "process-based"],
  ["research_approach", "practice-based", "methodological_framing", "embodied"],
  ["research_approach", "theoretical", "research_approach", "comparative"],
  ["research_approach", "historical", "methodological_framing", "archival"],
  ["research_approach", "collaborative", "methodological_framing", "relational"],
  ["research_approach", "participatory", "methodological_framing", "relational"],
  ["research_approach", "speculative", "research_approach", "practice-based"],
  ["research_approach", "practice-based", "impact_types", "epistemic / methodological"],
];

function groupsOverTime(coded: any[], journals: string[], periods: string[]): string {
  const inP = (rs: any[], p: string) => rs.filter((r) => { const y = extractYear(r.created_at || ""); return y && periodOf(y) === p; });
  const byP = periods.map((p) => [p, inP(coded, p)] as [string, any[]]).filter(([, rs]) => rs.length);
  const g1 = byP.map(([p, rs]) => `  ${p} (n=${rs.length}): ${groupLine(rs)}`).join("\n");
  const g2 = journals.flatMap((j) => periods.map((p) => {
    const rs = inP(coded.filter((r) => (journalOf(r) || "other") === j), p);
    return rs.length ? `  ${j} ${p} (n=${rs.length}): ${groupLine(rs)}` : null;
  }).filter(Boolean)).join("\n");
  const pairs = KEY_PAIRS.map(([fa, la, fb, lb]) => `  ${la} + ${lb}: ` + byP.map(([p, rs]) => {
    const both = rs.filter((r) => vals(r[fa]).includes(la) && vals(r[fb]).includes(lb)).length;
    const base = rs.filter((r) => vals(r[fa]).includes(la)).length;
    return `${p} ${both} of ${base} ${la}`;
  }).join(", ")).join("\n");
  return `PRACTICE-BASED × THEORETICAL GROUPS BY PERIOD (all journals; each work in exactly one group):
${g1}

PRACTICE-BASED × THEORETICAL GROUPS BY JOURNAL AND PERIOD:
${g2}

KEY LABEL PAIRS BY PERIOD (all journals; works carrying both, out of works carrying the first label):
${pairs}`;
}

function buildCrossTabs(prRows: any[], withImpactByYear: boolean): string {
  const coded = prRows.filter((r) => vals(r.research_approach).length > 0);
  const n = coded.length;
  const byYear: Record<string, any[]> = {};
  const byJournal: Record<string, any[]> = {};
  for (const r of coded) {
    const y = extractYear(r.created_at || "");
    if (y) (byYear[y] ||= []).push(r);
    const j = journalOf(r) || "other";
    (byJournal[j] ||= []).push(r);
  }
  const years = Object.keys(byYear).sort();
  const journals = PR_JOURNALS.map(([j]) => j).filter((j) => byJournal[j]);
  if (byJournal["other"]) journals.push("other");

  const jy = journals.map((j) => {
    const c: Record<string, number> = {};
    for (const r of byJournal[j]) { const y = extractYear(r.created_at || ""); if (y) c[y] = (c[y] || 0) + 1; }
    return `  ${j} (n=${byJournal[j].length}): ` +
      Object.entries(c).sort().map(([y, k]) => `${y} ${k}`).join(", ");
  }).join("\n");

  const yearFields = CROSS_FIELDS.filter(([k]) =>
    !["research_themes", "relevance_reach"].includes(k) &&
    (withImpactByYear || !k.startsWith("impact_")));
  const byYearSections = yearFields.map(([k, label]) =>
    `${label} BY YEAR:\n` + years.map((y) => `  ${y} (n=${byYear[y].length}): ${countLine(byYear[y], k)}`).join("\n")
  ).join("\n\n");

  const byJournalSections = CROSS_FIELDS.map(([k, label]) =>
    `${label} BY JOURNAL:\n` + journals.map((j) => `  ${j} (n=${byJournal[j].length}): ${countLine(byJournal[j], k)}`).join("\n")
  ).join("\n\n");

  // Journal × period × field: separates a change within journals from a
  // change in which journals publish most.
  const periods = ["≤2014", "2015–18", "2019–22", "2023–26"];
  const jpSections = CROSS_FIELDS.filter(([k]) => !["impact_evidence_level", "impact_scope_domain"].includes(k))
    .map(([k, label]) => `${label} BY JOURNAL AND PERIOD:\n` + journals.flatMap((j) => periods.map((p) => {
      const rs = byJournal[j].filter((r) => { const y = extractYear(r.created_at || ""); return y && periodOf(y) === p; });
      return rs.length ? `  ${j} ${p} (n=${rs.length}): ${countLine(rs, k)}` : null;
    }).filter(Boolean)).join("\n")).join("\n\n");

  // Corpus level by period (all journals pooled): steadier than single years,
  // several of which have fewer than 30 works.
  const periodRows: Record<string, any[]> = {};
  for (const r of coded) {
    const y = extractYear(r.created_at || "");
    if (y) (periodRows[periodOf(y)] ||= []).push(r);
  }
  const usedPeriods = periods.filter((p) => periodRows[p]?.length);
  const byPeriodSections = CROSS_FIELDS.filter(([k]) => withImpactByYear || !["impact_evidence_level", "impact_scope_domain"].includes(k))
    .map(([k, label]) => `${label} BY PERIOD (all journals):\n` +
      usedPeriods.map((p) => `  ${p} (n=${periodRows[p].length}): ${countLine(periodRows[p], k)}`).join("\n")
    ).join("\n\n");

  const mixSection = mixAdjusted(coded, usedPeriods);
  const groupSection = groupsOverTime(coded, journals, usedPeriods);

  const pairs: [string, string][] = [
    ["research_approach", "research_approach"],
    ["methodological_framing", "methodological_framing"],
    ["research_approach", "methodological_framing"],
    ["research_approach", "artistic_medium"],
    ["methodological_framing", "artistic_medium"],
    ["research_themes", "research_approach"],
    ["research_themes", "methodological_framing"],
    ["impact_types", "research_approach"],
  ];
  const pairSections = pairs.map(([a, b]) =>
    `PAIRS ${a.toUpperCase()} × ${b.toUpperCase()} (works carrying both):\n${pairLines(coded, a, b)}`
  ).join("\n\n");

  // Values the coder returned outside the defined vocabularies; kept aside in
  // custom_metadata.off_vocab, never counted in the tables above.
  const offC: Record<string, Record<string, number>> = {};
  for (const r of coded) {
    for (const [f, vs] of Object.entries(r.custom_metadata?.off_vocab || {})) {
      for (const v of vals(vs)) ((offC[f] ||= {})[v] = (offC[f][v] || 0) + 1);
    }
  }
  const offLines = Object.entries(offC).map(([f, c]) => `  ${f}: ` +
    Object.entries(c).sort((x, y) => y[1] - x[1]).slice(0, 15).map(([k, m]) => `${k} ${m}`).join(", ")).join("\n");

  return `
CROSS-TABULATIONS — PEER-REVIEWED SUBSET, ${n} works with extracted metadata (out of ${prRows.length}).
${yearSourceLine(prRows)}
Complete counts (no top-N cut-off); values with zero works are omitted. Labels are multi-label, so rows
within a group can sum to more than its n. Journals: ${PR_JOURNALS.map(([s, p]) => `${s} = "${p}"`).join("; ")}.

WORKS BY JOURNAL AND YEAR:
${jy}

${byYearSections}

${byPeriodSections}

${mixSection}

${groupSection}

${byJournalSections}

${jpSections}

${pairSections}

OFF-VOCABULARY VALUES (returned by the coder outside the defined lists; kept aside and NOT counted anywhere above; top 15 per field):
${offLines || "  none"}
`;
}

// How the data were made. Sent to the model with every question, so that it
// attaches the right caveats itself (it cannot see any of this in the counts).
const METHODS_NOTE = `HOW THE DATA WERE MADE — read before interpreting; state the caveats that bear on your answer.
- YEAR is the publication date of the work's journal issue (from RC's master list) where known, otherwise the RC record's creation date, which often precedes publication; the YEAR SOURCE line says how many works use each. JSS issues 1–6 were moved onto RC in 2018 and carry the date of that move, not their original issue date, so JSS figures before 2019 are approximate; say so when a claim rests on them.
- Editorials and journal site pages are left out of every count; they are not research expositions.
- Every label is MODEL-CODED: Claude Sonnet 4.6 read each exposition's title, the first 800 characters of the abstract and the first 6,000 characters of the body (opening sections, not the full exposition, and no images or media) and assigned labels from fixed vocabularies (extraction schema v2.4). Author names were not sent. The coding has not yet been validated against expert coding. Labels drawn from the opening text may over-represent how authors frame and justify their work, relative to what the practice in later pages and media does.
- ARTISTIC MEDIUM is the medium the text describes, not an inventory of the files in the exposition. Every exposition contains text; "text" as a medium means writing is part of the work.
- IMPACT TYPES record only change the text EXPLICITLY claims; an empty value is common and correct. IMPACT EVIDENCE LEVEL is the strongest evidence that the claimed impact itself occurred (asserted / documented / externally validated). It is NOT a measure of how well the practice is documented.
- RESEARCH THEMES (16) were derived from the peer-reviewed expositions themselves (topic modelling, then curated). RELEVANCE REACH is the coder's judgement of disciplinary breadth.
- Values the coder returned outside the fixed lists are kept aside (OFF-VOCABULARY VALUES) and are not counted in any table; do not treat them as labels.
- SDG labels come from a separate classifier (Aurora) run on title, keywords and abstract; it has been unavailable since December 2026, so recent works often lack them.
- In the whole-corpus scope, most works outside the peer-reviewed journals were coded earlier with an older schema (v1) and vocabulary; research themes and reach exist mainly for the peer-reviewed subset.

RULES FOR CLAIMS
- Ground every quantitative claim in a figure from the statistics, with its denominator.
- Before you say a change happens "within journals" or "in the field" rather than through journal mix, cite the per-journal figures (BY JOURNAL AND PERIOD) that show it for each journal you mean; if only some journals show it, say which.
- For how much of a change is journal mix, quote CHANGE OVER TIME, SPLIT INTO WITHIN-JOURNAL CHANGE AND JOURNAL MIX; do not estimate it. Follow the BASELINES note: headline the baseline it names, report the other with its caveat, and do not pick whichever baseline gives the larger change. If a baseline period is dominated by one journal, a change from it is partly that journal's shrinking share; read the label across all periods before calling it a trend.
- For how combinations of labels (e.g. practice-based with or without theoretical) change over time or differ between journals, use the GROUPS and KEY LABEL PAIRS BY PERIOD tables; the other PAIRS tables are for the whole subset only.
- Describe trends from the BY PERIOD tables. If you show single years, show every year in the range, not a selection, and mark years under 30 works where you use them.
- Any composite index you construct is your own construction: say how it is built and show the underlying label figures.`;

function buildStats(rows: any[], scope = "all"): string {
  // When scoped to a subset (currently the peer-reviewed journals) `rows` is
  // already that subset, so every distribution below is computed and denominated
  // over it — a single denominator, no whole-corpus/peer-reviewed split.
  const scopedToPR = scope === "peer_reviewed";
  const total = rows.length;
  const hasMeta = (r: any) => Array.isArray(r.research_approach) && r.research_approach.length > 0;
  const extracted   = rows.filter(hasMeta).length;
  const unavailable = rows.filter(r => r.unavailable && !hasMeta(r)).length;
  const pending     = total - extracted - unavailable;

  // Aurora SDG labels live under custom_metadata.sdg_labels — flatten to a
  // top-level field so dist()/cross-tab helpers can aggregate them.
  for (const r of rows) {
    r._sdg = Array.isArray(r.custom_metadata?.sdg_labels) ? r.custom_metadata.sdg_labels : [];
  }
  const sdgTagged = rows.filter((r) => r._sdg.length > 0).length;

  // Year counts
  const yearMap: Record<string, number> = {};
  for (const r of rows) {
    const y = extractYear(r.created_at || "");
    if (y) yearMap[y] = (yearMap[y] || 0) + 1;
  }
  const yearStr = Object.entries(yearMap).sort().map(([y, c]) => `  ${y}: ${c}`).join("\n");

  // Impact types by year (trend)
  const byYear: Record<string, any[]> = {};
  for (const r of rows) {
    const y = extractYear(r.created_at || "");
    if (y) { if (!byYear[y]) byYear[y] = []; byYear[y].push(r); }
  }
  const impactTrend = Object.entries(byYear).sort()
    .map(([y, rs]) => {
      const top = dist(rs, "impact_types", true).map(([k, v]) => `${k}(${v})`).join(", ");
      return `  ${y}: ${top || "—"}`;
    }).join("\n");

  // Research approach by journal (top 8 journals)
  const topJournals = dist(rows, "published_in", true).slice(0, 8).map(([k]) => k);
  const approachByJournal = topJournals.map(j => {
    const jRows = rows.filter(r => Array.isArray(r.published_in) && r.published_in.includes(j));
    const top = dist(jRows, "research_approach", true).slice(0, 5).map(([k, v]) => `${k}(${v})`).join(", ");
    return `  ${j}: ${top || "—"}`;
  }).join("\n");

  // SDG by year and by journal (same cross-tab shape as the impact/approach ones)
  const sdgTrend = Object.entries(byYear).sort()
    .map(([y, rs]) => {
      const top = dist(rs, "_sdg", true).map(([k, v]) => `${k}(${v})`).join(", ");
      return `  ${y}: ${top || "—"}`;
    }).join("\n");

  const sdgByJournal = topJournals.map(j => {
    const jRows = rows.filter(r => Array.isArray(r.published_in) && r.published_in.includes(j));
    const top = dist(jRows, "_sdg", true).slice(0, 5).map(([k, v]) => `${k}(${v})`).join(", ");
    return `  ${j}: ${top || "—"}`;
  }).join("\n");

  // ── Peer-reviewed subset ──────────────────────────────────────────────────
  // research_themes / relevance_reach exist ONLY for the peer-reviewed venues,
  // so their distributions and trends are computed over this subset, with
  // peer-reviewed year totals as the denominator (NOT the corpus-wide totals
  // in EXPOSITIONS BY YEAR above).
  const prRows  = scopedToPR ? rows : rows.filter(isPeerReviewed);
  const prTotal = prRows.length;
  const prThemed = prRows.filter((r) => Array.isArray(r.research_themes) && r.research_themes.length > 0).length;

  const prByYear: Record<string, any[]> = {};
  for (const r of prRows) {
    const y = extractYear(r.created_at || "");
    if (y) { if (!prByYear[y]) prByYear[y] = []; prByYear[y].push(r); }
  }
  const prYearStr = Object.entries(prByYear).sort()
    .map(([y, rs]) => `  ${y}: ${rs.length}`).join("\n");

  // Research themes by year (the temporal view) — peer-reviewed only
  const themeTrend = Object.entries(prByYear).sort()
    .map(([y, rs]) => {
      const top = dist(rs, "research_themes", true).map(([k, v]) => `${k}(${v})`).join(", ");
      return `  ${y} (n=${rs.length}): ${top || "—"}`;
    }).join("\n");

  // Relevance reach by year — peer-reviewed only
  const reachTrend = Object.entries(prByYear).sort()
    .map(([y, rs]) => {
      const top = dist(rs, "relevance_reach", true).map(([k, v]) => `${k}(${v})`).join(", ");
      return `  ${y} (n=${rs.length}): ${top || "—"}`;
    }).join("\n");

  // Research themes by peer-reviewed journal — restricted to venue names that
  // are themselves peer-reviewed (isPeerVenue), not just the top-8 published_in
  // values by frequency, which pulled in institutional-portal tags riding along
  // on the same peer-reviewed rows' multi-valued published_in arrays.
  const prJournals = dist(prRows, "published_in", true)
    .map(([k]) => k).filter(isPeerVenue);
  const themesByJournal = prJournals.map((j) => {
    const jRows = prRows.filter((r) => Array.isArray(r.published_in) && r.published_in.includes(j));
    const top = dist(jRows, "research_themes", true).map(([k, v]) => `${k}(${v})`).join(", ");
    return `  ${j} (n=${jRows.length}): ${top || "—"}`;
  }).join("\n");

  const themesSection = scopedToPR
    ? `
RESEARCH THEMES (multi-label, counts exceed ${total}):\n${fmt(dist(prRows, "research_themes", true), 20)}

RELEVANCE REACH:\n${fmt(dist(prRows, "relevance_reach", true), 10)}

RESEARCH THEMES BY YEAR (all themes; denominators are EXPOSITIONS BY YEAR above):\n${themeTrend}

RELEVANCE REACH BY YEAR:\n${reachTrend}

RESEARCH THEMES BY JOURNAL (all themes):\n${themesByJournal}
`
    : `
PEER-REVIEWED SUBSET: ${prTotal} expositions across the 7 peer-reviewed journals; ${prThemed} carry research_themes. research_themes and relevance_reach were extracted ONLY for this subset — every theme/reach figure below is out of these ${prTotal}, not the ${total}-exposition corpus.

RESEARCH THEMES (peer-reviewed only; multi-label, counts exceed ${prTotal}):\n${fmt(dist(prRows, "research_themes", true), 20)}

RELEVANCE REACH (peer-reviewed only):\n${fmt(dist(prRows, "relevance_reach", true), 10)}

PEER-REVIEWED EXPOSITIONS BY YEAR (denominator for the theme/reach trends below):\n${prYearStr}

RESEARCH THEMES BY YEAR (peer-reviewed only, all themes):\n${themeTrend}

RELEVANCE REACH BY YEAR (peer-reviewed only):\n${reachTrend}

RESEARCH THEMES BY JOURNAL (peer-reviewed journals, all themes):\n${themesByJournal}
`;

  const langSection = dist(rows, "language").length > 0
    ? `\nLANGUAGE:\n${fmt(dist(rows, "language"), 20)}\n` : "";

  const header = scopedToPR
    ? `SCOPE: PEER-REVIEWED JOURNAL SUBSET ONLY — ${total} expositions across the 7 peer-reviewed journals (Journal for Artistic Research, RUUKKU, VIS, Journal of Sonic Studies, HUB, ArteActa, ARJAZZ – Journal for Artistic Research in Jazz). EVERY figure below is out of these ${total} (${extracted} carry extracted metadata). This is a subset of the full Research Catalogue; do not reference the wider corpus unless the question asks.`
    : `CORPUS: ${total} expositions (${extracted} with extracted metadata, ${unavailable} no longer available on RC so unextractable, ${pending} pending extraction)`;
  const yearHeading = scopedToPR ? "EXPOSITIONS BY YEAR (peer-reviewed subset)" : "EXPOSITIONS BY YEAR (whole corpus)";

  return `${header}

PUBLISHED IN:\n${fmt(dist(rows, "published_in", true), 30)}

RESEARCH APPROACH:\n${fmt(dist(rows, "research_approach", true))}

ARTISTIC MEDIUM:\n${fmt(dist(rows, "artistic_medium", true))}

METHODOLOGICAL FRAMING:\n${fmt(dist(rows, "methodological_framing", true))}

IMPACT TYPES:\n${fmt(dist(rows, "impact_types", true))}

SDG LABELS — Aurora classifier (${sdgTagged} of ${total} expositions carry ≥1 goal; multi-label, so counts exceed that total):\n${fmt(dist(rows, "_sdg", true), 20)}
${themesSection}${langSection}
${yearHeading}:\n${yearStr}

IMPACT TYPES BY YEAR (all types):\n${impactTrend}

SDG BY YEAR (all goals):\n${sdgTrend}

RESEARCH APPROACH BY JOURNAL (top 8 journals):\n${approachByJournal}

SDG BY JOURNAL (top 5 per top journal):\n${sdgByJournal}
${buildCrossTabs(prRows, !scopedToPR)}`;
}

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
  if (req.method !== "POST") return Response.json({ error: "POST required" }, { status: 405, headers: CORS });

  const expected = Deno.env.get("APP_PASSPHRASE");
  if (!expected) {
    return Response.json({ error: "APP_PASSPHRASE secret not set in this edge function" }, { status: 500, headers: CORS });
  }
  if (req.headers.get("x-app-key") !== expected) {
    return Response.json({ error: "Unauthorized — check the access passphrase in ⚙ settings" }, { status: 401, headers: CORS });
  }

  const SUPABASE_URL = Deno.env.get("SUPABASE_URL")!;
  const KEY          = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;
  const sbHeaders    = { "Content-Type": "application/json", apikey: KEY, Authorization: "Bearer " + KEY };

  let body: any;
  try {
    body = await req.json();
  } catch {
    return Response.json({ error: "Invalid JSON" }, { status: 400, headers: CORS });
  }

  // Data mode — return the raw metadata rows for the client-side visual
  // explorer (charts). No Anthropic call, no question required.
  if (body?.mode === "data") {
    try {
      const rows = await fetchAllExpositions(SUPABASE_URL, sbHeaders);
      return Response.json({ rows, total: rows.length }, { headers: CORS });
    } catch (err: any) {
      return Response.json({ error: err.message ?? "Internal error" }, { status: 500, headers: CORS });
    }
  }

  // Stats mode — return the exact aggregated stats string the model is given,
  // with no Anthropic call. Diagnostic: lets you confirm which build is live
  // (e.g. that the "RESEARCH THEMES BY YEAR" section is present and populated).
  if (body?.mode === "stats") {
    try {
      const rows = await fetchAllExpositions(SUPABASE_URL, sbHeaders);
      const scope = (body?.scope as string) || "all";
      const scoped = scope === "peer_reviewed" ? rows.filter(isPeerReviewed) : rows;
      return Response.json(
        { stats: buildStats(scoped, scope), total: rows.length, scopedTotal: scoped.length, scope },
        { headers: CORS },
      );
    } catch (err: any) {
      return Response.json({ error: err.message ?? "Internal error" }, { status: 500, headers: CORS });
    }
  }

  const anthropicKey = Deno.env.get("ANTHROPIC_API_KEY");
  if (!anthropicKey) {
    return Response.json({ error: "ANTHROPIC_API_KEY secret not set in this edge function" }, { status: 500, headers: CORS });
  }

  const question = (body?.question as string) || "";
  const model    = (body?.model as string) || "claude-sonnet-5";
  const history  = (body?.history as { q: string; a: string }[]) || [];
  const scope    = (body?.scope as string) || "all";
  if (!question?.trim()) return Response.json({ error: "question is required" }, { status: 400, headers: CORS });

  try {
    const rows       = await fetchAllExpositions(SUPABASE_URL, sbHeaders);
    const scopedRows = scope === "peer_reviewed" ? rows.filter(isPeerReviewed) : rows;
    const scopedTotal = scopedRows.length;
    const stats      = buildStats(scopedRows, scope);

    // Build messages — stats appear only in the first user message to avoid
    // repeating them for every follow-up (saves tokens, keeps context clean)
    const firstQ = history.length > 0 ? history[0].q : question;
    const messages: { role: string; content: string }[] = [
      { role: "user", content: `Statistics:\n\n${stats}\n\nQuestion: ${firstQ}` },
    ];
    if (history.length > 0) {
      messages.push({ role: "assistant", content: history[0].a });
      for (let i = 1; i < history.length; i++) {
        messages.push({ role: "user",      content: history[i].q });
        messages.push({ role: "assistant", content: history[i].a });
      }
      messages.push({ role: "user", content: question });
    }

    const metaPct = Math.round(
      scopedRows.filter((r: any) => Array.isArray(r.research_approach) && r.research_approach.length).length
      / (scopedTotal || 1) * 100);

    const scopeParagraph = scope === "peer_reviewed"
      ? `SCOPE — the entire analysis is restricted to the peer-reviewed journal subset (${scopedTotal} expositions across 7 journals). Every dimension — publication venue, research approach, medium, methodological framing, impact types, SDG labels, research themes, relevance reach, and all by-year and by-journal trends — is computed over these ${scopedTotal} expositions, so there is a SINGLE denominator: give every percentage out of ${scopedTotal}, or out of the relevant per-year total in "EXPOSITIONS BY YEAR". Do not compare against or reference the wider ~6,700-exposition corpus unless the user explicitly asks.`
      : `SCOPE — two denominators, do not conflate them. Corpus-wide dimensions (published-in, research approach, medium, methodological framing, impact types, SDG labels, and the "EXPOSITIONS BY YEAR"/"IMPACT TYPES BY YEAR"/"SDG BY YEAR" trends) cover the whole corpus. research_themes and relevance_reach — including "RESEARCH THEMES BY YEAR", "RELEVANCE REACH BY YEAR", and "RESEARCH THEMES BY JOURNAL" — exist ONLY for the peer-reviewed subset, so compute their percentages against "PEER-REVIEWED EXPOSITIONS BY YEAR" (or the peer-reviewed total), never against the whole-corpus year totals. A theme-by-year breakdown IS available; use it directly rather than saying temporal theme data is missing.`;

    const system = `You are a research analyst specialising in artistic research. You have aggregated statistics from the Research Catalogue (researchcatalogue.net), a platform hosting artistic research expositions. Use the statistics to answer the user's question analytically. Be specific — cite counts and percentages. Identify trends and patterns. Format your answer clearly using markdown headings and lists. Where data is incomplete (e.g. only ${metaPct}% of the expositions in scope have extracted metadata), note the limitation.

${scopeParagraph}

CROSS-TABULATIONS: the section of that name gives complete counts for the peer-reviewed subset: works by journal and year, every field by year, by period (all journals) and by journal, by journal and period, the change between periods split into within-journal change and journal mix, the practice-based × theoretical groups and key label pairs by period (and the groups by journal and period), and label pairs (works carrying both labels). Use them for overlaps and trends instead of estimating from totals or bounds. Before reading a change over time as a change in the field, check WORKS BY JOURNAL AND YEAR and the BY JOURNAL AND PERIOD tables: it may be a change in which journals publish most. Treat years or groups with fewer than about 30 works as indicative only, and say so.

${METHODS_NOTE}

This is a conversation — build on your previous answers when relevant.`;

    // What the model was given, returned with the answer so the app can save
    // it beside the answer (the statistics go only with the first question).
    const provenance = {
      model, generatedAt: new Date().toISOString(), system,
      stats: history.length === 0 ? stats : null,
    };

    // Per-call output ceiling. High enough that most answers finish in one call;
    // if a long analysis still hits the ceiling (stop_reason "max_tokens") we
    // continue it automatically below rather than returning a half answer that
    // the user has to nudge to finish.
    const MAX_TOKENS = 8192;
    const MAX_CONTINUATIONS = 3;

    const callClaude = async (msgs: { role: string; content: string }[]) => {
      const res = await fetch("https://api.anthropic.com/v1/messages", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "x-api-key": anthropicKey,
          "anthropic-version": "2023-06-01",
        },
        body: JSON.stringify({ model, max_tokens: MAX_TOKENS, system, messages: msgs }),
      });
      if (!res.ok) {
        const e = await res.json().catch(() => ({}));
        throw new Error("Claude " + res.status + ": " + (e.error?.message ?? res.statusText));
      }
      return res.json();
    };

    // Streaming mode (the app sends stream: true). The gateway answers 504 when
    // no response has started within its time limit, and a long Opus answer
    // over the large statistics block can take longer than that to finish. So
    // the answer is sent as it is written, as NDJSON lines:
    //   {"p":1}            keep-alive, sent when nothing else went out for 10 s
    //   {"t":"..."}        a piece of the answer
    //   {"done":true,...}  the end (total, scopedTotal, scope, truncated)
    //   {"error":"..."}    a failure after the stream started
    // If the platform still cuts the connection, the app keeps what arrived.
    if (body?.stream === true) {
      const enc = new TextEncoder();
      const stream = new ReadableStream({
        async start(controller) {
          let last = Date.now();
          const send = (obj: unknown) => {
            controller.enqueue(enc.encode(JSON.stringify(obj) + "\n"));
            last = Date.now();
          };
          const ping = setInterval(() => { if (Date.now() - last > 10000) send({ p: 1 }); }, 2000);
          send({ p: 1 });
          try {
            let convo = messages.slice();
            let stop = "max_tokens";
            for (let i = 0; stop === "max_tokens" && i <= MAX_CONTINUATIONS; i++) {
              const res = await fetch("https://api.anthropic.com/v1/messages", {
                method: "POST",
                headers: {
                  "Content-Type": "application/json",
                  "x-api-key": anthropicKey,
                  "anthropic-version": "2023-06-01",
                },
                body: JSON.stringify({ model, max_tokens: MAX_TOKENS, system, messages: convo, stream: true }),
              });
              if (!res.ok || !res.body) {
                const e = await res.json().catch(() => ({}));
                throw new Error("Claude " + res.status + ": " + (e.error?.message ?? res.statusText));
              }
              const reader = res.body.getReader();
              const dec = new TextDecoder();
              let buf = "", text = "";
              stop = "";
              while (true) {
                const { value, done } = await reader.read();
                if (done) break;
                buf += dec.decode(value, { stream: true });
                let nl;
                while ((nl = buf.indexOf("\n")) >= 0) {
                  const line = buf.slice(0, nl).trim();
                  buf = buf.slice(nl + 1);
                  if (!line.startsWith("data:")) continue;
                  let ev: any;
                  try { ev = JSON.parse(line.slice(5)); } catch { continue; }
                  if (ev.type === "content_block_delta" && ev.delta?.type === "text_delta") {
                    text += ev.delta.text;
                    send({ t: ev.delta.text });
                  } else if (ev.type === "message_delta" && ev.delta?.stop_reason) {
                    stop = ev.delta.stop_reason;
                  } else if (ev.type === "error") {
                    throw new Error("Claude: " + (ev.error?.message ?? "stream error"));
                  }
                }
              }
              if (stop === "max_tokens") {
                convo = [
                  ...convo,
                  { role: "assistant", content: text },
                  { role: "user", content: "Continue exactly where you left off. Do not repeat anything you have already written, and do not add any preamble." },
                ];
              }
            }
            send({ done: true, total: rows.length, scopedTotal, scope, truncated: stop === "max_tokens", ...provenance });
          } catch (err: any) {
            console.error(err);
            send({ error: err.message ?? "Internal error" });
          } finally {
            clearInterval(ping);
            controller.close();
          }
        },
      });
      return new Response(stream, {
        headers: { ...CORS, "Content-Type": "application/x-ndjson; charset=utf-8", "Cache-Control": "no-cache" },
      });
    }

    // Generate, and while the model stopped only because it ran out of output
    // budget, feed its partial back and ask it to continue seamlessly. Text is
    // concatenated with no separator so a mid-sentence/mid-word break rejoins
    // cleanly. Guarded by MAX_CONTINUATIONS so a pathological case can't loop.
    let convo = messages.slice();
    let answer = "";
    let stop = "max_tokens";
    for (let i = 0; stop === "max_tokens" && i <= MAX_CONTINUATIONS; i++) {
      const data = await callClaude(convo);
      const text = (data.content ?? []).map((b: any) => b?.text ?? "").join("");
      answer += text;
      stop = data.stop_reason;
      if (stop === "max_tokens") {
        convo = [
          ...convo,
          { role: "assistant", content: text },
          { role: "user", content: "Continue exactly where you left off. Do not repeat anything you have already written, and do not add any preamble." },
        ];
      }
    }

    return Response.json(
      { answer, total: rows.length, scopedTotal, scope, truncated: stop === "max_tokens", ...provenance },
      { headers: CORS },
    );

  } catch (err: any) {
    console.error(err);
    return Response.json({ error: err.message ?? "Internal error" }, { status: 500, headers: CORS });
  }
});
