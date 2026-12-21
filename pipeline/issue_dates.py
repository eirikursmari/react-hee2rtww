#!/usr/bin/env python3
"""
issue_dates.py — store each peer-reviewed work's journal issue and its
publication date, and mark works that are not research expositions.

Why: the analytics used the RC record's creation date ("created") as the year.
An exposition is often created a year or more before its issue appears. RC's
master list (map.rcdata.org/internal_research.json) also gives each work's
`issue` and a `published` date. Works in one issue share a publication date,
apart from a few later re-publications, so the issue date is taken as the date
most of the issue's works carry (ties: the earliest).

Written to custom_metadata.issue (merged; nothing else is touched):
    {"id", "number", "title", "date": "YYYY-MM-DD",
     "date_source": "...",  # only when the date is a documented correction
                            # (JSS issues 1–6, see JSS_ORIGINAL_YEARS)
     "kind": "editorial" | "site_page"   # left out of the analytics
    }

Usage:
    python3 issue_dates.py            # dry run: report only, no writes
    python3 issue_dates.py --apply    # write

Needs SUPABASE_URL and SUPABASE_SERVICE_KEY.
"""
import argparse
import os
import re
import sys
from collections import Counter, defaultdict

from supabase import create_client

from pipeline import fetch_internal_research, is_peer_reviewed

PAGE = 1000

# JSS pages that are not expositions (home page, book reviews, tables of contents).
SITE_PAGE_IDS = {558606, 558982, 558896}
# JSS issues 1–6 were moved onto RC in 2018; their RC dates are that move.
# Original years from the journal's own issue list (supplied 2026-12-21; the
# list gives years only, so these are stored as a bare year). Issues 7–15 on
# the same list match the issue dates computed from RC, which supports it.
JSS_ORIGINAL_YEARS = {"01": "2012", "02": "2012", "03": "2013",
                      "04": "2013", "05": "2013", "06": "2014"}
EDITORIAL = re.compile(r"\beditorial\b", re.I)


def journal_short(expo):
    names = " ".join((p.get("name") or "").lower() for p in expo.get("published_in") or [])
    return "JSS" if "sonic studies" in names else None


def period(y):
    y = int(y)
    return "≤2014" if y <= 2014 else "2015–18" if y <= 2018 else "2019–22" if y <= 2022 else "2023–26"


def issue_records(master):
    """{expo_id: custom_metadata.issue} for every peer-reviewed work in the master list."""
    pr = [e for e in master if is_peer_reviewed(e.get("published_in")) and e.get("issue")]
    by_issue = defaultdict(list)
    for e in pr:
        by_issue[e["issue"].get("id")].append(e)
    issue_date = {}
    for iid, es in by_issue.items():
        days = Counter((e.get("published") or "")[:10] for e in es if e.get("published"))
        if days:
            top = max(days.values())
            issue_date[iid] = min(d for d, n in days.items() if n == top)
    out = {}
    for e in pr:
        iss = e["issue"]
        rec = {"id": iss.get("id"), "number": iss.get("number"), "title": iss.get("title"),
               "date": issue_date.get(iss.get("id"))}
        if journal_short(e) == "JSS" and iss.get("number") in JSS_ORIGINAL_YEARS:
            rec["date"] = JSS_ORIGINAL_YEARS[iss["number"]]
            rec["date_source"] = "JSS issue list (year only); RC dates are the 2018 move onto RC"
        if e["id"] in SITE_PAGE_IDS:
            rec["kind"] = "site_page"
        elif EDITORIAL.search(e.get("title") or ""):
            rec["kind"] = "editorial"
        out[e["id"]] = rec
    return out


def fetch_rows(sb):
    rows, start = [], 0
    while True:
        r = (sb.table("expositions").select("id,created_at,published_in,custom_metadata")
             .order("id").range(start, start + PAGE - 1).execute())
        rows += r.data or []
        if len(r.data or []) < PAGE:
            return rows
        start += PAGE


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    args = ap.parse_args()

    url, key = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_SERVICE_KEY")
    if not url or not key:
        sys.exit("SUPABASE_URL and SUPABASE_SERVICE_KEY are required")
    sb = create_client(url, key)

    recs = issue_records(fetch_internal_research())
    rows = fetch_rows(sb)
    pr_rows = [r for r in rows if is_peer_reviewed(r.get("published_in"))]

    updates, moved, kinds, missing, migrated = [], Counter(), Counter(), 0, Counter()
    shift = Counter()
    for r in pr_rows:
        rec = recs.get(r["id"])
        if not rec:
            missing += 1
            continue
        if rec.get("kind"):
            kinds[rec["kind"]] += 1
        m = re.search(r"(\d{4})", r.get("created_at") or "")   # stored in several formats
        cy = m.group(1) if m else ""
        if rec.get("date") and cy:
            d = int(rec["date"][:4]) - int(cy)
            shift[d] += 1
            if period(cy) != period(rec["date"][:4]):
                moved[f"{period(cy)} → {period(rec['date'][:4])}"] += 1
        if rec.get("date_source"):
            migrated[period(rec["date"][:4])] += 1
        cm = dict(r.get("custom_metadata") or {})
        if cm.get("issue") != rec:
            cm["issue"] = rec
            updates.append((r["id"], cm))

    lines = [
        "## Issue dates " + ("(APPLIED)" if args.apply else "(dry run, nothing written)"),
        "",
        f"- Peer-reviewed rows in the table: {len(pr_rows)}; found in RC's master list: "
        f"{len(pr_rows) - missing}; not in the master list (withdrawn or moved; keep their "
        f"creation date): {missing}",
        f"- Rows to write: {len(updates)}",
        f"- Issue year minus creation year: " + ", ".join(f"{k:+d}: {v}" for k, v in sorted(shift.items())),
        f"- Works that change period: {sum(moved.values())}",
        *[f"  - {k}: {v}" for k, v in sorted(moved.items())],
        f"- Left out of the analytics: editorials {kinds['editorial']}, site pages {kinds['site_page']}",
        f"- JSS issues 1–6 (original years from the journal's issue list) by period: "
        + ", ".join(f"{k} {v}" for k, v in sorted(migrated.items())),
    ]
    report = "\n".join(lines)
    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as fh:
            fh.write(report + "\n")

    if args.apply:
        for expo_id, cm in updates:
            sb.table("expositions").update({"custom_metadata": cm}).eq("id", expo_id).execute()
        print(f"\nWrote {len(updates)} rows.")


if __name__ == "__main__":
    main()
