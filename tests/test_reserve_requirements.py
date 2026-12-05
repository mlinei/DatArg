import csv
from decimal import Decimal
from pathlib import Path

import pytest

from argentina_economic_data.inflation import Artifact, PipelineError
from argentina_economic_data.reserve_requirements import SERIES, extract, promote, run


def _artifact(tmp_path: Path, lines: list[str]) -> Artifact:
    path = tmp_path / "din1_ser.txt"
    path.write_text("\n".join(lines) + "\n", encoding="latin-1")
    return Artifact("test", "https://example.test/din1_ser.txt", path, "hash", path.stat().st_size, "now")


def test_extracts_panel_and_removes_only_trailing_all_zero_period(tmp_path: Path):
    lines = [
        f"{code};30/04/2026;{value}"
        for code, value in (("1554", "30.05"), ("1555", "34.42"), ("1556", "20.97"))
    ] + [f"{code};31/05/2026;0" for code in SERIES] + ["9999;31/05/2026;123"]
    records = extract(_artifact(tmp_path, lines))
    assert len(records) == 3
    assert {row["period"] for row in records} == {"2026-04"}
    assert {row["series_id"] for row in records} == {value[0] for value in SERIES.values()}
    assert Decimal(next(row["value"] for row in records if row["series_id"].endswith("_total"))) == Decimal("30.050000")


def test_keeps_genuine_zero_component_when_other_series_are_nonzero(tmp_path: Path):
    lines = [
        "1554;30/04/1985;12.5",
        "1555;30/04/1985;15",
        "1556;30/04/1985;0",
    ]
    records = extract(_artifact(tmp_path, lines))
    assert len(records) == 3
    assert next(row["value"] for row in records if row["series_id"].endswith("_fx")) == "0.000000"


def test_rejects_incomplete_panel(tmp_path: Path):
    artifact = _artifact(tmp_path, [
        "1554;30/04/2026;30.05",
        "1555;30/04/2026;34.42",
        "1556;31/03/2026;20.97",
    ])
    with pytest.raises(PipelineError, match="panel"):
        extract(artifact)


def test_run_retains_published_month_when_source_reports_provisional_zeros(tmp_path: Path):
    dates = [
        f"28/{month:02d}/{year}"
        for year in range(1985, 2026)
        for month in range(1, 13)
        if (year, month) >= (1985, 4)
    ]
    source = _artifact(tmp_path, [f"{code};{date};20" for code in SERIES for date in dates])
    initial = promote(extract(source), tmp_path, "initial")
    target = tmp_path / "data" / "processed" / "reserve_requirements.csv"

    def read_rows():
        with target.open(newline="", encoding="utf-8") as handle:
            return {(row["series_id"], row["period"]): row for row in csv.DictReader(handle)}

    old = read_rows()
    revised_lines = [
        f"{code};{date};{0 if date == dates[-1] else 21}"
        for code in SERIES for date in dates
    ]
    revised_lines += [f"{code};31/01/2026;0" for code in SERIES]
    report = run(tmp_path, _artifact(tmp_path, revised_lines).path)
    current = read_rows()
    assert report["retained_provisional_periods"] == ["2025-12"]
    assert report["max_period"] == initial["max_period"] == "2025-12"
    assert current.keys() == old.keys()
    assert report["modified"] == len(old) - len(SERIES)
    assert all(current[key] == old[key] for key in old if key[1] == "2025-12")

    missing_lines = [line for line in revised_lines if dates[-1] not in line]
    provisional_periods: set[str] = set()
    missing_rows = extract(_artifact(tmp_path, missing_lines), provisional_periods=provisional_periods)
    with pytest.raises(PipelineError, match="eliminó observaciones"):
        promote(missing_rows, tmp_path, "missing", provisional_periods=provisional_periods)
    assert read_rows() == current
