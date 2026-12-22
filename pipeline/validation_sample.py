#!/usr/bin/env python3
"""
validation_sample.py — draw the sample for the coding-validation study
(plan: the "Validation study in two parts, 2027" doc). Defaults are Part 1
(January–February 2027): 100 core works, at least 3 per cell, 10 calibration.
Part 2 (autumn): --n 60 --min-per-cell 2 --calibration 5 --exclude <Part 1
manifest.json>, so no work is drawn twice.

Each coder gets their own works: --overlap works (default half the core) are
coded by every coder, for agreement; the rest are split between the coders.
All coders code the calibration set.

Draws, reproducibly from a seed:
  - a CORE sample (default 100) of peer-reviewed works, stratified by
    journal × period: every cell gets at least --min-per-cell works (or all of
    them, if it has fewer); the rest is allocated in proportion to cell size
    (largest remainders). Within each cell the works are ordered by the model's
    practice-based × theoretical group and drawn at an even interval from a
    random start, so every group appears in proportion.
  - a CALIBRATION set (default 10) from the works left over, drawn the same
    systematic way across all journals and periods. Used to train the codebook;
    never scored.

Year and scope follow the analytics: year = journal issue date
(custom_metadata.issue.date), else the record's creation year; editorials,
journal site pages and withdrawn works are left out; only works with a v2.4
coding (research_approach present) are eligible.

Modes:
  python3 validation_sample.py              # dry run: allocation and group
                                            # counts only, no per-work output
  python3 validation_sample.py --write      # also write the sample files to
                                            # --out (default output/validation)
  python3 validation_sample.py --sheets output/validation --codebook codebook.xlsx
        # after calibration: new coding_<coder>.xlsx with the frozen codebook,
        # in output/validation/sheets-<codebook name>/ (no database access)

--write fetches each sampled work's text from RC and writes, in --out:
  sheets/calibration_<coder>.xlsx, sheets/coding_<coder>.xlsx — Excel coding
        workbooks (validation_sheets.py): code, RC link, title, one 1/empty
        column per value of the coded fields (CODED_FIELDS; values read from
        extraction_schema.json), role of practice, rationale, evidence quote,
        values missing from the lists, notes; plus checks, a worked example,
        the codebook and the role-of-practice list. No model labels and no
        author names. Each coder's rows are in a random order of their own.
  codebook_draft.xlsx — the codebook to fill in (Codebook and Role of
        practice tabs) before or after calibration.
  texts/<code>.txt  — the text the model saw: title (first 70 characters),
        abstract (first 800) and body (first 6,000), as in
        pipeline.build_extraction_prompt; plus the full title.
  model_labels.json — the model's labels for the sampled works, frozen at the
        draw date. PRIVATE: holds per-work impact labels, so it stays on the
        server and out of the repository and of any shared folder.
  manifest.json — seed, date, settings, allocation, the ids drawn and the ids
        of every eligible work, so the draw can be checked, repeated and
        excluded from a later one (--exclude).

Run --write on the server (output/ is git-ignored), not on GitHub Actions:
artifacts of a public repository can be downloaded by any signed-in user.

Needs SUPABASE_URL and SUPABASE_SERVICE_KEY (not for --sheets), and openpyxl
for --write and --sheets. Writes nothing to the database.
"""
import argparse
import json
import math
import os
import random
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

PAGE = 1000
PERIODS = ["≤2014", "2015–18", "2019–22", "2023–26"]
# Same order and phrases as PR_JOURNALS in supabase/functions/analytics/index.ts
# (VIS and ARJAZZ names also contain "journal for artistic research").
PR_JOURNALS = [
    ("ARJAZZ", "journal for artistic research in jazz"),
    ("VIS", "nordic journal for artistic research"),
    ("JAR", "journal for artistic research"),
    ("JSS", "sonic studies"),
    ("RUUKKU", "ruukku"),
    ("HUB", "journal of research in art, design and society"),
    ("ArteActa", "arteacta"),
]
JOURNAL_ORDER = [j for j, _ in PR_JOURNALS]
GROUPS = ["practice-based only", "both", "theoretical only", "neither"]

# Fields the experts code in Part 1 (artistic medium is left out). Every value
# of each field becomes one yes/no column; values come from the schema file, so
# the sheets always match the vocabulary the model was given.
CODED_FIELDS = ["research_approach", "methodological_framing", "research_themes",
                "relevance_reach", "impact_types", "impact_evidence_level",
                "impact_scope_domain"]
SCHEMA_PATH = Path(__file__).with_name("extraction_schema.json")


def schema_values(path=SCHEMA_PATH):
    dims = {d.get("name") or d.get("key"): d for d in json.loads(path.read_text())["array_dimensions"]}
    missing = [f for f in CODED_FIELDS if f not in dims or not dims[f].get("values")]
    if missing:
        sys.exit(f"extraction_schema.json has no value list for: {', '.join(missing)}")
    return {f: list(dims[f]["values"]) for f in CODED_FIELDS}


def schema_prompts(path=SCHEMA_PATH):
    dims = {d.get("name") or d.get("key"): d for d in json.loads(path.read_text())["array_dimensions"]}
    return {f: dims[f].get("prompt", "") for f in CODED_FIELDS}


# (column, field, value), e.g. ("research_approach: practice-based", "research_approach", "practice-based")
LABELS = [(f"{f}: {v}", f, v) for f, vs in schema_values().items() for v in vs]

TITLE_MAX, ABSTRACT_MAX, BODY_MAX = 70, 800, 6000   # as in pipeline.py
FIELDS = ("id,title,abstract,published_in,created_at,custom_metadata,unavailable,"
          "extracted_at," + ",".join(CODED_FIELDS))


# ── Pure helpers (no network) ─────────────────────────────────────────────────

def journal_of(published_in):
    v = published_in if isinstance(published_in, list) else [published_in]
    names = [str((n.get("name") if isinstance(n, dict) else n) or "").lower() for n in v]
    for short, phrase in PR_JOURNALS:
        if any(phrase in n for n in names):
            return short
    return None


def year_of(row):
    iss = (row.get("custom_metadata") or {}).get("issue") or {}
    m = re.search(r"(\d{4})", str(iss.get("date") or "")) or \
        re.search(r"(\d{4})", str(row.get("created_at") or ""))
    return int(m.group(1)) if m else None


def period_of(y):
    return "≤2014" if y <= 2014 else "2015–18" if y <= 2018 else "2019–22" if y <= 2022 else "2023–26"


def vals(v):
    if isinstance(v, list):
        return [str(x) for x in v if x]
    return [str(v)] if v else []


def group_of(row):
    a = set(vals(row.get("research_approach")))
    p, t = "practice-based" in a, "theoretical" in a
    return GROUPS[0] if p and not t else GROUPS[1] if p and t else GROUPS[2] if t else GROUPS[3]


def eligible_rows(rows):
    """Peer-reviewed, coded, dated research expositions, with journal/period/group."""
    out, left_out = [], Counter()
    for r in rows:
        j = journal_of(r.get("published_in"))
        if not j:
            continue
        kind = ((r.get("custom_metadata") or {}).get("issue") or {}).get("kind")
        if kind:
            left_out[kind] += 1
            continue
        if r.get("unavailable"):
            left_out["withdrawn"] += 1
            continue
        if not vals(r.get("research_approach")):
            left_out["not coded"] += 1
            continue
        y = year_of(r)
        if not y:
            left_out["no year"] += 1
            continue
        out.append({**r, "_journal": j, "_year": y, "_period": period_of(y), "_group": group_of(r)})
    return out, left_out


def allocate(cell_sizes, n, minimum):
    """Minimum per cell (or all), the rest in proportion, largest remainders."""
    alloc = {c: min(s, minimum) for c, s in cell_sizes.items()}
    rem = n - sum(alloc.values())
    if rem < 0:
        sys.exit(f"--n {n} is smaller than the minimum allocation {sum(alloc.values())}")
    rest = {c: s - alloc[c] for c, s in cell_sizes.items()}
    total = sum(rest.values())
    if rem > total:
        sys.exit(f"--n {n} is larger than the eligible works {sum(cell_sizes.values())}")
    quota = {c: rem * r / total if total else 0 for c, r in rest.items()}
    for c in alloc:
        alloc[c] += math.floor(quota[c])
    short = n - sum(alloc.values())
    for c in sorted(quota, key=lambda c: (-(quota[c] - math.floor(quota[c])), c))[:short]:
        alloc[c] += 1
    return alloc


def systematic(items, k, rng):
    """k items at an even interval from a random start (items already ordered)."""
    if k >= len(items):
        return list(items)
    step = len(items) / k
    start = rng.random() * step
    return [items[int(start + i * step)] for i in range(k)]


def draw(rows, n, minimum, n_calib, seed):
    """Returns (core, calibration, allocation, cell_sizes). Deterministic for a
    given seed and set of rows."""
    rng = random.Random(seed)
    rows = sorted(rows, key=lambda r: r["id"])
    tiebreak = {r["id"]: rng.random() for r in rows}
    gorder = {g: i for i, g in enumerate(GROUPS)}

    cells = defaultdict(list)
    for r in rows:
        cells[(r["_journal"], r["_period"])].append(r)
    sizes = {c: len(v) for c, v in cells.items()}
    alloc = allocate(sizes, n, minimum)

    core = []
    for c in sorted(cells, key=lambda c: (JOURNAL_ORDER.index(c[0]), PERIODS.index(c[1]))):
        ordered = sorted(cells[c], key=lambda r: (gorder[r["_group"]], tiebreak[r["id"]]))
        core += systematic(ordered, alloc[c], rng)

    taken = {r["id"] for r in core}
    pool = sorted((r for r in rows if r["id"] not in taken),
                  key=lambda r: (JOURNAL_ORDER.index(r["_journal"]), PERIODS.index(r["_period"]),
                                 gorder[r["_group"]], tiebreak[r["id"]]))
    calib = systematic(pool, n_calib, rng)
    return core, calib, alloc, sizes


def assign_codes(core, calib, seed):
    """Random order, so sheets don't run journal by journal. Codes V001…, C01…"""
    rng = random.Random(f"{seed}-codes")
    core, calib = list(core), list(calib)
    rng.shuffle(core)
    rng.shuffle(calib)
    return ([(f"V{i:03d}", r) for i, r in enumerate(core, 1)],
            [(f"C{i:02d}", r) for i, r in enumerate(calib, 1)])


def split_coders(coded_core, coders, overlap, seed):
    """Every coder gets the `overlap` shared works plus an even share of the
    rest. Shared works are drawn systematically across journal × period ×
    group, so they mirror the sample; the rest are dealt out in the same order.
    Returns ({coder: [codes in that coder's own random order]}, shared codes)."""
    rng = random.Random(f"{seed}-coders")
    gorder = {g: i for i, g in enumerate(GROUPS)}
    tiebreak = {code: rng.random() for code, _ in sorted(coded_core)}
    ordered = sorted(coded_core, key=lambda cr: (JOURNAL_ORDER.index(cr[1]["_journal"]),
                                                 PERIODS.index(cr[1]["_period"]),
                                                 gorder[cr[1]["_group"]], tiebreak[cr[0]]))
    shared = systematic(ordered, overlap, rng)
    shared_codes = {c for c, _ in shared}
    rest = [cr for cr in ordered if cr[0] not in shared_codes]
    out = {}
    for i, coder in enumerate(coders):
        codes = sorted(shared_codes) + [c for c, _ in rest[i::len(coders)]]
        random.Random(f"{seed}-order-{coder}").shuffle(codes)
        out[coder] = codes
    return out, sorted(shared_codes)


def exclude_earlier(rows, manifests, left_out):
    """Drop works drawn before (core and calibration) in the given manifests."""
    taken = set()
    for m in manifests:
        ids = json.loads(Path(m).read_text()).get("sample_ids")
        if not ids:
            sys.exit(f"{m} has no sample_ids (drawn before --exclude existed?)")
        taken |= set(ids.get("core", [])) | set(ids.get("calibration", []))
    kept = [r for r in rows if r["id"] not in taken]
    if taken:
        left_out["in an earlier draw"] = len(rows) - len(kept)
    return kept


def report(eligible, core, calib, alloc, sizes, left_out, args):
    eligible_n = len(eligible)
    def cell_line(j):
        parts = [f"{alloc[(j, p)]} of {sizes[(j, p)]}" if (j, p) in sizes else "—" for p in PERIODS]
        return f"| {j} | " + " | ".join(parts) + \
               f" | {sum(alloc.get((j, p), 0) for p in PERIODS)} | {sum(sizes.get((j, p), 0) for p in PERIODS)} |"

    gc_all = Counter(r["_group"] for r in eligible)
    gc_core = Counter(r["_group"] for r in core)
    jc_cal = Counter(r["_journal"] for r in calib)
    pc_cal = Counter(r["_period"] for r in calib)
    lines = [
        f"## Validation sample — {'files written' if args.write else 'dry run, no per-work output'}",
        "",
        f"Seed {args.seed}; core {args.n} (at least {args.min_per_cell} per cell); "
        f"calibration {args.calibration}. Eligible works: {eligible_n}. "
        "Left out: " + (", ".join(f"{k} {v}" for k, v in sorted(left_out.items())) or "none") + ".",
        "",
        "| Journal | " + " | ".join(PERIODS) + " | Sample | Works |",
        "| --- | " + " | ".join("---" for _ in PERIODS) + " | --- | --- |",
        *[cell_line(j) for j in JOURNAL_ORDER if any((j, p) in sizes for p in PERIODS)],
        "| **All** | " + " | ".join(str(sum(alloc.get((j, p), 0) for j in JOURNAL_ORDER)) for p in PERIODS)
        + f" | {sum(alloc.values())} | {sum(sizes.values())} |",
        "",
        "Practice-based × theoretical group (model's coding), share of all eligible works vs the core sample:",
        *[f"- {g}: {100 * gc_all[g] / max(1, eligible_n):.1f}% of works, "
          f"{gc_core[g]} in the sample ({100 * gc_core[g] / max(1, len(core)):.1f}%)" for g in GROUPS],
        "",
        "Calibration set by journal: " + ", ".join(f"{j} {jc_cal[j]}" for j in JOURNAL_ORDER if jc_cal[j])
        + "; by period: " + ", ".join(f"{p} {pc_cal[p]}" for p in PERIODS if pc_cal[p]) + ".",
    ]
    text = "\n".join(lines)
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as fh:
            fh.write(text + "\n")


# ── I/O (network and files) ───────────────────────────────────────────────────

def fetch_rows(sb):
    rows, start = [], 0
    while True:
        r = sb.table("expositions").select(FIELDS).order("id").range(start, start + PAGE - 1).execute()
        rows += r.data or []
        if len(r.data or []) < PAGE:
            return rows
        start += PAGE


def model_text(row):
    """The text the model was given (pipeline.build_extraction_prompt), fetched
    afresh from RC. An exposition edited on RC since its extraction may differ."""
    from pipeline import extract_pages, fetch_expo_json, NOT_FOUND, EXTRACT_TEXT_MAX
    content = fetch_expo_json(row["id"])
    if content is NOT_FOUND or not content:
        return None
    body = "\n\n".join(p["text"] for p in extract_pages(content))
    title = (row.get("title") or "Untitled")[:TITLE_MAX]
    abstract = row.get("abstract") or ""
    excerpt = body[:EXTRACT_TEXT_MAX]
    truncated = "…[truncated]" if len(body) > EXTRACT_TEXT_MAX else ""
    return (f"Title: {title}\n"
            f"Abstract: {abstract[:ABSTRACT_MAX] if abstract else '(none)'}\n"
            f"Content: {excerpt}{truncated}\n")


def rc_url(expo_id):
    return f"https://www.researchcatalogue.net/view/{expo_id}"


def write_sheets(folder, sheet_rows, assignment, calibration_codes, *, study, codebook=None, which=("calibration", "coding")):
    """The coders' workbooks. sheet_rows: {code: (code, rc_url, title)}."""
    from validation_sheets import write_workbook
    values, prompts = schema_values(), schema_prompts()
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for coder, codes in assignment.items():
        sets = {"calibration": ("calibration set", calibration_codes), "coding": ("core sample", codes)}
        for kind in which:
            set_name, cs = sets[kind]
            path = folder / f"{kind}_{coder}.xlsx"
            write_workbook(path, [sheet_rows[c] for c in cs], values, prompts,
                           coder=coder, set_name=set_name, study=study, codebook=codebook)
            written.append(path.name)
    return written


def write_outputs(out, coded_core, coded_calib, alloc, sizes, eligible, args):
    from validation_sheets import write_workbook
    out.mkdir(parents=True, exist_ok=True)
    (out / "texts").mkdir(exist_ok=True)
    failed = []
    for code, r in coded_core + coded_calib:
        text = model_text(r)
        if text is None:
            failed.append(code)
            text = "(RC text could not be fetched; code from the RC link)\n"
        (out / "texts" / f"{code}.txt").write_text(
            f"{code}\nFull title: {r.get('title') or ''}\n{rc_url(r['id'])}\n\n"
            "--- Text given to the model ---\n" + text, encoding="utf-8")

    coders = args.coder_list
    assignment, shared = split_coders(coded_core, coders, args.overlap, args.seed)
    sheet_rows = {code: (code, rc_url(r["id"]), r.get("title") or "") for code, r in coded_core + coded_calib}
    calib_codes = [c for c, _ in coded_calib]
    written = write_sheets(out / "sheets", sheet_rows, assignment, calib_codes, study=args.study)
    write_workbook(out / "codebook_draft.xlsx", [], schema_values(), schema_prompts(),
                   coder="(project lead)", set_name="codebook draft", study=args.study)

    snapshot = []
    for code, r in coded_core + coded_calib:
        snapshot.append({
            "code": code, "id": r["id"], "set": "core" if code.startswith("V") else "calibration",
            "journal": r["_journal"], "period": r["_period"], "year": r["_year"],
            "group": r["_group"], "extracted_at": r.get("extracted_at"),
            "labels": {k: (lab in vals(r.get(field))) for k, field, lab in LABELS},
            **{f: vals(r.get(f)) for f in CODED_FIELDS},
        })
    (out / "model_labels.json").write_text(json.dumps(snapshot, ensure_ascii=False, indent=1), encoding="utf-8")

    manifest = {
        "drawn_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "seed": args.seed, "n": args.n, "min_per_cell": args.min_per_cell,
        "calibration": args.calibration,
        "coder": {"model": "claude-sonnet-4-6", "schema": "v2.4",
                  "window": f"title[:{TITLE_MAX}], abstract[:{ABSTRACT_MAX}], body[:{BODY_MAX}]"},
        "allocation": [{"journal": j, "period": p, "works": sizes[(j, p)], "sample": alloc[(j, p)]}
                       for (j, p) in sorted(sizes, key=lambda c: (JOURNAL_ORDER.index(c[0]), PERIODS.index(c[1])))],
        "study": args.study,
        "coders": coders, "overlap": args.overlap,
        "assignment": assignment, "shared": shared,
        "calibration_codes": calib_codes,
        "sheet_rows": [list(sheet_rows[c]) for c in sorted(sheet_rows)],
        "fields": CODED_FIELDS,
        "labels": [k for k, _, _ in LABELS],
        "excluded_earlier_draws": [str(p) for p in args.exclude],
        "sample_ids": {"core": sorted(r["id"] for _, r in coded_core),
                       "calibration": sorted(r["id"] for _, r in coded_calib)},
        "eligible_ids": sorted(r["id"] for r in eligible),
        "text_fetch_failed": failed,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\nWrote {len(coded_core)} + {len(coded_calib)} works to {out}/; workbooks: {', '.join(written)}"
          + (f"; RC text not fetched for {', '.join(failed)}" if failed else ""))
    print("model_labels.json holds per-work impact labels: keep it on this machine.")


def rebuild_sheets(args):
    """After calibration: new coding workbooks carrying the frozen codebook."""
    from validation_sheets import load_codebook
    if not args.codebook:
        sys.exit("--sheets needs --codebook")
    m = json.loads((args.sheets / "manifest.json").read_text())
    if "assignment" not in m:
        sys.exit("that manifest has no coder assignment (drawn before the Excel sheets)")
    if m["fields"] != CODED_FIELDS or m["labels"] != [k for k, _, _ in LABELS]:
        sys.exit("the schema's coded values have changed since the draw; the sheets would not match")
    codebook = load_codebook(args.codebook)
    folder = args.sheets / f"sheets-{args.codebook.stem}"
    rows = {r[0]: tuple(r) for r in m["sheet_rows"]}
    written = write_sheets(folder, rows, m["assignment"], m["calibration_codes"],
                           study=m.get("study", args.study), codebook=codebook, which=("coding",))
    filled = sum(1 for d in codebook["definitions"].values() if d[0])
    print(f"Wrote {', '.join(written)} to {folder}/ with {codebook['name']} "
          f"({filled} of {len(LABELS)} values defined)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--write", action="store_true", help="write the sample files (default: dry run)")
    ap.add_argument("--out", default="output/validation", help="folder for --write")
    ap.add_argument("--seed", type=int, default=20270104)
    ap.add_argument("--n", type=int, default=100, help="core sample size")
    ap.add_argument("--min-per-cell", type=int, default=3)
    ap.add_argument("--calibration", type=int, default=10)
    ap.add_argument("--exclude", action="append", default=[], type=Path, metavar="MANIFEST",
                    help="manifest.json of an earlier draw; its works are not drawn again (repeatable)")
    ap.add_argument("--coders", default="A,B", help="coder labels, comma-separated (default A,B)")
    ap.add_argument("--overlap", type=int, default=None,
                    help="core works coded by every coder (default: half the core sample)")
    ap.add_argument("--study", default="Part 1 (January–February 2027)", help="shown on the workbooks")
    ap.add_argument("--sheets", type=Path, metavar="DRAW_FOLDER",
                    help="rebuild the coding workbooks of an earlier --write draw with --codebook")
    ap.add_argument("--codebook", type=Path, help="filled codebook workbook (Codebook and Role of practice tabs)")
    args = ap.parse_args()
    args.coder_list = [c.strip() for c in args.coders.split(",") if c.strip()]
    if args.overlap is None:
        args.overlap = args.n // 2
    if len(set(args.coder_list)) != len(args.coder_list) or not args.coder_list:
        sys.exit("--coders needs distinct labels")
    if not 0 <= args.overlap <= args.n:
        sys.exit("--overlap must be between 0 and --n")

    if args.sheets:
        return rebuild_sheets(args)

    url, key = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_SERVICE_KEY")
    if not url or not key:
        sys.exit("SUPABASE_URL and SUPABASE_SERVICE_KEY are required")
    from supabase import create_client
    sb = create_client(url, key)

    eligible, left_out = eligible_rows(fetch_rows(sb))
    eligible = exclude_earlier(eligible, args.exclude, left_out)
    core, calib, alloc, sizes = draw(eligible, args.n, args.min_per_cell, args.calibration, args.seed)
    report(eligible, core, calib, alloc, sizes, left_out, args)
    k = len(args.coder_list)
    per = [args.overlap + len(range(i, args.n - args.overlap, k)) for i in range(k)]
    print("\nCoders: " + "; ".join(f"{c} {p} core works ({args.overlap} shared)" for c, p in zip(args.coder_list, per))
          + f"; each also codes the {len(calib)} calibration works.")
    if args.write:
        out = Path(args.out)
        if out.exists() and any(out.iterdir()):
            sys.exit(f"{out} is not empty: move the earlier draw away first (a draw is never overwritten)")
        coded_core, coded_calib = assign_codes(core, calib, args.seed)
        write_outputs(out, coded_core, coded_calib, alloc, sizes, eligible, args)


if __name__ == "__main__":
    main()
