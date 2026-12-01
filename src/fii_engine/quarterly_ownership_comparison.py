"""Exact-ISIN quarter-on-quarter ownership comparison.

The comparator consumes two already-normalized quarter-end ownership CSVs. It
never fetches data, infers identities, fills missing values, or treats REIT
units as equity shares. A row is comparable only when both filings are parsed,
identity-verified, and refer to the same exact ISIN.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

PARSER_VERSION = 1
METRICS = {
    "fpi_category_i_shares": "shares",
    "fpi_category_ii_shares": "shares",
    "fpi_total_shares": "shares",
    "fpi_category_i_ownership_percentage_points": "percentage_points",
    "fpi_category_ii_ownership_percentage_points": "percentage_points",
    "fpi_total_ownership_percentage_points": "percentage_points",
    # This is a broader foreign-institutions measure, not an FPI-only measure.
    "foreign_institutions_total_shares": "shares",
}
REQUIRED_COLUMNS = {
    "reporting_date", "symbol", "company_name", "isin",
    "universe_member_type", "tradability_status", "identity_status",
    "filing_status", *METRICS,
}


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _decimal(value: object, *, field: str, symbol: str) -> Decimal | None:
    text = str(value if value is not None else "").strip()
    if not text:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"invalid numeric {field} for {symbol}: {text!r}") from exc
    if not number.is_finite():
        raise ValueError(f"non-finite numeric {field} for {symbol}: {text!r}")
    return number


def _fmt(value: Decimal | None) -> str:
    if value is None:
        return ""
    return format(value, "f")


def _load_snapshot(path: Path, expected_date: str) -> tuple[dict[str, dict], dict]:
    payload = path.read_bytes()
    try:
        reader = csv.DictReader(payload.decode("utf-8-sig").splitlines())
    except UnicodeDecodeError as exc:
        raise ValueError(f"{path}: ownership CSV is not UTF-8") from exc
    columns = set(reader.fieldnames or [])
    missing = REQUIRED_COLUMNS - columns
    if missing:
        raise ValueError(f"{path}: missing required columns: {sorted(missing)}")
    try:
        date.fromisoformat(expected_date)
    except ValueError as exc:
        raise ValueError(f"invalid expected reporting date: {expected_date}") from exc

    indexed: dict[str, dict] = {}
    row_count = 0
    eligible_count = 0
    for raw in reader:
        row_count += 1
        reporting_date = (raw.get("reporting_date") or "").strip()
        if reporting_date != expected_date:
            raise ValueError(
                f"{path}: expected reporting_date {expected_date}, found {reporting_date!r}"
            )
        member_type = (raw.get("universe_member_type") or "").strip()
        tradability = (raw.get("tradability_status") or "").strip()
        if member_type != "tradable_security" or tradability != "tradable":
            continue
        eligible_count += 1
        isin = (raw.get("isin") or "").strip().upper()
        if not isin:
            continue
        if isin in indexed:
            raise ValueError(f"{path}: duplicate ISIN in quarter snapshot: {isin}")
        row = dict(raw)
        row["isin"] = isin
        row["_verified"] = (
            (raw.get("identity_status") or "").strip() == "verified"
            and (raw.get("filing_status") or "").strip() in {
                "parsed", "issuer_published_parsed_verified"
            }
        )
        row["_values"] = {
            field: _decimal(raw.get(field), field=field, symbol=raw.get("symbol", "?"))
            for field in METRICS
        }
        indexed[isin] = row

    return indexed, {
        "path": str(path),
        "sha256": _sha256(payload),
        "reporting_date": expected_date,
        "row_count": row_count,
        "tradable_row_count": eligible_count,
        "indexed_isin_count": len(indexed),
        "identity_verified_count": sum(row["_verified"] for row in indexed.values()),
    }


def _compare_metric(q1: dict, q2: dict, field: str, kind: str) -> tuple[str, str, str]:
    if not q1 or not q2 or not q1["_verified"] or not q2["_verified"]:
        return "", "", "not_comparable_identity_or_filing"
    left = q1["_values"][field]
    right = q2["_values"][field]
    if left is None or right is None:
        return "", "", "not_comparable_missing_component"
    delta = right - left
    return _fmt(left), _fmt(right), "comparable"


def _direction(shares_delta: Decimal | None, pct_delta: Decimal | None) -> str:
    if shares_delta is None or pct_delta is None:
        return "not_comparable"
    if shares_delta == 0 and pct_delta == 0:
        return "unchanged"
    if shares_delta > 0 and pct_delta > 0:
        return "both_up"
    if shares_delta < 0 and pct_delta < 0:
        return "both_down"
    return "mixed_or_denominator_effect"


def compare_snapshots(
    q1_path: Path, q2_path: Path, q1_date: str, q2_date: str,
) -> tuple[list[dict], dict]:
    if q1_date >= q2_date:
        raise ValueError("Q1 reporting date must be earlier than Q2 reporting date")
    q1, q1_meta = _load_snapshot(q1_path, q1_date)
    q2, q2_meta = _load_snapshot(q2_path, q2_date)
    all_isins = sorted(set(q1) | set(q2))
    output: list[dict] = []
    comparable_total = 0
    for isin in all_isins:
        old = q1.get(isin)
        new = q2.get(isin)
        verified_pair = bool(old and new and old["_verified"] and new["_verified"])
        if verified_pair:
            comparable_total += 1
        row = {
            "isin": isin,
            "symbol": (new or old or {}).get("symbol", ""),
            "company_name": (new or old or {}).get("company_name", ""),
            "q1_reporting_date": q1_date,
            "q2_reporting_date": q2_date,
            "q1_present": str(old is not None).lower(),
            "q2_present": str(new is not None).lower(),
            "q1_identity_verified": str(bool(old and old["_verified"])).lower(),
            "q2_identity_verified": str(bool(new and new["_verified"])).lower(),
            "quarter_pair_status": (
                "comparable" if verified_pair else
                "q2_only" if new is not None and old is None else
                "q1_only" if old is not None and new is None else
                "not_comparable_identity_or_filing"
            ),
        }
        deltas: dict[str, Decimal | None] = {}
        for field, kind in METRICS.items():
            left = old["_values"][field] if old and old["_verified"] else None
            right = new["_values"][field] if new and new["_verified"] else None
            delta = right - left if left is not None and right is not None else None
            deltas[field] = delta
            row[f"q1_{field}"] = _fmt(left)
            row[f"q2_{field}"] = _fmt(right)
            row[f"delta_{field}"] = _fmt(delta)
            row[f"{field}_status"] = (
                "comparable" if delta is not None else
                "not_comparable_missing_component" if verified_pair else
                "not_comparable_identity_or_filing"
            )
        row["fpi_total_direction"] = _direction(
            deltas["fpi_total_shares"],
            deltas["fpi_total_ownership_percentage_points"],
        )
        row["foreign_institutions_measure_note"] = (
            "broader_foreign_institutions_not_fpi_only"
        )
        output.append(row)

    comparable = [r for r in output if r["quarter_pair_status"] == "comparable"]
    both_up = sum(r["fpi_total_direction"] == "both_up" for r in comparable)
    both_down = sum(r["fpi_total_direction"] == "both_down" for r in comparable)
    mixed = sum(r["fpi_total_direction"] == "mixed_or_denominator_effect" for r in comparable)
    rankable = [
        row for row in comparable
        if row["delta_fpi_total_ownership_percentage_points"] != ""
    ]
    increases = sorted(
        (
            row for row in rankable
            if Decimal(row["delta_fpi_total_ownership_percentage_points"]) > 0
        ),
        key=lambda row: Decimal(row["delta_fpi_total_ownership_percentage_points"]),
        reverse=True,
    )[:20]
    decreases = sorted(
        (
            row for row in rankable
            if Decimal(row["delta_fpi_total_ownership_percentage_points"]) < 0
        ),
        key=lambda row: Decimal(row["delta_fpi_total_ownership_percentage_points"]),
    )[:20]
    def _rank_entry(row: dict) -> dict:
        return {
            "symbol": row["symbol"],
            "isin": row["isin"],
            "delta_fpi_ownership_percentage_points": row["delta_fpi_total_ownership_percentage_points"],
            "delta_fpi_shares": row["delta_fpi_total_shares"],
            "direction": row["fpi_total_direction"],
        }
    manifest = {
        "dataset": "quarterly_fpi_ownership_comparison",
        "parser_version": PARSER_VERSION,
        "q1": q1_meta,
        "q2": q2_meta,
        "output_row_count": len(output),
        "comparable_identity_verified_pair_count": comparable_total,
        "not_comparable_pair_count": len(output) - comparable_total,
        "fpi_total_direction_counts": {
            "both_up": both_up,
            "both_down": both_down,
            "mixed_or_denominator_effect": mixed,
            "not_comparable": len(comparable) - both_up - both_down - mixed,
        },
        "top_20_increases_by_fpi_ownership_percentage_points": [
            _rank_entry(row) for row in increases
        ],
        "top_20_decreases_by_fpi_ownership_percentage_points": [
            _rank_entry(row) for row in decreases
        ],
        "interpretation_boundary": [
            "FPI Category I/II and total FPI are distinct reported measures.",
            "foreign_institutions_total_shares is broader than FPI and is never relabelled FPI.",
            "Exact ISIN and verified filing identity are required in both quarters.",
            "Missing components remain unavailable; no zero imputation or carry-forward.",
            "Both shares and ownership percentage rising/falling is descriptive, not proof of net market purchases.",
            "Ownership snapshots do not reveal transaction timing, buyer identity, or beneficial-owner intent.",
            "REIT unitholding is not equity shareholding and is excluded from this comparator.",
        ],
    }
    return output, manifest


def write_outputs(rows: list[dict], manifest: dict, csv_path: Path, json_path: Path) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(rows[0]) if rows else [
        "isin", "symbol", "company_name", "q1_reporting_date", "q2_reporting_date",
        "quarter_pair_status", "fpi_total_direction",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    manifest = dict(manifest)
    manifest["output_csv_path"] = str(csv_path)
    manifest["output_csv_sha256"] = _sha256(csv_path.read_bytes())
    manifest["generated_at_utc"] = datetime.now(timezone.utc).isoformat()
    json_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--q1", type=Path, required=True, help="normalized Q1 ownership CSV")
    parser.add_argument("--q2", type=Path, required=True, help="normalized Q2 ownership CSV")
    parser.add_argument("--q1-date", default="2026-06-30")
    parser.add_argument("--q2-date", default="2026-09-30")
    parser.add_argument("--out-csv", type=Path, default=Path("reports/quarterly/q1_q2_fpi_ownership_comparison.csv"))
    parser.add_argument("--out-json", type=Path, default=Path("reports/quarterly/q1_q2_fpi_ownership_comparison_manifest.json"))
    args = parser.parse_args()
    rows, manifest = compare_snapshots(args.q1, args.q2, args.q1_date, args.q2_date)
    write_outputs(rows, manifest, args.out_csv, args.out_json)
    print(json.dumps({
        "output_row_count": manifest["output_row_count"],
        "comparable_identity_verified_pair_count": manifest["comparable_identity_verified_pair_count"],
        "not_comparable_pair_count": manifest["not_comparable_pair_count"],
        "fpi_total_direction_counts": manifest["fpi_total_direction_counts"],
        "output_csv": str(args.out_csv),
        "output_manifest": str(args.out_json),
    }, indent=2))


if __name__ == "__main__":
    main()
