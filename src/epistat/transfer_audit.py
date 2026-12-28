"""Compare registered tables locally. Never persist row digests or subject keys."""
from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re
import unicodedata

from . import challenge, core


def _value(text):
    value = unicodedata.normalize("NFKC", text).strip()
    if re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value):
        try:
            n = Decimal(value)
        except InvalidOperation as exc:
            raise ValueError("Invalid numeric value in validation CSV") from exc
        sign, digits, power = n.as_tuple()
        body = "".join(map(str, digits)).rstrip("0")
        return (sign, body, power + len(digits) - len(body)) if body else (0, "0", 0)
    return value


def _digest(value):
    return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).digest()


def table(path, key=None):
    """UTF-8 CSV multiset, preserving frequency. Numeric aliases conservatively count as matches."""
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = csv.reader(handle, strict=True)
        try:
            header = [k.strip() for k in next(rows, [])]
            if not header or "" in header or len(set(header)) != len(header):
                raise ValueError("Missing or ambiguous CSV headers")
            if key is not None and key not in header:
                raise ValueError("Missing validation key column")
            index = header.index(key) if key is not None else None
            order = sorted(range(len(header)), key=header.__getitem__)
            records, keys = [], set()
            for row in rows:
                if not row:
                    continue
                if len(row) != len(header):
                    raise ValueError("Ragged CSV row")
                values = [_value(x) for x in row]
                records.append(_digest([values[i] for i in order]))
                if index is not None:
                    if unicodedata.normalize("NFKC", row[index]).strip().casefold() in {"", "na", "nan", "null", "n/a", "."}:
                        raise ValueError("Missing validation key")
                    keys.add(_digest(values[index]))
        except csv.Error as exc:
            raise ValueError("Invalid CSV structure") from exc
    if not records:
        raise ValueError("No CSV data rows")
    h = hashlib.sha256(_digest(sorted(header)))
    for record in sorted(records):
        h.update(record)
    return h.digest(), keys


def _label(row, field):
    return unicodedata.normalize("NFKC", row[field]).strip().casefold()


def audit(study, p, frozen):
    """Add optional fixed code bindings to the seal. Keep legacy signatures intact."""
    strict = "validation" in p
    sources = p.get("validation", {})
    if strict and (not isinstance(sources, dict) or set(sources) != set(frozen)):
        raise ValueError("Declare validation sources for every case")
    seen, subjects = set(), {}
    for name, files in frozen.items():
        row = sources.get(name, {})
        if strict:
            required = {"code", "cohort", "source"}
            if (not isinstance(row, dict) or set(row) not in (required, required | {"id_namespace", "id_column"})
                    or not all(challenge._text(v) for v in row.values())):
                raise ValueError("Invalid validation source or incomplete identifier declaration")
            code = challenge._path(study, row["code"])
            if code.suffix.lower() != ".r" or not code.is_relative_to(study / "analysis"):
                raise ValueError("Use a study-local analysis R script")
            files["code"] = dict(path=code.relative_to(study).as_posix(), sha256=core.digest(code))
        fingerprint, ids = table(challenge._path(study, files["data"]["path"]), row.get("id_column"))
        if fingerprint in seen:
            raise ValueError("Repeated CSV contents after normalization")
        seen.add(fingerprint)
        subjects[name] = ids
    if not strict:
        return
    origin, holdout = p["lesson"]["origin"], p["lesson"]["holdout"]
    if frozen[origin]["code"]["sha256"] != frozen[holdout]["code"]["sha256"]:
        raise ValueError("Use the same fixed method for origin and holdout")

    def signal(name):
        spec = core.json_read(study / frozen[name]["protocol"]["path"])
        test = spec["tests"][p["candidates"][name]["signal"]]
        return (spec["family"], spec["scope"], spec["estimand"],
                challenge.comparison_signature(test, spec["fields"]))

    if signal(origin) != signal(holdout):
        raise ValueError("Use the same registered comparison for transfer")
    for name, row in sources.items():
        if name == holdout:
            continue
        if _label(row, "cohort") == _label(sources[holdout], "cohort"):
            raise ValueError("Use a distinct holdout cohort")
        if comparable(row, sources[holdout]) and subjects[name] & subjects[holdout]:
            raise ValueError("Overlapping subject keys in holdout")


def comparable(left, right):
    return ("id_namespace" in left and "id_namespace" in right
            and _label(left, "id_namespace") == _label(right, "id_namespace"))


def separation(p):
    holdout = p["lesson"]["holdout"]
    sources = p.get("validation", {})
    return dict(scripts_locked=bool(sources), independence="UNVERIFIED",
                holdout_comparisons={k: "no_shared_key" if comparable(v, sources[holdout]) else "keys_not_comparable"
                                     for k, v in sources.items() if k != holdout})
