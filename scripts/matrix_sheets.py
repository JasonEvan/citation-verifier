"""CSV and optional Excel exports for the citation matrix."""

import csv
import importlib
import re
from pathlib import Path
from urllib.parse import quote

from citation_matrix import evidence_text


_COLUMNS = (
    ("number", "Number"),
    ("occurrence_id", "Occurrence ID"),
    ("claim_id", "Claim ID"),
    ("reference_id", "Reference ID"),
    ("citation", "Citation"),
    ("sentence", "Sentence"),
    ("location", "Location"),
    ("scope", "Scope"),
    ("atomic", "Atomic claim"),
    ("bibliography", "Bibliography"),
    ("doi", "DOI"),
    ("status", "Status"),
    ("verdict", "Verdict"),
    ("human_review", "Human review"),
    ("processing", "Processing"),
    ("explanation", "Explanation"),
    ("revision", "Revision"),
    ("evidence", "Evidence"),
)

_STATUS_COLORS = {
    "VALID": "C6EFCE",
    "PARTIALLY VALID": "FFEB9C",
    "OVERGENERALIZED": "FCE4D6",
    "INVALID": "FFC7CE",
    "UNVERIFIABLE": "D9E1F2",
    "AMBIGUOUS": "E4DFEC",
    "NOT AUDITED": "E7E6E6",
}
_DOI = re.compile(r"10\.\d{4,9}/\S+\Z", re.IGNORECASE)


def _text(value):
    """Preserve XML-invalid characters visibly and neutralize spreadsheet formulas."""
    text = str(value)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]",
                  lambda match: f"\\u{ord(match[0]):04x}", text)
    # Excel and other spreadsheet applications may ignore leading whitespace or
    # control characters before interpreting a formula. Prefix the whole value.
    if re.match(r"^[\s\ufeff\u200b]*[=+@\-]", text) or text.startswith(("\t", "\r", "\n")):
        text = "'" + text
    return text


def _values(row):
    values = []
    for key, _ in _COLUMNS:
        value = row[key]
        if key == "evidence":
            value = "\n".join(f"{i}. {evidence_text(anchor)}" for i, anchor in enumerate(value, 1))
        elif key == "status" and value == "VALID" and row["human_review"]:
            value = "VALID (HUMAN REVIEW)"
        if value is None:
            value = ""
        elif isinstance(value, str):
            value = _text(value)
        values.append(value)
    return values


def _doi_url(value):
    if not isinstance(value, str) or not _DOI.fullmatch(value):
        return None
    # Percent-encode URL metacharacters, keeping only the DOI path separator.
    return "https://doi.org/" + quote(value, safe="/")


def write_sheets(folder: Path, rows: list[dict]) -> dict:
    """Write a UTF-8 CSV and, when openpyxl is installed, an Excel workbook."""
    csv_path = folder / "citation-matrix.csv"
    result = {"csv": str(csv_path)}
    try:
        openpyxl = importlib.import_module("openpyxl")
    except ModuleNotFoundError as exc:
        if exc.name != "openpyxl":
            raise
        openpyxl = None

    headers = [header for _, header in _COLUMNS]
    if openpyxl:
        from openpyxl.formatting.rule import CellIsRule
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter

        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.title = "Citation matrix"
        sheet.append(headers)
        sheet.freeze_panes = "A2"
        wrap = Alignment(wrap_text=True, vertical="top")
        link = Font(color="0563C1", underline="single")
        fills = {key: PatternFill("solid", fgColor=color) for key, color in _STATUS_COLORS.items()}
        for cell in sheet[1]:
            cell.font = Font(bold=True)
            cell.alignment = wrap

    with csv_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(headers)
        for index, row in enumerate(rows, 2):
            values = _values(row)
            writer.writerow(values)
            if not openpyxl or "xlsx_warning" in result:
                continue
            if index > 1048576 or any(isinstance(v, str) and len(v) > 32767 for v in values):
                result["xlsx_warning"] = "Excel limit exceeded (1048576 rows or 32767 characters per cell); use CSV."
                continue
            sheet.append(values)
            for column in range(1, len(headers) + 1):
                cell = sheet.cell(index, column)
                cell.alignment = wrap
                if cell.data_type == "e":
                    cell.data_type = "s"  # Literal error-like text, e.g. #N/A
            doi_url = _doi_url(row["doi"])
            if doi_url:
                cell = sheet.cell(index, 11)
                cell.hyperlink = doi_url
                cell.font = link
    if not openpyxl or "xlsx_warning" in result:
        return result
    sheet.auto_filter.ref = sheet.dimensions
    if rows:
        for label, fill in fills.items():
            sheet.conditional_formatting.add(f"L2:L{len(rows) + 1}",
                                             CellIsRule(operator="equal", formula=[f'"{label}"'], fill=fill))
        sheet.conditional_formatting.add(f"L2:L{len(rows) + 1}", CellIsRule(
            operator="equal", formula=['"VALID (HUMAN REVIEW)"'], fill=fills["PARTIALLY VALID"]))
    for index, (key, _) in enumerate(_COLUMNS, 1):
        sheet.column_dimensions[get_column_letter(index)].width = (
            50 if key in {"sentence", "bibliography", "explanation", "revision", "evidence"}
            else 22
        )
    xlsx_path = folder / "citation-matrix.xlsx"
    workbook.save(xlsx_path)
    result["xlsx"] = str(xlsx_path)
    return result
