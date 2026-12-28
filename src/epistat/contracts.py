"""Typed domain contracts for epistat (Python 3.13 stdlib only).

These contracts encode deterministic invariants that previously relied solely on
prose reminders in AGENTS.md:
  - Explicit separation of run profiles (`smoke`, `demo`, `formal`).
  - Four strictly independent literature/evidence states (never implicitly upgraded).
  - Unforgeable `FormalApproval` tokens issued exclusively by `epistat.review`.
  - Statistical result records enforcing failure denominators, MCSE, and design df.
  - Raw download receipts enforcing provenance, non-empty bytes, and no simulated fallback.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import math
import os
from pathlib import Path
import re
import stat
import sys
import unicodedata
from typing import Any, Final, Literal, TypedDict, TypeGuard

RunProfile = Literal["smoke", "demo", "formal"]
StudyKind = Literal["simulation", "general"]
EvidenceClass = Literal["DEMONSTRATION", "FORMAL_REVIEWED_CONFIGURATION"]

RUN_PROFILES: Final[frozenset[str]] = frozenset({"smoke", "demo", "formal"})
STUDY_KINDS: Final[frozenset[str]] = frozenset({"simulation", "general"})
SHA256_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{64}$")
URL_RE: Final[re.Pattern[str]] = re.compile(r"^https?://[^\s]+$", re.IGNORECASE)
ISO_DATE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^\d{4}-\d{2}-\d{2}")

_FORMAL_APPROVAL_SEAL: Final[object] = object()
_ALLOWED_APPROVAL_ISSUERS: Final[frozenset[str]] = frozenset({"epistat.review"})


class StudyConfigDict(TypedDict, total=False):
    schema_version: int
    study_id: str
    seed: int
    purpose: str
    confidence: float
    estimand: str
    analysis_formula: str
    population: dict[str, Any]
    missingness: dict[str, Any]
    profiles: dict[str, dict[str, int]]
    nhanes: dict[str, Any]
    runtime: dict[str, Any]


class AuditIssueDict(TypedDict, total=False):
    code: str
    artifact: str
    detail: Any


class RunSignatureDict(TypedDict, total=False):
    kind: str
    profile: str | None
    code_sha256: str
    inputs: dict[str, Any]


class RunManifestDict(TypedDict, total=False):
    run_id: str
    status: str
    signature: RunSignatureDict
    source_archive_sha256: str
    engine_sha256: str


def _require_bool(name: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _require_non_bool_int(name: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int (not bool), got {type(value).__name__}")
    return value


def _require_finite_number(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    return float(value)


def validate_run_profile(value: str) -> RunProfile:
    """Validate and narrow a simulation profile name."""
    if value == "smoke":
        return "smoke"
    if value == "demo":
        return "demo"
    if value == "formal":
        return "formal"
    raise ValueError(f"Unknown run profile {value!r}; expected one of {sorted(RUN_PROFILES)}")


@dataclass(frozen=True, slots=True)
class EvidenceState:
    """Four strictly separated evidence-verification states for one source.

    Metadata verification, full-text fetching, full-text reading, and local claim
    support are independent facts. Advancing one state never implicitly promotes
    another, and `claim_supported=True` strictly requires `fulltext_read=True`
    plus a concrete `source_location` (metadata alone never supports a claim).
    """

    source_id: str
    metadata_verified: bool = False
    fulltext_fetched: bool = False
    fulltext_read: bool = False
    claim_supported: bool = False
    source_location: str = ""
    doi_or_pmid: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.source_id, str) or not self.source_id.strip():
            raise ValueError("source_id must be a non-empty string")
        _require_bool("metadata_verified", self.metadata_verified)
        _require_bool("fulltext_fetched", self.fulltext_fetched)
        _require_bool("fulltext_read", self.fulltext_read)
        _require_bool("claim_supported", self.claim_supported)
        if not isinstance(self.source_location, str):
            raise TypeError("source_location must be a str")
        if not isinstance(self.doi_or_pmid, str):
            raise TypeError("doi_or_pmid must be a str")
        if self.fulltext_read and not self.fulltext_fetched:
            raise ValueError(
                f"Source {self.source_id!r} cannot set fulltext_read=True while fulltext_fetched=False"
            )
        if self.claim_supported:
            if not self.fulltext_read:
                raise ValueError(
                    f"Source {self.source_id!r} cannot set claim_supported=True while fulltext_read=False "
                    "(metadata verification alone never establishes claim support)"
                )
            if not self.source_location.strip():
                raise ValueError(
                    f"Source {self.source_id!r} requires a non-empty source_location when claim_supported=True"
                )

    def mark_metadata_verified(self, doi_or_pmid: str | None = None) -> EvidenceState:
        return EvidenceState(
            source_id=self.source_id,
            metadata_verified=True,
            fulltext_fetched=self.fulltext_fetched,
            fulltext_read=self.fulltext_read,
            claim_supported=self.claim_supported,
            source_location=self.source_location,
            doi_or_pmid=self.doi_or_pmid if doi_or_pmid is None else doi_or_pmid,
        )

    def mark_fulltext_fetched(self) -> EvidenceState:
        """Fetching full text NEVER marks it as read or supporting a claim."""
        return EvidenceState(
            source_id=self.source_id,
            metadata_verified=self.metadata_verified,
            fulltext_fetched=True,
            fulltext_read=self.fulltext_read,
            claim_supported=self.claim_supported,
            source_location=self.source_location,
            doi_or_pmid=self.doi_or_pmid,
        )

    def mark_fulltext_read(self) -> EvidenceState:
        """Reading full text requires fulltext_fetched=True and does NOT auto-support claims."""
        return EvidenceState(
            source_id=self.source_id,
            metadata_verified=self.metadata_verified,
            fulltext_fetched=self.fulltext_fetched,
            fulltext_read=True,
            claim_supported=self.claim_supported,
            source_location=self.source_location,
            doi_or_pmid=self.doi_or_pmid,
        )

    def mark_claim_supported(self, source_location: str) -> EvidenceState:
        return EvidenceState(
            source_id=self.source_id,
            metadata_verified=self.metadata_verified,
            fulltext_fetched=self.fulltext_fetched,
            fulltext_read=self.fulltext_read,
            claim_supported=True,
            source_location=source_location,
            doi_or_pmid=self.doi_or_pmid,
        )

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> EvidenceState:
        """Build an EvidenceState from a bibliography/review_matrix dict without implicit promotion."""
        source_id = str(record.get("source_id", "")).strip()
        fetched = record.get("fulltext_fetched", False)
        if record.get("publication_alerts") and record.get("claim_supported"):
            raise ValueError("Publication alerts require a new source review")
        doi_or_pmid = str(record.get("doi_or_pmid") or record.get("doi") or record.get("pmid") or "").strip()
        return cls(
            source_id=source_id,
            metadata_verified=record.get("metadata_verified", False),
            fulltext_fetched=fetched,
            fulltext_read=record.get("fulltext_read", False),
            claim_supported=record.get("claim_supported", False),
            source_location=str(record.get("source_location", "")).strip(),
            doi_or_pmid=doi_or_pmid,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "metadata_verified": self.metadata_verified,
            "fulltext_fetched": self.fulltext_fetched,
            "fulltext_read": self.fulltext_read,
            "claim_supported": self.claim_supported,
            "source_location": self.source_location,
            "doi_or_pmid": self.doi_or_pmid,
        }


@dataclass(frozen=True, slots=True)
class FormalApproval:
    """Verified formal-plan approval token.

    Cannot be constructed directly from arbitrary dicts or strings, nor forged by
    calling `_issue_from_review` from outside `epistat.review`.
    """

    study_id: str
    review_id: str
    reviewer: str
    reviewed_at: str
    binding_sha256: str
    scientific_gate_sha256: str | None = None
    _seal: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._seal is not _FORMAL_APPROVAL_SEAL:
            raise PermissionError(
                "FormalApproval cannot be constructed directly; obtain it via epistat.review.issue_formal_approval()."
            )
        if not self.study_id.strip() or not self.review_id.strip() or not self.reviewer.strip():
            raise ValueError("FormalApproval requires non-empty study_id, review_id, and reviewer")
        if not self.reviewed_at.strip() or not ISO_DATE_PREFIX_RE.match(self.reviewed_at.strip()):
            raise ValueError("FormalApproval requires an ISO-8601 reviewed_at timestamp")
        if not SHA256_RE.fullmatch(self.binding_sha256):
            raise ValueError("FormalApproval requires a valid 64-hex binding_sha256")
        if self.scientific_gate_sha256 is not None and not SHA256_RE.fullmatch(self.scientific_gate_sha256):
            raise ValueError("FormalApproval scientific_gate_sha256 must be a valid 64-hex digest or None")

    @classmethod
    def _issue_from_review(
        cls,
        *,
        study_id: str,
        review_id: str,
        reviewer: str,
        reviewed_at: str,
        binding_sha256: str,
        scientific_gate_sha256: str | None = None,
    ) -> FormalApproval:
        caller_mod = sys._getframe(1).f_globals.get("__name__", "")
        if caller_mod not in _ALLOWED_APPROVAL_ISSUERS:
            raise PermissionError(
                f"FormalApproval may only be issued by epistat.review, not {caller_mod!r}"
            )
        return cls(
            study_id=study_id,
            review_id=review_id,
            reviewer=reviewer,
            reviewed_at=reviewed_at,
            binding_sha256=binding_sha256,
            scientific_gate_sha256=scientific_gate_sha256,
            _seal=_FORMAL_APPROVAL_SEAL,
        )

    def to_metadata(self) -> dict[str, Any]:
        return {
            "study_id": self.study_id,
            "review_id": self.review_id,
            "reviewer": self.reviewer,
            "reviewed_at": self.reviewed_at,
            "binding_sha256": self.binding_sha256,
            "scientific_gate_sha256": self.scientific_gate_sha256,
        }


@dataclass(frozen=True, slots=True)
class StatisticalResultContract:
    """Result record enforcing failure denominators, MCSE, finite design df, and formal binding."""

    run_id: str
    profile: RunProfile
    method: str
    n_attempted: int
    n_failed: int
    mcse: float | None
    design_df: float | None
    estimate: float | None = None
    result_file: str = ""
    study_id: str | None = None
    approval: FormalApproval | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.run_id, str) or not self.run_id.strip():
            raise ValueError("run_id must be non-empty")
        validate_run_profile(self.profile)
        if not isinstance(self.method, str) or not self.method.strip():
            raise ValueError("method must be non-empty")
        n_att = _require_non_bool_int("n_attempted", self.n_attempted)
        n_fail = _require_non_bool_int("n_failed", self.n_failed)
        if n_att < 1:
            raise ValueError("n_attempted must be >= 1")
        if n_fail < 0 or n_fail > n_att:
            raise ValueError("n_failed must satisfy 0 <= n_failed <= n_attempted")
        if self.mcse is not None:
            mcse_val = _require_finite_number("mcse", self.mcse)
            if mcse_val < 0:
                raise ValueError("mcse must be >= 0")
        if self.design_df is not None:
            df_val = _require_finite_number("design_df", self.design_df)
            if df_val <= 0:
                raise ValueError("design_df must be > 0")
        if self.estimate is not None:
            _require_finite_number("estimate", self.estimate)
        if self.profile == "formal":
            if self.approval is None or not isinstance(self.approval, FormalApproval):
                raise ValueError("Formal statistical results require a verified FormalApproval token")
            if self.study_id is not None and self.approval.study_id != self.study_id:
                raise ValueError(
                    f"FormalApproval study_id {self.approval.study_id!r} does not match result study_id {self.study_id!r}"
                )
            if not isinstance(self.result_file, str) or not self.result_file.strip():
                raise ValueError("Formal statistical results must bind a non-empty result_file")
            if n_att > n_fail and self.mcse is None:
                raise ValueError("Formal statistical results with successful runs must report a finite mcse")
            if n_att > n_fail and self.design_df is None:
                raise ValueError("Formal statistical results with successful runs must report a finite design_df")
        elif self.approval is not None:
            raise ValueError("Only formal runs may carry a FormalApproval token")

    @property
    def n_successful(self) -> int:
        return self.n_attempted - self.n_failed

    @property
    def failure_rate(self) -> float:
        return self.n_failed / self.n_attempted

    @property
    def evidence_class(self) -> EvidenceClass:
        if self.profile == "formal" and self.approval is not None:
            return "FORMAL_REVIEWED_CONFIGURATION"
        return "DEMONSTRATION"


@dataclass(frozen=True, slots=True)
class RawDownloadReceipt:
    """Provenance contract for immutable raw public data downloads."""

    source_url: str
    downloaded_at: str
    sha256: str
    file_format: str
    local_path: str
    bytes_size: int
    data_dictionary_path: str
    read_only_enforced: bool = False
    is_simulated_fallback: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.source_url, str) or not URL_RE.fullmatch(self.source_url.strip()):
            raise ValueError(f"Invalid source_url: {self.source_url!r}")
        if not isinstance(self.downloaded_at, str) or not ISO_DATE_PREFIX_RE.match(self.downloaded_at.strip()):
            raise ValueError(f"downloaded_at must start with YYYY-MM-DD ISO date, got {self.downloaded_at!r}")
        if not isinstance(self.sha256, str) or not SHA256_RE.fullmatch(self.sha256):
            raise ValueError(f"sha256 must be a 64-char lowercase hex digest, got {self.sha256!r}")
        if not isinstance(self.file_format, str) or not self.file_format.strip():
            raise ValueError("file_format must be non-empty")
        if not isinstance(self.local_path, str) or not self.local_path.strip():
            raise ValueError("local_path must be non-empty")
        if not isinstance(self.data_dictionary_path, str) or not self.data_dictionary_path.strip():
            raise ValueError("data_dictionary_path must be a non-empty path or documentation URL")
        size = _require_non_bool_int("bytes_size", self.bytes_size)
        if size < 1:
            raise ValueError("bytes_size must be >= 1 for a valid raw data file")
        _require_bool("read_only_enforced", self.read_only_enforced)
        is_sim = _require_bool("is_simulated_fallback", self.is_simulated_fallback)
        if is_sim:
            raise ValueError("Refusing to record simulated fallback data as real raw data")

    def verify_on_disk(self, root: Path, *, check_read_only: bool = False) -> None:
        """Verify file existence, size, SHA-256, and optional read-only bit without modifying raw bytes."""
        target = (root / self.local_path).resolve()
        if not target.is_relative_to(root.resolve()):
            raise ValueError(f"Raw data path escapes root: {self.local_path}")
        if not target.is_file():
            raise FileNotFoundError(f"Raw data file missing: {target}")
        data = target.read_bytes()
        if len(data) != self.bytes_size:
            raise ValueError(f"Raw file size mismatch for {target}: expected {self.bytes_size}, got {len(data)}")
        actual = hashlib.sha256(data).hexdigest()
        if actual != self.sha256:
            raise ValueError(f"Raw file SHA-256 mismatch for {target}: expected {self.sha256}, got {actual}")
        if check_read_only or self.read_only_enforced:
            mode = os.stat(target).st_mode
            if mode & stat.S_IWUSR:
                raise PermissionError(f"Raw data file is writable despite read_only_enforced=True: {target}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_url": self.source_url,
            "downloaded_at": self.downloaded_at,
            "sha256": self.sha256,
            "file_format": self.file_format,
            "local_path": self.local_path,
            "bytes_size": self.bytes_size,
            "data_dictionary_path": self.data_dictionary_path,
            "read_only_enforced": self.read_only_enforced,
        }


def source_identifier(name: str, raw: Any) -> str:
    value = str(raw or "").strip().casefold()
    if name == "doi":
        return re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", value)
    if name == "pmid":
        link = re.fullmatch(r"(?:pmid\s*:?\s*|https?://pubmed\.ncbi\.nlm\.nih\.gov/)(\d+)/?", value)
        return link[1] if link else value
    if name == "pmcid":
        pmc = re.fullmatch(r"(?:pmcid\s*:?\s*)?(?:pmc)?(\d+)", value)
        return "pmc" + pmc[1] if pmc else value
    return value


def usable_identifiers(ids: dict[str, str]) -> dict[str, str]:
    """Filter placeholders for matching. Syntax alone never verifies the article."""
    patterns = {"doi": r"10\.[0-9]+(?:\.[0-9]+)*/\S+", "pmid": r"[1-9][0-9]*", "pmcid": r"pmc[1-9][0-9]*"}
    return {k: value for k, value in ids.items() if k in patterns and isinstance(value, str) and re.fullmatch(patterns[k], value)}


def source_identifiers(row: dict[str, Any], *, constraint: bool = False) -> dict[str, str]:
    """Read explicit bibliographic identities for matching only, not as verification flags."""
    # Validate the raw observation before string conversion or placeholder filtering.
    for label in ("doi", "pmid", "pmcid", "doi_or_pmid"):
        value = row.get(label)
        if value is None or (type(value) is int and value > 0 and label != "doi"):
            continue
        if not isinstance(value, str):
            raise ValueError(f"Invalid type in bibliographic {label}")
        if not _visible_id(value):
            raise ValueError(f"Ambiguous characters in bibliographic {label}")
    ids = {key: source_identifier(key, row.get(key)) for key in ("doi", "pmid", "pmcid")}
    aliases = row.get("aliases", [])
    if not isinstance(aliases, list):
        raise ValueError("Invalid bibliographic aliases")
    # A bare numeric local ID or alias stays opaque. A numeric doi_or_pmid is explicit.
    mixed = str(row.get("doi_or_pmid") or "").strip()
    # A legacy text-only label asserts no external number. Its warning is
    # still binding. Validate a numbered field on its own, before any alias.
    require_mixed = constraint and any(c.isdecimal() for c in mixed)
    for pos, legacy in enumerate(("PMID" + mixed if mixed.isdigit() else mixed, row.get("source_id"), *aliases)):
        if not legacy or str(legacy).strip().isdigit():
            continue
        for key, pattern in (("doi", r"10\.\S+/\S+"), ("pmid", r"\d+"), ("pmcid", r"pmc\d+")):
            value = source_identifier(key, legacy)
            if re.fullmatch(pattern, value):
                if ids[key] and ids[key] != value:
                    raise ValueError(f"Conflicting {key.upper()} in bibliographic source")
                ids[key] = value
                if pos == 0:
                    require_mixed = False
    result = {k: v for k, v in ids.items() if v}
    if require_mixed or (constraint and usable_identifiers(result) != result):
        raise ValueError("Invalid bibliographic identifier on a retained association or publication alert")
    return result


def check_source_identity(previous: dict[str, Any], current: dict[str, Any]) -> None:
    """Do not let a reused local ID transfer a review between different papers."""
    left, right = source_identifiers(previous), source_identifiers(current)
    for key in left.keys() & right.keys():
        if left[key] != right[key]:
            raise ValueError(f"Conflicting {key.upper()} for the same bibliographic source")
    old, new = (row.get("fulltext_sha256") for row in (previous, current))
    if old and new and old != new:
        raise ValueError("Full text changed. Recheck the original and its review.")


# Non-printable categories cover controls and format characters. These are the
# remaining printable Default_Ignorable_Code_Point ranges in Unicode 15.1
# (DerivedCoreProperties.txt) plus the blank braille pattern.
_INVISIBLE_ID = re.compile(r"[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]")


def _visible_id(text: str) -> bool:
    return text.isprintable() and unicodedata.is_normalized("NFC", text) and not _INVISIBLE_ID.search(text)


def bind_source(index: dict[tuple[str, str], str], row: dict[str, Any], *, constraint: bool = False) -> str:
    """Resolve IDs and declared aliases before merging. The caller still verifies each fact."""
    key, aliases = row.get("source_id"), row.get("aliases", [])
    def clear_name(value: Any) -> TypeGuard[str]:
        return isinstance(value, str) and bool(value) and value == value.strip() and _visible_id(value)

    if not clear_name(key) or not isinstance(aliases, list) or not all(map(clear_name, aliases)):
        raise ValueError("Missing or invalid bibliographic source ID or alias")
    facts = [("source_id", a) for a in (key, *aliases)]
    identifiers = usable_identifiers(source_identifiers(row, constraint=constraint or bool(row.get("publication_alerts"))))
    facts.extend(identifiers.items())
    matches = {index[f] for f in facts if f in index}
    if len(matches) > 1:
        raise ValueError(f"Conflicting bibliographic identities for {key}")
    canonical = next(iter(matches), key)
    # Keep the reverse constraints through sparse supplements, aliases and review
    # rows. Validate the entire binding before adding any key to the index.
    constraints = {("bound:" + kind, canonical): value for kind, value in identifiers.items()}
    for pair, value in constraints.items():
        if pair in index and index[pair] != value:
            kind = pair[0].removeprefix("bound:").upper()
            raise ValueError(f"Conflicting {kind} for the same bibliographic source")
    index.update(constraints)
    for fact in facts:
        index[fact] = canonical
    return canonical


def merge_source(previous: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """Never let a sparse supplement erase a source identity or a publication alert."""
    check_source_identity(previous, current)
    merged = {**previous, **current}
    alias = previous.get("source_id") and current.get("source_id") not in (None, previous["source_id"])
    if alias:
        for name in ("source_id", "metadata_verified", "fulltext_fetched"):
            if name in previous:
                merged[name] = previous[name]
            else:
                merged.pop(name, None)
    for key in ("doi", "pmid", "pmcid", "fulltext_sha256", "fulltext_file"):
        if previous.get(key) and not current.get(key):
            merged[key] = previous[key]
    # A reading is a single observation: reviewer decision, exact bytes and location.
    # Merging bibliographic facts must never assemble it out of unrelated partial rows.
    owner = previous if previous and (alias or "fulltext_read" not in current) else current
    for name in ("fulltext_read", "claim_supported", "source_location", "evidence_location", "human_read"):
        if name in owner:
            merged[name] = owner[name]
        else:
            merged.pop(name, None)
    # Supplemental identifiers cannot retroactively identify an otherwise
    # anonymous reading, just as a later hash cannot bind it to an original.
    if merged.get("fulltext_sha256") and (owner.get("fulltext_sha256") != merged["fulltext_sha256"]
                                          or not usable_identifiers(source_identifiers(owner))):
        for name in ("fulltext_read", "claim_supported", "human_read"):
            if name in merged:
                merged[name] = False
    if not alias and current.get("claim_supported") is False:
        merged["claim_supported"] = False
    alerts = []
    for record in (previous, current):
        entries = record.get("publication_alerts", [])
        if not isinstance(entries, list) or not all(isinstance(x, str) and x.strip() for x in entries):
            raise ValueError("Invalid publication alerts")
        alerts.extend(entries)
    if alerts:
        merged["publication_alerts"] = sorted(set(alerts))
    return merged


def _link_witnesses(index: dict[tuple[str, str], str], rows: list[dict[str, Any]],
                    notices: list[dict[str, Any]], articles: list[dict[str, Any]], complete: bool,
                    orphans: tuple[tuple[str, str, str], ...] = ()) -> None:
    """Collect connected negative evidence before deciding any reading. No status is copied."""
    fields = ("source_id", "doi", "pmid", "pmcid", "doi_or_pmid")
    witnesses = [{k: row.get(k) for k in fields} for row in rows] + notices + articles
    adjacent: dict[tuple[str, str], list[int]] = {}
    facts: list[list[tuple[str, str]]] = []
    for n, row in enumerate(witnesses):
        if not isinstance(row, dict):
            raise ValueError("Invalid bibliographic witness")
        tokens: dict[tuple[str, str], str] = {}
        # A witness is itself an identity assertion. Do not turn a malformed
        # link into absence of a notice, even if the notice is on a different row.
        bind_source(tokens, row, constraint=True)
        pairs = [p for p in tokens if not p[0].startswith("bound:")]
        facts.append(pairs)
        for pair in pairs:
            adjacent.setdefault(pair, []).append(n)
    # Only the caller scanning *undeclared* XML files supplies these headers.
    # A broken field cannot conceal another ID on the same connected header.
    for group, kind, value in orphans:
        n = len(witnesses)
        witnesses.append({"source_id": group, kind: value})
        pairs = [("source_id", group), (kind, source_identifier(kind, value))]
        facts.append(pairs)
        for pair in pairs:
            adjacent.setdefault(pair, []).append(n)
    seen: set[int] = set()

    def expand(pending: list[tuple[str, str]]) -> None:
        while pending:
            for n in adjacent.pop(pending.pop(), []):
                if n not in seen:
                    bind_source(index, witnesses[n], constraint=True)
                    seen.add(n)
                    pending.extend(facts[n])

    expand(list(index))
    if complete:  # The full index must also report unrelated malformed components.
        for pair in list(adjacent):
            expand([pair])


def location_key(value: str) -> str:
    """Conservative collision check only. Never transfer positive support between locations."""
    label = " ".join(unicodedata.normalize("NFKC", value).casefold().split())
    return re.sub(r" *([.:,]) *|(?<=[a-z]) +(?=[0-9])", r"\1", label)


def across_reviews(records: dict[str, dict[str, Any]], index: dict[tuple[str, str], str],
                   rows: list[dict[str, Any]], notices: list[dict[str, Any]],
                   *, readings: list[dict[str, Any]], articles: list[dict[str, Any]],
                   originals: dict[str, dict[str, Any]], complete: bool = False,
                   orphans: tuple[tuple[str, str, str], ...] = (), claim_source: str | None = None) -> dict[str, dict[str, Any]]:
    """Retain all warnings across aliases. Reading judgments remain bound to their exact local ID."""
    reviews: dict[str, dict[str, Any]] = {}
    _link_witnesses(index, rows, notices, articles, complete, orphans)
    # A malformed observation can break either direction of the link. Check
    # the original observations, before relying on a successful notice match.
    bound_names = {owner for kind, owner in index if kind.startswith("bound:")}
    if claim_source is not None:
        # The claim itself defines a target, even when it has no usable number.
        bound_names.add(index["source_id", claim_source])
    bound_names.update(index["source_id", r["source_id"]] for r in [*rows, *notices, *readings]
                       if r.get("publication_alerts") and ("source_id", r["source_id"]) in index)
    for item in readings:
        if index["source_id", item["source_id"]] in bound_names:
            source_identifiers(item, constraint=True)
    for row in rows:
        key = row.get("source_id")
        if not isinstance(key, str) or not key.strip() or key in reviews:
            raise ValueError("Duplicate review for one source or missing source ID")
        reviews[key] = dict(row)
        canonical = bind_source(index, {k: row.get(k) for k in ("source_id", "doi", "pmid", "pmcid", "doi_or_pmid")}, constraint=True)
        if canonical in records:
            check_source_identity(records[canonical], row)
    warnings: dict[str, set[str]] = {}
    for key, row in list(reviews.items()):
        canonical = index["source_id", key]
        warnings.setdefault(canonical, set()).update(review_alerts({}, row))
        if canonical != key:
            # A negative judgment vetoes stale support. Never copy an alias's positive judgment.
            for flag in ("fulltext_read", "claim_supported"):
                if flag in row and str(row[flag]).strip().lower() not in ("true", "yes", "1"):
                    reviews.setdefault(canonical, {"source_id": canonical})[flag] = "False"
    # Keep the reading's own identifiers separate from today's merged record.
    # A newer supplement may establish retrieval, but cannot identify the old review.
    owners = {r["source_id"]: r for r in readings if "fulltext_read" in r}
    owners.update((k, r) for k, r in reviews.items() if "fulltext_read" in r)
    for key, owner in owners.items():
        original = originals.get(str(owner.get("fulltext_sha256") or ""))
        if original is None or key not in records:
            continue
        ids = usable_identifiers(source_identifiers(owner))
        if not ids.items() & usable_identifiers(source_identifiers(original)).items():
            reviews.setdefault(key, {"source_id": key}).update(fulltext_read="False", claim_supported="False")
    # The merged row alone cannot tell us that another alias explicitly
    # disagreed about the same passage. A default unread row is not a review.
    for item in readings:
        if item.get("fulltext_read") is not True or item.get("claim_supported") is not False:
            continue
        canonical = index["source_id", item["source_id"]]
        record = records.get(canonical, {})
        review = reviews.get(canonical, {})
        active = review if "fulltext_read" in review else record
        location = item.get("evidence_location") or item.get("source_location")
        chosen = active.get("evidence_location") or active.get("source_location")
        if (item.get("fulltext_sha256") and item["fulltext_sha256"] == active.get("fulltext_sha256")
                and isinstance(location, str) and location.strip() and isinstance(chosen, str)
                and location_key(location) == location_key(chosen)):
            reviews.setdefault(canonical, {"source_id": canonical})["claim_supported"] = "False"
    for note in notices:
        if not isinstance(note, dict) or not note.get("publication_alerts"):
            raise ValueError("Invalid publication notice")
        canonical = bind_source(index, note)
        warnings.setdefault(canonical, set()).update(merge_source({}, note)["publication_alerts"])
    for key, alerts in warnings.items():
        if not alerts:
            continue
        if key in records:
            records[key]["publication_alerts"] = sorted(alerts.union(records[key].get("publication_alerts", [])))
        else:
            # An empty refresh can leave an XML and local claims but no current bibliography.
            reviews.setdefault(key, {"source_id": key})["publication_alerts"] = " | ".join(sorted(alerts))
    return reviews


def review_alerts(record: dict[str, Any], review: dict[str, Any]) -> list[str]:
    """A review matrix uses a delimited CSV cell, never a replacement for provider alerts."""
    alerts = record.get("publication_alerts", [])
    cell = review.get("publication_alerts") or ""
    if not isinstance(alerts, list) or not isinstance(cell, str):
        raise ValueError("Invalid publication alerts")
    return sorted(set(alerts).union(x.strip() for x in cell.split(" | ") if x.strip()))


def source_state(record: dict[str, Any], review: dict[str, Any] | None = None, *,
                 fetched: bool = False, versions: set[str] | None = None) -> EvidenceState:
    """Normalize legacy declarations conservatively. Only a CSV review may encode booleans as text."""
    review = review or {}
    check_source_identity(record, review)
    if review.get("source_id") and review["source_id"] != record.get("source_id"):
        raise ValueError("A reading cannot be reassigned to a bibliographic alias")

    def flag(key: str) -> bool:
        if key in review:
            return str(review[key]).strip().lower() in ("true", "1", "yes")
        return record.get(key) is True

    reading = review if "fulltext_read" in review else record
    location = reading.get("evidence_location") or reading.get("source_location")
    location = location.strip() if isinstance(location, str) else ""
    bound = bool(SHA256_RE.fullmatch(str(reading.get("fulltext_sha256") or "")))
    if versions is not None:
        fetched = bool(versions)
        bound = bound and reading["fulltext_sha256"] in versions
    # A historical fetched flag alone is not evidence of the bytes being reviewed now.
    read = fetched and flag("fulltext_read") and bound
    usable = not record.get("publication_alerts") and not review.get("publication_alerts")
    supported = ("claim_supported" in reading and flag("claim_supported")
                 and (reading is review or reading.get("claim_supported") is True))
    if reading is record and any(review.get(k) for k in ("source_location", "evidence_location")):
        supported = False
    return EvidenceState(source_id=str(record.get("source_id") or "local"),
                         metadata_verified=flag("metadata_verified"), fulltext_fetched=fetched,
                         fulltext_read=read, claim_supported=usable and read and bool(location) and supported,
                         source_location=location)
