"""Excel export: a read-only copy of the store for people who like a spreadsheet.

SQLite stays the source of truth; nothing is read back from the file. Shortlist and status
changes happen in the UI or the CLI. Text from job pages is written as plain text, never as a
formula, so a posting cannot plant "=HYPERLINK(...)" or similar in your spreadsheet.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from opportunity_crew.models.config import SearchProfile
from opportunity_crew.services import views
from opportunity_crew.services.store import Store

MAX_WIDTH = 60
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _sheet(wb: Workbook, title: str, rows: list[views.Row], columns: list[str]) -> None:
    ws = wb.create_sheet(title)
    ws.append(columns)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for row in rows:
        ws.append([row.get(c) for c in columns])
    for col in ws.iter_cols(min_row=2):
        for cell in col:
            if isinstance(cell.value, str) and cell.value.startswith(_FORMULA_START):
                cell.data_type = "s"  # text, not a formula
    for i, name in enumerate(columns, start=1):
        longest = max([len(name), *(len(str(r.get(name) or "")) for r in rows)])
        ws.column_dimensions[get_column_letter(i)].width = min(longest + 2, MAX_WIDTH)
    ws.freeze_panes = "A2"
    if rows:
        ws.auto_filter.ref = ws.dimensions


def export_workbook(store: Store, path: Path, profile: SearchProfile | None = None) -> Path:
    """Write the workbook atomically: a half-written file never replaces a good one."""
    wb = Workbook()
    about = wb.active
    about.title = "About"
    about.append(["Opportunity Crew export (read only)"])
    about["A1"].font = Font(bold=True)
    about.append([f"Generated {datetime.now(UTC).isoformat(timespec='minutes')}"])
    about.append([f"From {store.path}"])
    about.append(["Edits here are not read back. Shortlist and update status in the app."])
    about.column_dimensions["A"].width = 80

    postings = views.posting_rows(store, profile)
    _sheet(wb, "Opportunities", postings, list(postings[0]) if postings else ["id", "status"])
    recruiters = views.recruiter_rows(store)
    _sheet(wb, "Recruiters", recruiters, list(recruiters[0]) if recruiters else ["id", "status"])
    packages = views.package_rows(store)
    _sheet(wb, "Documents", packages, list(packages[0]) if packages else ["posting_id", "cv"])
    runs = views.run_rows(store)
    _sheet(wb, "Run log", runs, list(runs[0]) if runs else ["run_id", "started"])

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.part")
    wb.save(tmp)
    os.replace(tmp, path)
    return path
