"""Build public/data/timetables.js from the CO timetable spreadsheets.

Usage (from the repository root):
    python scripts/build_timetables.py

Each workbook becomes one term. Every semester sheet becomes a semester with
its course list; the "Department Electives" sheet becomes the term's elective
list. Slot strings are turned into grid placements that time_tables.html
renders onto the IITH slot grid.

To add a new term, append an entry to TERMS below and re-run the script.
"""

import json
import re
from pathlib import Path

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "public" / "data" / "timetables.js"
# Downloadable workbooks, written from the cleaned data (with the fixes and
# overrides below applied), so they always match what the site shows.
DOWNLOADS = ROOT / "public" / "assets" / "files" / "timetables"

TERMS = [
    {
        "id": "2026-jul",
        "label": "July – November 2026",
        "short": "Jul–Nov 2026",
        "file": "CO_Timetable_JulyNov2026.xlsx",
        "calendar": "./assets/files/IITH-Academic-Calendar-Jul-Nov-2026.pdf",
        # (month, day) window in which this term is the default selection
        "startMonth": 6,
        "endMonth": 10,
    },
    {
        "id": "2027-jan",
        "label": "January – April 2027",
        "short": "Jan–Apr 2027",
        "file": "CO_Timetable_JanApril2027.xlsx",
        "calendar": None,
        "startMonth": 11,
        "endMonth": 5,
    },
]

# Spelling fixes applied to names coming from the sheets.
FIXES = {
    "Enggineering": "Engineering",
    "Hypersoinc": "Hypersonic",
    "Maunednra": "Maunendra",
    "Enterprenuership": "Entrepreneurship",
    "Parrallel": "Parallel",
    "Ghasias": "Ghaisas",
    "Kishalaya Mitra": "Kishalay Mitra",
    "Semiconductors Materials": "Semiconductor Materials",
    "Intro to Hardware": "Introduction to Hardware",
    "Introduction to Engg. Materials": "Introduction to Engineering Materials",
    "Introduction to parallel scientific computing": "Introduction to Parallel Scientific Computing",
    "Mesoscale modeling": "Mesoscale Modeling",
    "Operating Systems - 2 lab": "Operating Systems II Lab",
    "Operating Systems - 2": "Operating Systems II",
    "Introduction to Programming Theory": "Introduction to Programming (Theory)",
    "Introduction to Programming Lab": "Introduction to Programming (Lab)",
    "Methods - I": "Methods I",
    "Methods - II": "Methods II",
    "Techniques - I": "Techniques I",
    "LA/CA elective": "LA/CA Elective",
    "Saswata & Anuj": "Saswata Bhattacharya, Anuj Goyal",
    "Saswata Bhattacharya and Anuj Goyal": "Saswata Bhattacharya, Anuj Goyal",
}


# Slot changes not yet reflected in the spreadsheets, keyed by
# (spreadsheet, course code, cleaned course name).
SLOT_OVERRIDES = {
    ("CO_Timetable_JanApril2027.xlsx", "CS3523", "Operating Systems II Lab"): "Wed 16:00-19:00",
}

# Courses not yet in the spreadsheets, keyed by (spreadsheet, semester number,
# code of the row they follow). Values use the sheet's column names.
MS4481_LAB = {
    "course code": "MS4481",
    "name": "Materials Data Science and AI Lab",
    "credits": 1,
    "slot": "Fri 17:30-20:30",
    "segment": 46,
    # Runs only in part of the semester, so the timetable shows the
    # segments in bold.
    "emphasise_seg": True,
}
EXTRA_ROWS = {
    ("CO_Timetable_JanApril2027.xlsx", 4, "MS4480"): [MS4481_LAB],
    ("CO_Timetable_JanApril2027.xlsx", 6, "MS4480"): [MS4481_LAB],
}

# Afternoon lab block used by "X (Wed 2.30 - 5.30)" and "AN<n>" slots.
AN_BLOCK = ("14:30", "17:25")


def clean(value):
    if value is None:
        return ""
    text = str(value).strip()
    text = re.sub(r"\s+", " ", text)
    for wrong, right in FIXES.items():
        text = text.replace(wrong, right)
    return text


def credits_of(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value) if float(value).is_integer() else float(value)
    text = clean(value)
    match = re.match(r"^(\d+(?:\.\d+)?)\s*(.*)$", text)
    if not match:
        return text
    number = float(match.group(1))
    number = int(number) if number.is_integer() else number
    rest = match.group(2).strip()
    return number if not rest else {"value": number, "note": rest.strip("() ")}


def segment_of(value):
    if value is None or value == "":
        return ""
    if isinstance(value, float):
        value = int(value)
    return str(value).strip()


def placements(slot, segment):
    """Turn a sheet's slot text into grid placements."""
    slot = clean(slot)
    if not slot:
        return []
    timed = re.fullmatch(r"(Mon|Tue|Wed|Thu|Fri) (\d{2}:\d{2})-(\d{2}:\d{2})", slot)
    if timed:
        day, start, end = timed.groups()
        return [{"day": day, "from": start, "to": end, "seg": segment}]
    if "Wed" in slot or slot.upper().startswith("X"):
        return [{"day": "Wed", "from": AN_BLOCK[0], "to": AN_BLOCK[1], "seg": segment}]
    an_match = re.fullmatch(r"AN(\d)", slot.upper())
    if an_match:
        day = ["Mon", "Tue", "Wed", "Thu", "Fri"][int(an_match.group(1)) - 1]
        return [{"day": day, "from": AN_BLOCK[0], "to": AN_BLOCK[1], "seg": segment}]
    multi = re.findall(r"([A-GP-SW-Z])\s*\((\d+)\)", slot)
    if multi:
        return [{"slot": letter, "seg": seg} for letter, seg in multi]
    if re.fullmatch(r"[A-GP-SW-Z]", slot):
        return [{"slot": slot, "seg": segment or "16"}]
    return []


def header_index(row):
    return {clean(v).lower(): i for i, v in enumerate(row) if v is not None}


def read_semester(ws, source):
    match = re.search(r"Sem\s*(\d)", ws.title)
    batch = re.search(r"Batch\s*(\d+)", ws.title)
    sem = {
        "id": f"sem{match.group(1)}",
        "number": int(match.group(1)),
        "batch": f"20{batch.group(1)}" if batch else "",
        "courses": [],
        "basket": None,
    }
    cols = None
    target = sem["courses"]
    for row in ws.iter_rows(values_only=True):
        if not any(v is not None and str(v).strip() for v in row):
            continue
        first = clean(row[0])
        if first.lower() == "course code":
            cols = header_index(row)
            continue
        if row[1] is None and "basket" in first.lower():
            title, _, note = first.partition("(")
            sem["basket"] = {
                "title": title.strip(),
                "note": note.rstrip(")").strip(),
                "courses": [],
            }
            target = sem["basket"]["courses"]
            continue
        if cols is None:
            continue

        def get(name):
            i = cols.get(name)
            return row[i] if i is not None and i < len(row) else None

        slot = get("slot")
        seg = segment_of(get("segment"))
        slot = SLOT_OVERRIDES.get((source, clean(get("course code")), clean(get("name"))), slot)
        course = {
            "code": clean(get("course code")),
            "name": clean(get("name")),
            "credits": credits_of(get("credits")),
            "slot": clean(slot),
            "seg": seg,
            "room": clean(get("classroom")),
            "instructor": clean(get("instructor")),
            "place": placements(slot, seg),
        }
        # Rows such as "CO xxxx", "LAxxxx", "FE" or a blank code are credit
        # placeholders for a basket, not real courses.
        if not course["code"] or "xxxx" in course["code"].lower() or course["code"] in {"CO", "FE", "LA"}:
            course["code"] = ""
            course["placeholder"] = True
        if get("semester"):
            course["term"] = clean(get("semester"))
        # A lab row listed under the same code as its theory row is one course;
        # its credits are already counted on the theory row.
        if target and course["code"] and target[-1]["code"] == course["code"]:
            course["credits"] = 0
            course["partOf"] = course["code"]
        target.append(course)
        for extra in EXTRA_ROWS.get((source, sem["number"], course["code"]), []):
            seg = segment_of(extra.get("segment"))
            course = {
                "code": clean(extra.get("course code")),
                "name": clean(extra.get("name")),
                "credits": credits_of(extra.get("credits")),
                "slot": clean(extra.get("slot")),
                "seg": seg,
                "room": clean(extra.get("classroom")),
                "instructor": clean(extra.get("instructor")),
                "place": placements(extra.get("slot"), seg),
            }
            if extra.get("emphasise_seg"):
                course["emphasiseSeg"] = True
            target.append(course)
    return sem


def read_electives(ws):
    groups = [{"title": "Department Electives", "courses": []}]
    cols = None
    for row in ws.iter_rows(values_only=True):
        if not any(v is not None and str(v).strip() for v in row):
            continue
        first = clean(row[0])
        if first.lower() == "course code":
            cols = header_index(row)
            continue
        if row[1] is None:
            groups.append({"title": first, "courses": []})
            continue

        def get(name):
            i = cols.get(name)
            return row[i] if i is not None and i < len(row) else None

        name = clean(get("name"))
        prereq = ""
        m = re.search(r"\((?:Pre-?requisite:?)\s*([^)]*)\)", name, re.I)
        if m:
            prereq = m.group(1).strip()
            name = name[: m.start()].strip()
        course = {
            "code": clean(get("course code")),
            "name": name,
            "credits": credits_of(get("credits")),
            "slot": clean(get("slot")),
            "instructor": clean(get("instructor")),
        }
        if prereq:
            course["prereq"] = prereq
        kind = clean(get("type"))
        if kind:
            course["type"] = "hpc" if "hpc" in kind.lower() else "de"
        groups[-1]["courses"].append(course)
    return [g for g in groups if g["courses"]]


DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri"]
GRID = [
    {"time": "09:00", "end": "09:55", "Mon": "A", "Tue": "D", "Wed": "B", "Thu": "C", "Fri": "E"},
    {"time": "10:00", "end": "10:55", "Mon": "B", "Tue": "E", "Wed": "C", "Thu": "A", "Fri": "F"},
    {"time": "11:00", "end": "11:55", "Mon": "C", "Tue": "F", "Wed": "A", "Thu": "B", "Fri": "D"},
    {"time": "12:00", "end": "12:55", "Mon": "D", "Tue": "G", "Wed": "G", "Thu": "E", "Fri": "G"},
    {"time": "12:55", "end": "14:30", "lunch": True},
    {"time": "14:30", "end": "15:55", "Mon": "P", "Tue": "R", "Wed": "F", "Thu": "Q", "Fri": "S"},
    {"time": "16:00", "end": "17:25", "Mon": "Q", "Tue": "S", "Wed": "", "Thu": "P", "Fri": "R"},
    {"time": "17:30", "end": "19:00", "Mon": "W", "Tue": "Y", "Wed": "", "Thu": "W", "Fri": "Y"},
    {"time": "19:00", "end": "20:30", "Mon": "X", "Tue": "Z", "Wed": "", "Thu": "X", "Fri": "Z"},
]


# ── Excel export ─────────────────────────────────────────────────────────

def to_min(t):
    h, m = t.split(":")
    return int(h) * 60 + int(m)


def seg_label(seg):
    s = str(seg or "16")
    a, b = (s[0], s[1]) if len(s) == 2 else ("1", "6")
    return a if a == b else f"{a}–{b}"


def credit_cell(c):
    if c.get("partOf"):
        return "incl. above"
    cr = c.get("credits")
    if isinstance(cr, dict):
        return f"{cr['value']} ({cr['note']})"
    return cr if cr is not None else ""


def credit_value(c):
    if c.get("partOf"):
        return 0
    cr = c.get("credits")
    if isinstance(cr, (int, float)):
        return cr
    if isinstance(cr, dict):
        return cr["value"]
    return 0


def grid_cells(sem):
    """Map (row index, day) to the lines shown in that cell of the week grid."""
    courses = list(sem["courses"])
    if sem.get("basket"):
        courses += [{**c, "optional": True} for c in sem["basket"]["courses"]]
    cells, blocks = {}, []
    for c in courses:
        for p in c.get("place", []):
            text = f"{c['code']} {c['name']} (Seg {seg_label(p.get('seg'))})"
            if c.get("room"):
                text += f", {c['room']}"
            if c.get("optional"):
                text += " [basket option]"
            if "day" in p:
                rows = [i for i, r in enumerate(GRID) if not r.get("lunch")
                        and to_min(r["time"]) >= to_min(p["from"]) - 5
                        and to_min(r["end"]) <= to_min(p["to"]) + 5]
                blocks.append((p["day"], rows, f"Lab {p['from']}–{p['to']}: {text}"))
                continue
            for i, r in enumerate(GRID):
                for day in DAYS:
                    if r.get(day) == p["slot"]:
                        cells.setdefault((i, day), []).append(text)
    return cells, blocks


THIN = Side(style="thin", color="CFD5DE")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEAD_FILL = PatternFill("solid", fgColor="0A1628")
SUB_FILL = PatternFill("solid", fgColor="E9EEF4")
CHIP_FILL = PatternFill("solid", fgColor="FDE7D9")
LAB_FILL = PatternFill("solid", fgColor="E6F0F8")
WRAP = Alignment(wrap_text=True, vertical="top")
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)


def head_row(ws, row, values):
    for col, v in enumerate(values, 1):
        cell = ws.cell(row=row, column=col, value=v)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = HEAD_FILL
        cell.alignment = CENTER
        cell.border = BOX


def write_semester_sheet(wb, term, sem):
    ws = wb.create_sheet(f"Sem {sem['number']} (Batch {sem['batch']})"[:31])
    ws.sheet_view.showGridLines = False
    ws["A1"] = f"Semester {sem['number']}, Batch {sem['batch']}"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = f"Computational Engineering, IIT Hyderabad · {term['label']}"
    ws["A2"].font = Font(color="5D6B82")

    # Week grid.
    top = 4
    head_row(ws, top, ["Time"] + DAYS)
    cells, blocks = grid_cells(sem)
    # Labs sharing a day and time (e.g. two labs in different segments) go in
    # one block; a block is merged over its rows when no slot course is there.
    grouped = {}
    for day, rows, text in blocks:
        if rows:
            grouped.setdefault((day, tuple(rows)), []).append(text)
    merged = set()
    for (day, rows), texts in grouped.items():
        free = all(not cells.get((i, day)) and (i, day) not in merged for i in rows)
        if free and len(rows) > 1:
            col = DAYS.index(day) + 2
            r0, r1 = top + 1 + rows[0], top + 1 + rows[-1]
            ws.merge_cells(start_row=r0, start_column=col, end_row=r1, end_column=col)
            merged.update((i, day) for i in rows[1:])
            cells[(rows[0], day)] = texts
            cells[(rows[0], day, "lab")] = True
        else:
            for i in rows:
                if (i, day) in merged:
                    continue
                cells.setdefault((i, day), []).extend(texts)
                cells[(i, day, "lab")] = True
    for i, r in enumerate(GRID):
        row = top + 1 + i
        t = ws.cell(row=row, column=1, value=f"{r['time']}–{r['end']}")
        t.font = Font(bold=True)
        t.alignment = CENTER
        t.fill = SUB_FILL
        t.border = BOX
        if r.get("lunch"):
            ws.merge_cells(start_row=row, start_column=2, end_row=row, end_column=1 + len(DAYS))
            c = ws.cell(row=row, column=2, value="Lunch break")
            c.alignment = CENTER
            c.font = Font(italic=True, color="8A96A8")
            for col in range(2, 2 + len(DAYS)):
                ws.cell(row=row, column=col).border = BOX
            ws.row_dimensions[row].height = 20
            continue
        lines_max = 1
        for d, day in enumerate(DAYS):
            col = d + 2
            c = ws.cell(row=row, column=col)
            c.border = BOX
            if (i, day) in merged:
                continue
            lines = cells.get((i, day), [])
            letter = r.get(day, "")
            if lines:
                c.value = "\n".join(lines)
                c.fill = LAB_FILL if cells.get((i, day, "lab")) else CHIP_FILL
                c.alignment = WRAP
                lines_max = max(lines_max, sum(1 + len(x) // 34 for x in lines))
            elif letter and (i, day) not in merged:
                c.value = f"Slot {letter}"
                c.font = Font(color="B6C1D2", size=9)
                c.alignment = CENTER
        ws.row_dimensions[row].height = max(32, 15 * lines_max + 4)

    # Course list.
    row = top + len(GRID) + 3
    ws.cell(row=row, column=1, value="Courses this semester").font = Font(bold=True, size=12)
    row += 1
    cols = ["Code", "Course", "Slot", "Segments", "Room", "Instructor", "Credits"]
    head_row(ws, row, cols)

    def course_rows(courses):
        nonlocal row
        for c in courses:
            row += 1
            vals = [c.get("code") or "—", c.get("name"), c.get("slot") or "—",
                    seg_label(c["seg"]) if c.get("seg") else "—",
                    c.get("room") or "—", c.get("instructor") or "—", credit_cell(c)]
            for col, v in enumerate(vals, 1):
                cell = ws.cell(row=row, column=col, value=v)
                cell.alignment = WRAP
                cell.border = BOX

    course_rows(sem["courses"])
    row += 1
    ws.cell(row=row, column=1, value="Total credits").font = Font(bold=True)
    total = ws.cell(row=row, column=7, value=sum(credit_value(c) for c in sem["courses"]))
    total.font = Font(bold=True)
    for col in range(1, 8):
        ws.cell(row=row, column=col).fill = SUB_FILL
        ws.cell(row=row, column=col).border = BOX

    if sem.get("basket"):
        b = sem["basket"]
        row += 2
        ws.cell(row=row, column=1, value=f"{b['title']}: {b['note']}").font = Font(bold=True)
        row += 1
        head_row(ws, row, cols)
        course_rows(b["courses"])

    widths = [15, 36, 32, 32, 32, 32, 12]
    for col, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(col)].width = w
    ws.freeze_panes = ws.cell(row=top + 1, column=2)
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.sheet_properties.pageSetUpPr.fitToPage = True


def write_workbook(term, sem, path):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    write_semester_sheet(wb, term, sem)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def download_name(term, sem):
    """e.g. CO_Timetable_Sem4_Batch2025_JanApr2027.xlsx"""
    when = re.sub(r"[^A-Za-z0-9]", "", term["short"])
    return f"CO_Timetable_Sem{sem['number']}_Batch{sem['batch']}_{when}.xlsx"


def build():
    terms = []
    for term in TERMS:
        wb = openpyxl.load_workbook(ROOT / term["file"], data_only=True)
        semesters, electives = [], []
        for ws in wb.worksheets:
            if re.search(r"Sem\s*\d", ws.title):
                semesters.append(read_semester(ws, term["file"]))
            elif "elective" in ws.title.lower():
                electives = read_electives(ws)
        semesters.sort(key=lambda s: s["number"])
        out = {k: v for k, v in term.items() if k != "file"}
        out["source"] = term["file"]
        for sem in semesters:
            download = DOWNLOADS / download_name(term, sem)
            write_workbook(term, sem, download)
            sem["download"] = "./" + download.relative_to(ROOT / "public").as_posix()
            print(f"Wrote {download.relative_to(ROOT)}")
        out["semesters"] = semesters
        out["electives"] = electives
        terms.append(out)

    data = {
        "days": DAYS,
        "grid": GRID,
        "terms": terms,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(data, indent=2, ensure_ascii=False)
    OUT.write_text(
        "// Generated by scripts/build_timetables.py from the CO timetable spreadsheets.\n"
        "// Do not edit by hand; edit the spreadsheets and re-run the script.\n"
        f"window.TIMETABLES = {body};\n",
        encoding="utf-8",
    )
    print(f"Wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    build()
