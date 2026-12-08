import csv
from pathlib import Path

import pytest

from fii_engine.quarterly_ownership_comparison import compare_snapshots


FIELDS = [
    "reporting_date", "symbol", "company_name", "isin", "universe_member_type",
    "tradability_status", "identity_status", "filing_status",
    "fpi_category_i_shares", "fpi_category_ii_shares", "fpi_total_shares",
    "fpi_category_i_ownership_percentage_points",
    "fpi_category_ii_ownership_percentage_points",
    "fpi_total_ownership_percentage_points", "foreign_institutions_total_shares",
]


def _row(date, symbol="ABC", isin="INE000A01001", *, identity="verified",
         filing="parsed", i="100", ii="20", total="120", pct="12",
         foreign="250"):
    return {
        "reporting_date": date, "symbol": symbol, "company_name": "ABC Ltd",
        "isin": isin, "universe_member_type": "tradable_security",
        "tradability_status": "tradable", "identity_status": identity,
        "filing_status": filing, "fpi_category_i_shares": i,
        "fpi_category_ii_shares": ii, "fpi_total_shares": total,
        "fpi_category_i_ownership_percentage_points": "10",
        "fpi_category_ii_ownership_percentage_points": "2",
        "fpi_total_ownership_percentage_points": pct,
        "foreign_institutions_total_shares": foreign,
    }


def _write(path: Path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return path


def test_exact_isin_comparison_and_both_up(tmp_path):
    q1 = _write(tmp_path / "q1.csv", [_row("2026-06-30", total="120", pct="12")])
    q2 = _write(tmp_path / "q2.csv", [_row("2026-09-30", total="150", pct="15")])
    rows, manifest = compare_snapshots(q1, q2, "2026-06-30", "2026-09-30")
    assert rows[0]["delta_fpi_total_shares"] == "30"
    assert rows[0]["delta_fpi_total_ownership_percentage_points"] == "3"
    assert rows[0]["fpi_total_direction"] == "both_up"
    assert manifest["comparable_identity_verified_pair_count"] == 1


def test_broader_foreign_institutions_is_separate_from_fpi(tmp_path):
    q1 = _write(tmp_path / "q1.csv", [_row("2026-06-30", foreign="250")])
    q2 = _write(tmp_path / "q2.csv", [_row("2026-09-30", foreign="300")])
    rows, _ = compare_snapshots(q1, q2, "2026-06-30", "2026-09-30")
    assert rows[0]["delta_foreign_institutions_total_shares"] == "50"
    assert rows[0]["foreign_institutions_measure_note"] == "broader_foreign_institutions_not_fpi_only"


def test_missing_component_is_not_zero(tmp_path):
    q1 = _write(tmp_path / "q1.csv", [_row("2026-06-30", total="")])
    q2 = _write(tmp_path / "q2.csv", [_row("2026-09-30", total="150")])
    rows, _ = compare_snapshots(q1, q2, "2026-06-30", "2026-09-30")
    assert rows[0]["delta_fpi_total_shares"] == ""
    assert rows[0]["fpi_total_shares_status"] == "not_comparable_missing_component"


def test_identity_mismatch_is_not_joined_by_symbol(tmp_path):
    q1 = _write(tmp_path / "q1.csv", [_row("2026-06-30", isin="INE000A01001")])
    q2 = _write(tmp_path / "q2.csv", [_row("2026-09-30", isin="INE000B01001")])
    rows, manifest = compare_snapshots(q1, q2, "2026-06-30", "2026-09-30")
    assert len(rows) == 2
    assert all(row["quarter_pair_status"] in {"q1_only", "q2_only"} for row in rows)
    assert manifest["comparable_identity_verified_pair_count"] == 0


def test_unverified_filing_is_not_comparable(tmp_path):
    q1 = _write(tmp_path / "q1.csv", [_row("2026-06-30")])
    q2 = _write(tmp_path / "q2.csv", [_row("2026-09-30", identity="not_found_in_current_master")])
    rows, _ = compare_snapshots(q1, q2, "2026-06-30", "2026-09-30")
    assert rows[0]["quarter_pair_status"] == "not_comparable_identity_or_filing"
    assert rows[0]["delta_fpi_total_shares"] == ""


def test_wrong_reporting_date_fails_closed(tmp_path):
    q1 = _write(tmp_path / "q1.csv", [_row("2026-06-29")])
    q2 = _write(tmp_path / "q2.csv", [_row("2026-09-30")])
    with pytest.raises(ValueError, match="expected reporting_date"):
        compare_snapshots(q1, q2, "2026-06-30", "2026-09-30")


def test_duplicate_isin_fails_closed(tmp_path):
    q1 = _write(tmp_path / "q1.csv", [
        _row("2026-06-30"), _row("2026-06-30", symbol="OTHER")
    ])
    q2 = _write(tmp_path / "q2.csv", [_row("2026-09-30")])
    with pytest.raises(ValueError, match="duplicate ISIN"):
        compare_snapshots(q1, q2, "2026-06-30", "2026-09-30")


def test_q1_must_precede_q2(tmp_path):
    q1 = _write(tmp_path / "q1.csv", [])
    q2 = _write(tmp_path / "q2.csv", [])
    with pytest.raises(ValueError, match="earlier"):
        compare_snapshots(q1, q2, "2026-09-30", "2026-06-30")
