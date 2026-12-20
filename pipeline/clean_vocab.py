#!/usr/bin/env python3
"""
clean_vocab.py — bring stored codings onto the controlled vocabularies.

Each array column (research_approach, artistic_medium, methodological_framing,
impact_*, research_themes, relevance_reach) should hold only the values defined
in extraction_schema.json. The model sometimes returns others (some prompts
invite it: "Add others if clearly applicable"). This script:

  - maps spelling variants onto the defined value ("Process based" →
    "process-based");
  - moves every other value to custom_metadata.off_vocab[<field>], so nothing
    is lost and it can be reviewed or promoted into the vocabulary later.

Scope: rows coded with the v2.4 schema only (non-empty research_themes). The
~3.6k older v1 codings use a different vocabulary and are left untouched.

The same rule now runs on every new extraction (pipeline.vocab_split).

Usage:
    python3 clean_vocab.py            # dry run: report only, no writes
    python3 clean_vocab.py --apply    # write the changes

Needs SUPABASE_URL and SUPABASE_SERVICE_KEY.
"""
import argparse
import os
import sys
from collections import Counter, defaultdict

from supabase import create_client

from pipeline import _canon, core_vocab, vocab_split

PAGE = 1000


def fetch_rows(sb, fields):
    rows, start = [], 0
    while True:
        r = (sb.table("expositions").select(",".join(["id", "custom_metadata", *fields]))
             .order("id").range(start, start + PAGE - 1).execute())
        rows += r.data or []
        if len(r.data or []) < PAGE:
            return rows
        start += PAGE


def as_list(v):
    if isinstance(v, list):
        return [str(x) for x in v if x]
    return [str(v)] if v else []


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    args = ap.parse_args()

    url, key = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_SERVICE_KEY")
    if not url or not key:
        sys.exit("SUPABASE_URL and SUPABASE_SERVICE_KEY are required")
    sb = create_client(url, key)

    voc = core_vocab()
    fields = sorted(voc)
    rows = fetch_rows(sb, fields)
    v24 = [r for r in rows if as_list(r.get("research_themes"))]

    respelled = defaultdict(Counter)   # field -> "variant → value" -> n
    moved = defaultdict(Counter)       # field -> off-vocab value -> n
    rows_by_field = Counter()
    updates = []
    for r in v24:
        original = {f: as_list(r.get(f)) for f in fields}
        clean, off = vocab_split(original)
        changed = {f: clean[f] for f in fields if clean[f] != original[f]}
        for f in fields:
            for v in original[f]:
                hit = voc[f].get(_canon(v))
                if hit and hit != v:
                    respelled[f][f"{v} → {hit}"] += 1
        for f, vs in off.items():
            moved[f].update(vs)
        for f in changed:
            rows_by_field[f] += 1
        if changed or off:
            cm = dict(r.get("custom_metadata") or {})
            prev = dict(cm.get("off_vocab") or {})
            for f, vs in off.items():
                prev[f] = list(dict.fromkeys([*prev.get(f, []), *vs]))
            cm["off_vocab"] = prev
            updates.append((r["id"], {**changed, "custom_metadata": cm}))

    lines = [
        "## Vocabulary clean-up " + ("(APPLIED)" if args.apply else "(dry run, nothing written)"),
        "",
        f"- Rows in the table: {len(rows)}; coded with v2.4 (in scope): {len(v24)}; "
        f"older v1 codings left untouched: {len(rows) - len(v24)}",
        f"- Rows to change: {len(updates)}",
        "",
        "| Field | Rows changed | Mapped (spelling or synonym) | Values moved to off_vocab | Distinct off-vocab values |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for f in fields:
        lines.append(f"| {f} | {rows_by_field[f]} | {sum(respelled[f].values())} | "
                     f"{sum(moved[f].values())} | {len(moved[f])} |")
    for f in fields:
        if respelled[f]:
            lines += ["", f"**{f}: mapped onto defined values**", ""]
            lines += [f"- {k}: {n}" for k, n in respelled[f].most_common(30)]
        if moved[f]:
            lines += ["", f"**{f}: moved to off_vocab** ({len(moved[f])} distinct)", ""]
            lines += ["; ".join(f"{k} {n}" for k, n in moved[f].most_common())]
    report = "\n".join(lines)
    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as fh:
            fh.write(report + "\n")

    if args.apply:
        done = 0
        for expo_id, upd in updates:
            sb.table("expositions").update(upd).eq("id", expo_id).execute()
            done += 1
        print(f"\nWrote {done} rows.")


if __name__ == "__main__":
    main()
