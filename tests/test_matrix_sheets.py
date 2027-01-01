import csv
import importlib.util
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import matrix_sheets


def row(**overrides):
    values = {
        "number": 1, "occurrence_id": "o1", "claim_id": "c1",
        "reference_id": "r1", "citation": "[1]", "sentence": "A claim.",
        "location": "p. 1", "scope": "sentence", "atomic": "Claim",
        "bibliography": "Source", "doi": "10.1234/example", "status": "VALID",
        "verdict": "SUPPORTED", "human_review": False, "processing": "FINAL",
        "explanation": "Explanation", "revision": None, "evidence": [],
    }
    values.update(overrides)
    return values


def csv_rows(path):
    with open(path, encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def test_csv_injection_and_evidence(tmp_path):
    anchor = dict(quote="sample", passage_id=2, paragraph=1, character_offset=9)
    result = matrix_sheets.write_sheets(tmp_path, [row(
        citation=" \t=1+1", sentence="\r+cmd", atomic="@evil", bibliography="-1+2",
        explanation="control\x01end", evidence=[dict(anchor, relation="supports", pdf_page_index=3),
                                                dict(anchor, relation="contradicts", pdf_page_index=5)],
        human_review=True,
    )])
    record = csv_rows(result["csv"])[0]
    assert record["Citation"] == "' \t=1+1"
    assert record["Sentence"] == "'\r+cmd"
    assert record["Atomic claim"] == "'@evil"
    assert record["Bibliography"] == "'-1+2"
    assert record["Explanation"] == r"control\u0001end"
    assert '1. supports: “sample”\nPDF index 3' in record["Evidence"]
    assert '2. contradicts: “sample”\nPDF index 5' in record["Evidence"]
    assert record["Status"] == "VALID (HUMAN REVIEW)"
    assert record["Verdict"] == "SUPPORTED"


def test_optional_dependency_absent(tmp_path, monkeypatch):
    def missing(name):
        raise ModuleNotFoundError("no openpyxl", name="openpyxl")

    monkeypatch.setattr(matrix_sheets.importlib, "import_module", missing)
    paths = matrix_sheets.write_sheets(tmp_path, [row()])
    assert set(paths) == {"csv"}
    assert csv_rows(paths["csv"])[0]["Citation"] == "[1]"


@pytest.mark.skipif(importlib.util.find_spec("openpyxl") is None, reason="optional dependency")
def test_excel_roundtrip_and_safe_links(tmp_path):
    from openpyxl import load_workbook

    statuses = ["VALID", "PARTIALLY VALID", "OVERGENERALIZED", "INVALID", "UNVERIFIABLE", "AMBIGUOUS", "NOT AUDITED"]
    verdicts = ["SUPPORTED", "PARTIALLY_SUPPORTED", "OVERGENERALIZED", "CONTRADICTED", "UNVERIFIABLE", "AMBIGUOUS", None]
    rows = [row(number=i, status=status, verdict=verdicts[i-1], citation=" \t=1+1")
            for i, status in enumerate(statuses, 1)]
    rows[1]["doi"] = "https://evil.example/10.1234/test"
    rows[2]["doi"] = "10.1234/a#b?c"
    rows[3]["sentence"] = "bad\x00text"
    rows[4]["human_review"] = True
    paths = matrix_sheets.write_sheets(tmp_path, rows)
    records = csv_rows(paths["csv"])
    assert [r["Status"] for r in records] == statuses
    book = load_workbook(paths["xlsx"])
    sheet = book.active
    assert sheet.freeze_panes == "A2"
    assert sheet.auto_filter.ref == "A1:R8"
    for index, status in enumerate(statuses, 2):
        assert sheet.cell(index, 12).value == status
        assert sheet.cell(index, 13).value == verdicts[index - 2]
        assert records[index - 2]["Verdict"] == (verdicts[index - 2] or "")
        assert sheet.cell(index, 5).value == "' \t=1+1"
        assert sheet.cell(index, 5).data_type == "s"
    rules = sheet.conditional_formatting["L2:L8"]
    colors = {rule.formula[0].strip('"'): rule.dxf.fill.fgColor.rgb[-6:] for rule in rules}
    assert colors["VALID"] != colors["INVALID"] and colors["VALID (HUMAN REVIEW)"] != colors["VALID"]
    assert sheet["K2"].hyperlink.target == "https://doi.org/10.1234/example"
    assert sheet["K3"].hyperlink is None
    assert sheet["K4"].hyperlink.target == "https://doi.org/10.1234/a%23b%3Fc"
    assert sheet["F5"].value == r"bad\u0000text"


@pytest.mark.skipif(importlib.util.find_spec("openpyxl") is None, reason="optional dependency")
def test_excel_does_not_silently_truncate(tmp_path):
    result = matrix_sheets.write_sheets(tmp_path, [row(sentence="a" * 32768)])
    assert "xlsx" not in result and "32767" in result["xlsx_warning"]
    assert len(csv_rows(tmp_path / "citation-matrix.csv")[0]["Sentence"]) == 32768
