"""One-shot <1s Epidemiology Dataset Preflight & Study Intelligence Snapshot (`epistat preflight`).

Replaces 5-8 slow exploratory turns in Codex / Antigravity with ONE deterministic snapshot:
- Full CSV column profiling (inferred types, missingness %, cardinality, numeric min/median/max)
- Epidemiology sentinel/missing-code trap detector (-9, -99, 77, 88, 99, 777, 888, 999, 7777, 9999)
- Automatic complex-survey & study-design detector (weights, strata, PSUs, lonely PSU scan, dates/time)
- Optional Stage-3 data-grounded feasibility gate (`--proposal`)
- Read-only, study-scoped guardbook retrieval (`MemoryBank`)
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
import statistics
from typing import Any

from . import core, feasibility, isolation, memory_bank
from .simulation_contract import (
    CONFIG_FIELDS as CONFIG_FIELDS,
    check_result_grid as check_result_grid,
    contract_diagnostics as contract_diagnostics,
)

MISSING_TOKENS = frozenset({"", "na", "nan", "null", "none", ".", "n/a", "missing"})
SENTINEL_CODES = frozenset({-999.0, -99.0, -9.0, 77.0, 88.0, 99.0, 777.0, 888.0, 999.0, 7777.0, 8888.0, 9999.0, 99999.0})


def _to_float(val: str) -> float | None:
    s = (val or "").strip()
    if s.lower() in MISSING_TOKENS:
        return None
    try:
        v = float(s)
        return v if math.isfinite(v) else None
    except ValueError:
        return None


def _looks_like_date(val: str) -> bool:
    s = (val or "").strip()
    return len(s) >= 10 and s[4:5] in {"-", "/"} and s[:4].isdigit()


def _detect_column_roles(headers: list[str]) -> dict[str, list[str]]:
    roles: dict[str, list[str]] = {
        "weight_candidates": [],
        "strata_candidates": [],
        "psu_candidates": [],
        "time_or_date_candidates": [],
        "event_or_outcome_candidates": [],
        "match_set_candidates": [],
    }
    for col in headers:
        low = col.lower()
        if any(k in low for k in ("wt", "weight", "wtmec", "wtint")):
            roles["weight_candidates"].append(col)
        if any(k in low for k in ("stra", "sdmvstra", "stratum")):
            roles["strata_candidates"].append(col)
        if any(k in low for k in ("psu", "sdmvpsu", "cluster")):
            roles["psu_candidates"].append(col)
        if any(k in low for k in ("date", "time", "followup", "period", "month", "year", "day")):
            roles["time_or_date_candidates"].append(col)
        if any(k in low for k in ("event", "status", "death", "outcome", "case", "value", "rate")):
            roles["event_or_outcome_candidates"].append(col)
        if any(k in low for k in ("match", "pair", "set_id", "subclass")):
            roles["match_set_candidates"].append(col)
    return roles


def run_preflight(
    data_csv: Path,
    *,
    dictionary_path: Path | None = None,
    proposal_path: Path | None = None,
    family: str | None = None,
    memory_bank_path: Path | None = None,
) -> dict[str, Any]:
    """Produce a complete, zero-hallucination epidemiology preflight profile in one step."""
    isolation.require_related(data_csv, core.ROOT, dictionary_path, proposal_path)
    bank_path = memory_bank.scoped_path(data_csv, memory_bank_path)
    data_csv = Path(data_csv).resolve()
    if not data_csv.is_file():
        raise FileNotFoundError(f"Dataset CSV not found: {data_csv}")

    with data_csv.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        headers = list(reader.fieldnames or [])
        rows = list(reader)

    n_rows = len(rows)
    col_profiles: dict[str, dict[str, Any]] = {}
    sentinel_warnings: list[dict[str, Any]] = []

    for col in headers:
        non_miss = []
        nums: list[float] = []
        date_hits = 0
        for r in rows:
            raw = (r.get(col) or "").strip()
            if raw.lower() in MISSING_TOKENS:
                continue
            non_miss.append(raw)
            fv = _to_float(raw)
            if fv is not None:
                nums.append(fv)
            elif _looks_like_date(raw):
                date_hits += 1

        n_nm = len(non_miss)
        miss_n = n_rows - n_nm
        miss_pct = round((miss_n / n_rows) * 100.0, 2) if n_rows else 0.0
        uniq = len(set(non_miss))

        if n_nm > 0 and len(nums) == n_nm:
            dtype = "binary_numeric" if set(nums) <= {0.0, 1.0} else "numeric"
        elif n_nm > 0 and date_hits / n_nm >= 0.8:
            dtype = "date"
        else:
            dtype = "categorical_or_text"

        prof: dict[str, Any] = {
            "inferred_type": dtype,
            "non_missing": n_nm,
            "missing": miss_n,
            "missing_pct": miss_pct,
            "unique_values": uniq,
        }
        if nums:
            lo, hi = min(nums), max(nums)
            med = statistics.median(nums)
            prof.update({"min": round(lo, 6), "median": round(med, 6), "max": round(hi, 6)})
            # Detect epidemiology sentinel codes (e.g. -9, 99, 999, 7777, 9999) if column isn't clearly an ID/weight
            low_col = col.lower()
            if not any(k in low_col for k in ("id", "seqn", "wt", "weight", "stra", "stratum", "year")):
                hit_sentinels = sorted(s for s in SENTINEL_CODES if s in set(nums) and abs(s - med) > 20)
                if hit_sentinels:
                    sentinel_warnings.append({
                        "column": col,
                        "suspicious_codes": hit_sentinels,
                        "detail": f"Column '{col}' contains potential NHANES/survey missing-sentinel code(s) {hit_sentinels} far from median {med:.2f}. Verify dictionary before modeling.",
                    })
        col_profiles[col] = prof

    roles = _detect_column_roles(headers)
    design_diagnostics: dict[str, Any] = {"detected_roles": roles, "alerts": []}

    # Automatic complex-survey sanity check if weight + strata + psu look present
    if roles["weight_candidates"]:
        w_col = roles["weight_candidates"][0]
        w_vals = [_to_float(r.get(w_col, "")) for r in rows]
        non_pos = sum(1 for v in w_vals if v is None or v <= 0.0)
        design_diagnostics["weight_column"] = w_col
        design_diagnostics["non_positive_or_missing_weights"] = non_pos
        if non_pos > 0:
            design_diagnostics["alerts"].append(
                f"Weight column '{w_col}' has {non_pos} non-positive or missing rows; restrict survey frame to positive weights cleanly."
            )

    if roles["strata_candidates"] and roles["psu_candidates"]:
        s_col = roles["strata_candidates"][0]
        p_col = roles["psu_candidates"][0]
        w_col = roles["weight_candidates"][0] if roles["weight_candidates"] else None
        by_s: dict[str, set[str]] = {}
        for r in rows:
            if w_col and (_to_float(r.get(w_col, "")) or 0.0) <= 0.0:
                continue
            sv, pv = (r.get(s_col) or "").strip(), (r.get(p_col) or "").strip()
            if sv.lower() not in MISSING_TOKENS and pv.lower() not in MISSING_TOKENS:
                by_s.setdefault(sv, set()).add(pv)
        lonely = sorted(s for s, ps in by_s.items() if len(ps) < 2)
        design_diagnostics["strata_count"] = len(by_s)
        design_diagnostics["lonely_psu_strata"] = lonely
        if lonely:
            design_diagnostics["alerts"].append(
                f"Detected {len(lonely)} lonely-PSU strata ({lonely[:5]}); configure survey.lonely.psu policy explicitly."
            )

    # Infer recommended design family if caller omitted --family
    inferred_family = family
    if not inferred_family:
        if roles["weight_candidates"] and roles["strata_candidates"] and roles["psu_candidates"]:
            inferred_family = "survey_subpopulation"
        elif roles["match_set_candidates"]:
            inferred_family = "matched_case_control"
        elif roles["time_or_date_candidates"] and roles["event_or_outcome_candidates"]:
            inferred_family = "survival_cohort"
        else:
            inferred_family = "general"

    feas_res = None
    if proposal_path is not None:
        feas_res = feasibility.check_topic_feasibility(
            core.json_read(proposal_path),
            data_csv,
            dictionary_path=dictionary_path,
        )

    lessons = (memory_bank.MemoryBank(bank_path).retrieve(family=inferred_family, limit=5, record=False)
               if bank_path is not None else [])

    return {
        "schema_version": 1,
        "generated_at": core.now(),
        "data_path": str(data_csv),
        "data_sha256": core.digest(data_csv),
        "n_rows": n_rows,
        "n_columns": len(headers),
        "inferred_family": inferred_family,
        "columns": col_profiles,
        "sentinel_missing_code_warnings": sentinel_warnings,
        "design_diagnostics": design_diagnostics,
        "feasibility_gate": feas_res,
        "memory_guardbook_lessons": lessons,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="epistat preflight", description=__doc__)
    parser.add_argument("--data", required=True, type=Path, help="Input CSV dataset to profile")
    parser.add_argument("--dictionary", type=Path, default=None, help="Optional variable dictionary JSON")
    parser.add_argument("--proposal", type=Path, default=None, help="Optional proposal JSON to run Stage-3 feasibility gate")
    parser.add_argument("--family", default=None, help="Optional explicit design family for memory retrieval")
    parser.add_argument("--memory", type=Path, default=None, help="Optional custom guardbook.json path")
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON snapshot output path")
    args = parser.parse_args(argv)

    res = run_preflight(
        args.data,
        dictionary_path=args.dictionary,
        proposal_path=args.proposal,
        family=args.family,
        memory_bank_path=args.memory,
    )
    if args.out is not None:
        isolation.check_io(core.ROOT, args.data, args.dictionary, args.proposal, args.memory, output=args.out)
        core.json_write(args.out, res)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if res["feasibility_gate"] and res["feasibility_gate"]["decision"] == "abandon":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
