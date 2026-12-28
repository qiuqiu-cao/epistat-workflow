"""Bind an independent semantic review of one claim to one local source snapshot.

The code checks provenance and literal quotations. The reviewer judges the claim,
including the population, time, setting, magnitude, and causal interpretation.
"""

import argparse
import hashlib
import json
import re
from pathlib import Path

from . import core, isolation
from .contracts import bind_source, location_key, merge_source
from .workflow import source_registry


ACCESS_NOTES = {
    "full_text": "Judge the supplied passages. This access label does not certify a full-text reading.",
    "abstract_only": "Only the abstract is supplied. Limit conclusions to what it explicitly reports.",
    "metadata": "Only bibliographic metadata is supplied. Empirical conclusions require source text.",
    "excerpt": "Only selected passages are supplied. An omission here cannot establish absence in the article.",
}
VERDICTS = ("supported", "partial", "contradicted", "insufficient")


def _object(value, name):
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be one JSON object")
    return value


def _string(value, name, *, allow_empty=False):
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise ValueError(f"{name} must be {'a string' if allow_empty else 'a nonempty string'}")
    return value


def _read(path):
    raw = Path(path).read_bytes()
    data = core.strict_json(raw)
    return _object(data, str(path)), hashlib.sha256(raw).hexdigest()


def _source(record):
    source = {key: _string(record.get(key), key) for key in ("source_id", "title", "url")}
    if "access" in record or "passages" in record:
        access = _string(record.get("access"), "access")
        passages = record.get("passages")
    else:
        # parse_pubmed joins AbstractText nodes with newlines, preserving their order.
        abstract = _string(record.get("abstract"), "abstract", allow_empty=True)
        passages = [
            {"location": f"abstract.p{index}", "text": line}
            for index, line in enumerate(abstract.splitlines(), start=1) if line.strip()
        ]
        access = "abstract_only" if passages else "metadata"
    if access not in ACCESS_NOTES:
        raise ValueError(f"Unknown source access: {access}")
    if not isinstance(passages, list) or (not passages and access != "metadata"):
        raise ValueError("passages must be an array with source text unless access is metadata")

    locations = {}
    seen_locations = set()
    for index, passage in enumerate(passages):
        _object(passage, f"passages[{index}]")
        location = _string(passage.get("location"), "passage location")
        normalized = location_key(location)
        if normalized in seen_locations:
            raise ValueError(f"Duplicate passage location: {location}")
        seen_locations.add(normalized)
        locations[location] = _string(passage.get("text"), f"text at {location}")
    source["access"] = access
    source["publication_alerts"] = merge_source({}, record).get("publication_alerts", [])
    source["passages"] = [{"location": key, "text": value} for key, value in locations.items()]
    return source


_NEGATION = re.compile(
    r"\b(?:no|none|neither|nor|not|never|without|cannot|failed to|lack(?:s|ed)? of|non[- ]significant)\b"
    r"|n['’]t\b|(?:没有|未|不(?!良|同)|无|并非|否定)", re.I)
_SENTENCE = re.compile(r"[。！？!?；;]|\.(?=\s|$)")


def _omitted_context(text, quote):
    """Flag a truncated negative statement. This cannot establish entailment."""
    for match in re.finditer(re.escape(quote), text):
        left = _SENTENCE.split(text[:match.start()])[-1]
        right = _SENTENCE.split(text[match.end():], maxsplit=1)[0]
        if _NEGATION.search(left) or (not _SENTENCE.search(quote[-1:]) and _NEGATION.search(right)):
            return True
    return False


def _review(record, packet):
    for key in ("claim_sha256", "source_sha256"):
        if record.get(key) != packet[key]:
            raise ValueError(f"{key} does not match the supplied input")
    verdict = _string(record.get("verdict"), "verdict")
    if verdict not in VERDICTS:
        raise ValueError(f"verdict must be one of {', '.join(VERDICTS)}")
    if packet["publication_alerts"] and verdict == "supported":
        raise ValueError("Resolve publication alerts against a verified current source before using it as support")
    if packet["access"] == "metadata" and verdict != "insufficient":
        raise ValueError("Metadata alone cannot adjudicate an empirical claim")
    fields = {key: _string(record.get(key), key) for key in ("population", "time", "reason")}
    fields["rewrite"] = _string(record.get("rewrite"), "rewrite", allow_empty=True)
    citations = record.get("citations")
    if not isinstance(citations, list) or (not citations and verdict != "insufficient"):
        raise ValueError("citations must be an array; a non-insufficient verdict needs an exact quotation")

    locations = {passage["location"]: passage["text"] for passage in packet["passages"]}
    verified = []
    seen = set()
    for index, citation in enumerate(citations):
        _object(citation, f"citations[{index}]")
        location = _string(citation.get("location"), "citation location")
        quote = _string(citation.get("quote"), "citation quote")
        if location not in locations:
            raise ValueError(f"Unknown citation location: {location}")
        if quote not in locations[location]:
            raise ValueError(f"Quote is not verbatim at {location}")
        if verdict == "supported" and _omitted_context(locations[location], quote):
            raise ValueError("Omitted negative context. Quote the full statement and review scope and polarity.")
        if (location, quote) in seen:
            raise ValueError(f"Duplicate citation at {location}")
        seen.add((location, quote))
        verified.append({"location": location, "quote": quote})
    return {
        "status": "reviewed", "verdict": verdict, **fields, "citations": verified,
        "citation_status": "verbatim_verified" if verified else "no_quotation_supplied",
        "decision_basis": "Independent reviewer judgment; literal and negative-context checks do not establish support.",
    }


def check_claim(source_path, claim, review_path=None, *, scope=None):
    """Prepare a review packet or validate a supplied review. Never infers a verdict."""
    _string(claim, "claim")
    owner = isolation.containing_study(scope, core.ROOT) if scope is not None else None
    study = isolation.check_io(core.ROOT, owner, source_path, review_path)
    record, digest = _read(source_path)
    packet = _source(record)
    if study is not None:
        # An unchanged excerpt can acquire a warning after review. Seed the lookup
        # even if a refresh left only notices. Never borrow the catalogue's text or approval.
        records, _ = source_registry(study, initial=[record], claim_source=packet["source_id"])
        packet["publication_alerts"] = records[packet["source_id"]].get("publication_alerts", [])
    else:
        # Validate this packet only. No study was selected for local lookups.
        bind_source({}, record, constraint=True)
    bindings = {"claim_sha256": hashlib.sha256(claim.encode("utf-8")).hexdigest(), "source_sha256": digest}
    packet.update(bindings, claim=claim, access_note=ACCESS_NOTES[packet["access"]])
    if review_path is None:
        packet.update(
            status="awaiting_review", verdict=None, allowed_verdicts=list(VERDICTS),
            review_template={**bindings, "verdict": "", "citations": [], "population": "", "time": "",
                             "reason": "", "rewrite": ""},
            review_instructions=(Path(__file__).with_name("templates") / "claim_review_zh.md").read_text(encoding="utf-8").strip(),
        )
    else:
        review, review_digest = _read(review_path)
        packet.update(_review(review, packet), review_sha256=review_digest)
    return packet


def main(argv=None):
    parser = argparse.ArgumentParser(prog="epistat claim-check", description=__doc__)
    parser.add_argument("--source", required=True, help="One local source JSON object")
    parser.add_argument("--claim", required=True, help="Exact claim text to review")
    parser.add_argument("--review", help="Independent review JSON bound to the claim and source")
    args = parser.parse_args(argv)
    try:
        result = check_claim(args.source, args.claim, args.review)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{parser.prog}: {exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
