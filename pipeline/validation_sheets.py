#!/usr/bin/env python3
"""
validation_sheets.py — the Excel coding workbooks for the validation study
(used by validation_sample.py; plan: the "Validation study in two parts, 2027" doc).

One workbook per coder and set (calibration_A.xlsx, coding_A.xlsx …). Tabs:
  Read me           how to code, legend
  Coding            one row per work: code, RC link, title (filled in), then
                    minutes, one column per value of the coded fields (1 or
                    empty, colour-banded by field), role of practice (list),
                    rationale, evidence quote, values missing from the lists,
                    notes, and a Checks column that flags rule breaks
  Example           one worked row for a fictitious work, kept apart from the data
  Codebook          every field and value; definitions from --codebook if given
  Role of practice  the values of the role-of-practice list

read_workbook() reads a returned workbook back, checking that its header row
still matches the schema, for scoring against the model's labels.

Needs openpyxl (only for writing and reading workbooks).
"""
import sys
from pathlib import Path

FIELD_LABELS = {   # short headers: the narrow groups have 2–3 columns
    "research_approach": "Research approach",
    "methodological_framing": "Methodological framing",
    "research_themes": "Research themes",
    "relevance_reach": "Reach (one)",
    "impact_types": "Impact type",
    "impact_evidence_level": "Evidence (one)",
    "impact_scope_domain": "Scope",
}
SINGLE_VALUE = {"relevance_reach", "impact_evidence_level"}
TINTS = ["DCE6F1", "E2EFDA", "FFF2CC", "FCE4D6", "EDE7F6", "E0F2F1", "F2F2F2"]

# Draft values; replaced by the Role of practice tab of --codebook when given.
ROLE_OF_PRACTICE = [
    ("1 Practice is the research itself", "The artwork or performance is where the knowledge claim is made; the text accompanies it."),
    ("2 Practice as method", "Making or performing is the means of inquiry; the findings are stated in the text."),
    ("3 Practice as object of study", "The work reflects on a practice (the author's or others') from outside it."),
    ("4 Practice as illustration or context", "Practice appears but carries no part of the argument."),
    ("5 No artistic practice", "No artistic practice is involved."),
]
FIXED = [("Code", 8), ("RC link", 14), ("Title", 34), ("Minutes", 8)]
TAIL = [("Role of practice", 30), ("Rationale", 40), ("Evidence quote", 40),
        ("Values missing from the lists", 26), ("Notes", 26), ("Checks", 30)]
TAIL_KEYS = ["role_of_practice", "rationale", "evidence_quote", "missing_values", "notes"]
CODEBOOK_HEADER = ["Field", "Value", "What the model was told (field level)", "Definition",
                   "Include when", "Exclude when", "Example (work code)"]

EXAMPLE = {   # a fictitious work, for the Example tab only
    "code": "EX1", "url": "https://www.researchcatalogue.net/view/0000000",
    "title": "Listening along the shoreline: a sound walk as method (fictitious example)",
    "minutes": 32,
    "values": {"research_approach": ["practice-based", "autoethnographic", "experimental"],
               "methodological_framing": ["embodied", "site-specific", "phenomenological"],
               "research_themes": ["sound, listening & the sonic", "place, landscape & site",
                                   "ecology & the more-than-human"],
               "relevance_reach": ["cross-disciplinary"],
               "impact_types": ["epistemic / methodological"],
               "impact_evidence_level": ["asserted"],
               "impact_scope_domain": ["field-internal"]},
    "role": 1,   # index into the role list: "Practice as method"
    "rationale": "The walks are how the inquiry proceeds; the text reports what listening on the walks "
                 "revealed, so practice is the method rather than the result.",
    "evidence_quote": "\"I walked the same stretch of shoreline every morning for a year, and it was in this "
                      "repetition that the questions of the project took shape.\"",
    "missing_values": "field recording (medium)",
    "notes": "Impact claim is one sentence in the abstract: 'proposes the sound walk as a method for artistic research'.",
}

READ_ME = [
    ("h1", "Coding sheet — validation study, {study}"),
    ("", "Coder: {coder}   ·   Set: {set_name}   ·   Codebook: {codebook}"),
    ("", ""),
    ("b", "How to code one work"),
    ("", "1. Open the work's text file (texts/<code>.txt). Code ONLY from that text: title, abstract and the opening 6,000 characters."),
    ("", "   The RC link is there for orientation (to see the layout); do not code from what lies beyond the excerpt."),
    ("", "2. On the Coding tab, put 1 in every value column that applies. Leave the others empty (empty = does not apply)."),
    ("", "3. Reach and Evidence take ONE value at most. Leave Evidence and Scope empty when no impact type is marked."),
    ("", "4. Impact: mark only change the text EXPLICITLY claims. A work that is about heritage is not 'cultural preservation'."),
    ("", "5. Role of practice: pick one value from the list, then write a rationale of one or two sentences and paste a short quotation as evidence."),
    ("", "6. A value that fits but is missing from the lists goes in 'Values missing from the lists'."),
    ("", "7. Note the minutes spent. Questions go to the project lead, not to the other coder."),
    ("", ""),
    ("b", "Legend"),
    ("", "Pale yellow cells are yours to fill in. Grey columns (code, link, title) are filled in for you."),
    ("", "'Checks' flags rule breaks as you work; it should be empty when you finish a row."),
    ("", "The Example tab shows one coded row for a fictitious work. It is not part of the sample."),
    ("", "Do not add, remove or reorder columns: the sheet is read back by a script."),
    ("", ""),
    ("b", "What you never see"),
    ("", "The model's labels, and which works the other coder has. Rows are in a random order of your own."),
]


def _xl():
    try:
        import openpyxl  # noqa: F401
    except ImportError:
        sys.exit("openpyxl is needed for the coding workbooks: pip install openpyxl")
    import openpyxl
    return openpyxl


def layout(values_by_field):
    """Column numbers: {field: [(col, value), …]}, plus the tail columns."""
    col = len(FIXED) + 1
    groups = {}
    for f, vs in values_by_field.items():
        groups[f] = [(col + i, v) for i, v in enumerate(vs)]
        col += len(vs)
    tail = {k: col + i for i, k in enumerate(TAIL_KEYS)}
    return groups, tail, col + len(TAIL) - 1   # last column = Checks


def load_codebook(path):
    """Definitions and role-of-practice values from a filled codebook workbook
    (the Codebook and Role of practice tabs, as this module writes them)."""
    wb = _xl().load_workbook(path, read_only=True, data_only=True)
    defs = {}
    if "Codebook" in wb.sheetnames:
        rows = list(wb["Codebook"].iter_rows(values_only=True))
        if rows and list(rows[0][:len(CODEBOOK_HEADER)]) != CODEBOOK_HEADER:
            sys.exit(f"{path}: the Codebook tab's header row has changed")
        for r in rows[1:]:
            if r and r[0] and r[1]:
                defs[(str(r[0]).strip(), str(r[1]).strip())] = [("" if x is None else str(x)) for x in r[3:7]]
    roles = None
    if "Role of practice" in wb.sheetnames:
        roles = [(str(r[0]).strip(), "" if r[1] is None else str(r[1]))
                 for r in list(wb["Role of practice"].iter_rows(values_only=True))[1:] if r and r[0]]
    return {"definitions": defs, "roles": roles or None, "name": Path(path).name}


def write_workbook(path, works, values_by_field, prompts, *, coder, set_name, study, codebook=None):
    """works: [(code, rc_url, title)]. values_by_field: {field: [values]} in
    sheet order. prompts: {field: text the model was given}."""
    xl = _xl()
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter as L
    from openpyxl.worksheet.datavalidation import DataValidation

    F = "Arial"
    base, bold = Font(name=F, size=10), Font(name=F, size=10, bold=True)
    fill_in = PatternFill("solid", fgColor="FFFBE5")
    grey = PatternFill("solid", fgColor="EDEDED")
    thin = Side(style="thin", color="BFBFBF")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    roles = (codebook or {}).get("roles") or ROLE_OF_PRACTICE
    groups, tail, last = layout(values_by_field)
    first_val = len(FIXED) + 1

    wb = xl.Workbook()
    ws = wb.active
    ws.title = "Read me"
    fmt = {"study": study, "coder": coder, "set_name": set_name,
           "codebook": (codebook or {}).get("name") or "draft (definitions follow after calibration)"}
    for i, (style, text) in enumerate(READ_ME, 1):
        c = ws.cell(i, 1, text.format(**fmt))
        c.font = Font(name=F, size=14, bold=True) if style == "h1" else bold if style == "b" else base
    ws.column_dimensions["A"].width = 150

    def coding_sheet(title, rows, example=False):
        ws = wb.create_sheet(title)
        for c, (h, w) in enumerate(FIXED, 1):
            ws.merge_cells(start_row=1, start_column=c, end_row=2, end_column=c)
            cell = ws.cell(1, c, h)
            cell.font, cell.alignment = bold, Alignment(vertical="center", wrap_text=True)
            ws.column_dimensions[L(c)].width = w
        for (f, cols), tint in zip(groups.items(), TINTS):
            a, b = cols[0][0], cols[-1][0]
            ws.merge_cells(start_row=1, start_column=a, end_row=1, end_column=b)
            h = ws.cell(1, a, FIELD_LABELS.get(f, f))
            h.font = Font(name=F, size=9, bold=True)
            h.fill = PatternFill("solid", fgColor=tint)
            h.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            for col, v in cols:
                c = ws.cell(2, col, v)
                c.font, c.fill = Font(name=F, size=9), PatternFill("solid", fgColor=tint)
                c.alignment = Alignment(text_rotation=90, horizontal="center", vertical="bottom")
                ws.column_dimensions[L(col)].width = 4.2
        for i, (h, w) in enumerate(TAIL):
            col = tail[TAIL_KEYS[0]] + i
            ws.merge_cells(start_row=1, start_column=col, end_row=2, end_column=col)
            c = ws.cell(1, col, h)
            c.font, c.alignment = bold, Alignment(vertical="center", wrap_text=True)
            ws.column_dimensions[L(col)].width = w
        ws.row_dimensions[1].height = 28
        ws.row_dimensions[2].height = 165
        ws.freeze_panes = ws.cell(3, first_val)

        def rng(f, r):
            cols = groups[f]
            return f"{L(cols[0][0])}{r}:{L(cols[-1][0])}{r}"

        role_col = tail["role_of_practice"]
        for i, (code, url, title_) in enumerate(rows, 3):
            for c, v in enumerate([code, url, title_], 1):
                cell = ws.cell(i, c, v)
                cell.font, cell.fill = base, grey
                cell.alignment = Alignment(wrap_text=(c == 3), vertical="top")
            for c in range(len(FIXED), last):
                cell = ws.cell(i, c)
                cell.fill, cell.font, cell.border = fill_in, base, box
                cell.alignment = Alignment(horizontal="center" if c < role_col else "left",
                                           vertical="top", wrap_text=c >= role_col)
            checks = []
            for f in SINGLE_VALUE & set(groups):
                checks.append(f'IF(COUNTA({rng(f, i)})>1,"{FIELD_LABELS[f].split(" (")[0]}: one value only. ","")')
            if {"impact_types", "impact_evidence_level", "impact_scope_domain"} <= set(groups):
                checks.append(f'IF(AND(COUNTA({rng("impact_types", i)})=0,COUNTA({rng("impact_evidence_level", i)})'
                              f'+COUNTA({rng("impact_scope_domain", i)})>0),"Evidence/scope set without an impact type. ","")')
            checks.append(f'IF(AND(COUNTA({L(first_val)}{i}:{L(role_col - 1)}{i})>0,{L(role_col)}{i}=""),'
                          '"Role of practice missing. ","")')
            c = ws.cell(i, last, "=TRIM(" + "&".join(checks) + ")")
            c.font = Font(name=F, size=10, color="C00000")
            c.alignment = Alignment(wrap_text=True, vertical="top")
        if rows:
            end = 2 + len(rows)
            dv = DataValidation(type="list", formula1='"1"', allow_blank=True, showErrorMessage=True,
                                errorTitle="Use 1 or leave empty",
                                error="Put 1 if the value applies; leave the cell empty if not.")
            ws.add_data_validation(dv)
            dv.add(f"{L(first_val)}3:{L(role_col - 1)}{end}")
            dv2 = DataValidation(type="list", formula1=f"='Role of practice'!$A$2:$A${1 + len(roles)}",
                                 allow_blank=True)
            ws.add_data_validation(dv2)
            dv2.add(f"{L(role_col)}3:{L(role_col)}{end}")
            dv3 = DataValidation(type="whole", operator="between", formula1="1", formula2="240", allow_blank=True)
            ws.add_data_validation(dv3)
            dv3.add(f"D3:D{end}")
        if example:
            ws.row_dimensions[3].height = 75
            ws.cell(3, 4, EXAMPLE["minutes"])
            for f, cols in groups.items():
                for col, v in cols:
                    if v in EXAMPLE["values"].get(f, []):
                        ws.cell(3, col, 1)
            ws.cell(3, role_col, roles[min(EXAMPLE["role"], len(roles) - 1)][0])
            for k in TAIL_KEYS[1:]:
                ws.cell(3, tail[k], EXAMPLE[k])
        else:
            for i in range(3, 3 + len(rows)):
                ws.row_dimensions[i].height = 18
        return ws

    coding_sheet("Coding", works)
    coding_sheet("Example", [(EXAMPLE["code"], EXAMPLE["url"], EXAMPLE["title"])], example=True)

    ws = wb.create_sheet("Codebook")
    for c, (h, w) in enumerate(zip(CODEBOOK_HEADER, [22, 30, 60, 40, 30, 30, 16]), 1):
        cell = ws.cell(1, c, h)
        cell.font, cell.fill = bold, PatternFill("solid", fgColor="D9D9D9")
        ws.column_dimensions[L(c)].width = w
    defs = (codebook or {}).get("definitions") or {}
    r = 2
    for f, vs in values_by_field.items():
        label = FIELD_LABELS.get(f, f)
        for j, v in enumerate(vs):
            ws.cell(r, 1, label).font = base
            ws.cell(r, 2, v).font = base
            if j == 0:
                p = ws.cell(r, 3, prompts.get(f, ""))
                p.font, p.alignment = Font(name=F, size=9), Alignment(wrap_text=True, vertical="top")
            for k, text in enumerate(defs.get((label, v), ["", "", "", ""]), 4):
                cell = ws.cell(r, k, text or None)
                cell.font, cell.border = base, box
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                if not codebook:
                    cell.fill = fill_in
            r += 1
    ws.freeze_panes = "C2"

    ws = wb.create_sheet("Role of practice")
    ws.cell(1, 1, "Value").font = bold
    ws.cell(1, 2, "Meaning" + ("" if codebook else " (draft)")).font = bold
    for i, (v, d) in enumerate(roles, 2):
        ws.cell(i, 1, v).font = base
        ws.cell(i, 2, d).font = base
    ws.column_dimensions["A"].width = 38
    ws.column_dimensions["B"].width = 90

    for s in wb.worksheets:
        s.sheet_view.zoomScale = 110
    wb.active = 1
    path = Path(path)
    if path.exists():
        sys.exit(f"{path} exists: a coding workbook is never overwritten")
    wb.save(path)


def read_workbook(path, values_by_field):
    """Returns [{code, minutes, labels: {(field, value): bool}, role_of_practice,
    rationale, …}] for every row with a code, checking the header first."""
    wb = _xl().load_workbook(path, data_only=True)
    ws = wb["Coding"]
    groups, tail, _ = layout(values_by_field)
    for f, cols in groups.items():
        for col, v in cols:
            if ws.cell(2, col).value != v:
                sys.exit(f"{path}: column {col} should be '{v}' ({f}); the columns have been changed")
    out = []
    for r in range(3, ws.max_row + 1):
        code = ws.cell(r, 1).value
        if not code:
            continue
        rec = {"code": str(code), "minutes": ws.cell(r, 4).value,
               "labels": {(f, v): str(ws.cell(r, col).value or "").strip() not in ("", "0")
                          for f, cols in groups.items() for col, v in cols}}
        for k in TAIL_KEYS:
            val = ws.cell(r, tail[k]).value
            rec[k] = "" if val is None else str(val).strip()
        out.append(rec)
    return out
