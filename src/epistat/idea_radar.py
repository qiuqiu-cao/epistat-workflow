"""Multi-source prior-art, active-work radar, citation snowballing, and local facet-collision audit.

All network queries use free public metadata/registry/grant/code endpoints (no API keys,
no private manuscript upload, no external LLM calls). All overlap and proximity scoring
runs locally offline. Retrieval or low overlap NEVER establishes novelty, full-text
reading, claim support, or scientific approval.
"""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
from datetime import date, datetime, timedelta
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import tempfile
import time
from urllib.parse import parse_qsl, urlparse
import xml.etree.ElementTree as ET

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from . import core, isolation
from .literature import EUTILS, parse_pubmed

ALL_SOURCES = (
    "pubmed",
    "openalex",
    "europe_pmc",
    "arxiv",
    "clinicaltrials",
    "osf",
    "nih_reporter",
    "github",
    "r_universe",
    "local_studies",
)
PUBLIC_SOURCES = tuple(s for s in ALL_SOURCES if s != "local_studies")
# Europe PMC is available via `--sources all` or explicit opt-in due to occasional >15s EBI latency.
DEFAULT_SOURCES = (
    "pubmed",
    "openalex",
    "arxiv",
    "clinicaltrials",
    "osf",
    "nih_reporter",
    "github",
    "r_universe",
)
# Fast high-signal channels for Mode 1 Thinking Studio silent collision checks (skips slow OSF substring probes by default).
QUICK_SOURCES = (
    "pubmed",
    "openalex",
    "arxiv",
    "clinicaltrials",
    "nih_reporter",
    "github",
    "r_universe",
)
EXTERNAL_LANES = ("peer_reviewed", "preprint", "registered_protocol", "active_code")
ALL_LANES = (*EXTERNAL_LANES, "internal_study")
LANE_COVERAGE_KEYS = (
    "peer_reviewed",
    "preprint",
    "registered_protocol",
    "active_code",
    "internal_prior_studies",
)
SOURCE_COVERED_LANES = {
    "pubmed": ("peer_reviewed",),
    "openalex": ("peer_reviewed", "preprint"),
    "europe_pmc": ("peer_reviewed", "preprint"),
    "arxiv": ("preprint",),
    "clinicaltrials": ("registered_protocol",),
    "osf": ("registered_protocol", "preprint"),
    "nih_reporter": ("registered_protocol",),
    "github": ("active_code",),
    "r_universe": ("active_code",),
    "local_studies": ("internal_prior_studies",),
    "openalex_snowball": ("peer_reviewed", "preprint"),
}
QUERY_ANGLES = frozenset({
    "exact_core",
    "method_domain_stripped",
    "estimand_failure_mode",
    "active_work_scoop",
    "simple_baseline_falsifier",
    "exploratory",
    "targeted_followup",
})
FACET_KEYS = (
    "problem",
    "population_domain",
    "estimand",
    "assumption_or_failure_mode",
    "method_mechanism",
    "evaluation_regime",
)

KNOWN_PREPRINT_SERVERS = (
    "medrxiv",
    "biorxiv",
    "arxiv",
    "research square",
    "ssrn",
    "osf preprints",
    "preprints.org",
    "chemrxiv",
    "techrxiv",
    "psyarxiv",
    "socarxiv",
    "eartharxiv",
    "authorea",
)

STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "between", "by", "can", "do",
    "does", "for", "from", "has", "have", "how", "in", "into", "is", "it",
    "its", "may", "not", "of", "on", "or", "our", "per", "study", "studies",
    "that", "the", "their", "these", "this", "to", "under", "use", "using",
    "used", "via", "we", "what", "when", "where", "which", "while", "with",
    "without", "analysis", "based", "data", "effect", "effects", "model",
    "models", "method", "methods", "new", "novel", "paper", "results",
    "approach", "framework", "evaluation", "assessment",
    "non", "multi", "sub", "pre", "post",
})

DEFAULT_DOMAIN_STRIP_TERMS = frozenset({
    "nhanes", "cfps", "charls", "ukbiobank", "ukb", "uk", "biobank", "mimic", "brfss",
    "chns", "clhls", "hrs", "share", "elsa", "framingham", "seer", "nhis", "meps",
    "diabetes", "hypertension", "depression", "obesity", "cancer", "stroke",
    "cardiovascular", "asthma", "copd", "covid", "sars", "influenza", "ili",
    "hba1c", "sbp", "dbp", "bmi", "bp", "glucose", "cholesterol", "waist",
    "children", "child", "pediatric", "adolescent", "adult", "adults",
    "elderly", "geriatric", "older", "pregnant", "women", "men", "us",
    "usa", "united", "states", "china", "chinese", "american", "national",
    "2015", "2016", "2017", "2018", "2019", "2020", "2021", "2022", "2023",
    "2024", "2025", "2026", "2027", "2028",
    "糖尿病", "高血压", "抑郁", "肥胖", "癌症", "脑卒中", "心血管", "哮喘",
    "糖化血红蛋白", "收缩压", "舒张压", "儿童", "青少年", "成年人", "老年人", "孕妇",
    "中国", "美国", "全国",
})

ACTIVE_TRIAL_STATUSES = frozenset({
    "RECRUITING",
    "NOT_YET_RECRUITING",
    "ACTIVE_NOT_RECRUITING",
    "ENROLLING_BY_INVITATION",
    "AVAILABLE",
})

# Transparent keyword-heuristic taxonomy for crowding heatmap triage (NOT scientific coding).
CROWDING_TAXONOMY = {
    "design": {
        "complex_survey": ("survey", "nhanes", "sampling weight", "psu", "stratum", "strata", "complex sampling", "raking"),
        "cohort_longitudinal": ("cohort", "longitudinal", "panel", "follow-up", "prospective", "trajectory", "charls", "cfps"),
        "rct_trial": ("randomized", "clinical trial", "rct", "placebo", "intervention arm"),
        "ehr_clinical": ("electronic health record", "ehr", "hospital", "icu", "mimic", "claims"),
        "simulation_methodology": ("simulation", "monte carlo", "asymptotic", "estimator", "finite population", "bootstrap"),
    },
    "estimand": {
        "association_regression": ("regression", "linear projection", "odds ratio", "association", "slope", "coefficient"),
        "risk_prediction_screening": ("prediction", "screening", "risk model", "auc", "risk calibration", "model calibration", "calibration slope", "brier score", "discrimination", "classifier"),
        "causal_effect": ("causal", "average treatment effect", "propensity", "inverse probability", "iptw", "target trial", "counterfactual"),
        "prevalence_threshold": ("prevalence", "threshold", "cutoff", "classification", "percentile", "centile", "reference curve"),
        "survival_time_to_event": ("survival", "cox", "hazard", "censoring", "competing risk", "time-to-event"),
    },
    "failure_mode": {
        "missing_data_imputation": ("imputation", "missing data", "missingness", "mnar", "mar", "mice", "fcs"),
        "nonresponse_weighting": ("nonresponse", "non-response", "weighting", "raking", "post-stratification", "auxiliary margin"),
        "measurement_bridge": ("bridging", "device calibration", "offset calibration", "cross-calibration", "oscillometric", "auscultatory", "assay change", "measurement error", "protocol change"),
        "distribution_shift": ("shift", "transportability", "generalizability", "external validation", "deployment"),
        "small_cluster_variance_df": ("degrees of freedom", "variance estimation", "coverage", "confidence interval", "few clusters", "sparse psu"),
        "fairness_subgroup": ("fairness", "disparity", "subgroup", "equity", "heterogeneity"),
    },
}


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _write_new_bytes(path: Path, payload: bytes) -> dict:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(payload)
    return {
        "path": path.name,
        "sha256": _sha256_bytes(payload),
        "bytes": len(payload),
        "format": path.suffix.lstrip("."),
    }


def _write_new_json(path: Path, value) -> dict:
    payload = (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    return _write_new_bytes(path, payload)


def _write_new_text(path: Path, text: str) -> dict:
    return _write_new_bytes(path, text.encode("utf-8"))


def _clean_text(value) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())


def _normalize_doi(value) -> str:
    text = _clean_text(value).lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "doi:"):
        if text.startswith(prefix):
            text = text[len(prefix):]
    return text.strip()


def _normalize_title(value) -> str:
    text = _clean_text(value).lower()
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", text)


def _parse_year(value) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value if 1800 <= value <= 2100 else None
    text = _clean_text(value)
    match = re.search(r"\b(19\d{2}|20\d{2})\b", text)
    return int(match.group(1)) if match else None


def _parse_date_with_precision(value) -> tuple[date | None, str]:
    text = _clean_text(value)
    match = re.match(r"^(\d{4})-(\d{2})-(\d{2})", text)
    if match:
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3))), "day"
        except ValueError:
            return None, "unknown"
    match = re.match(r"^(\d{4})-(\d{2})", text)
    if match:
        try:
            return date(int(match.group(1)), int(match.group(2)), 1), "month"
        except ValueError:
            return None, "unknown"
    year = _parse_year(text)
    if year:
        return date(year, 1, 1), "year"
    return None, "unknown"


def _strip_pubmed_syntax(query: str) -> str:
    """Remove PubMed field tags and Boolean noise before querying non-PubMed APIs."""
    text = re.sub(r"\[[^\]]+\]", " ", _clean_text(query))
    text = re.sub(r"\b(?:AND|OR|NOT)\b", " ", text)
    text = re.sub(r'["()]+', " ", text)
    return _clean_text(text)


def _reconstruct_openalex_abstract(inverted_index) -> str:
    if not isinstance(inverted_index, dict) or not inverted_index:
        return ""
    pairs = []
    for word, positions in inverted_index.items():
        if not isinstance(word, str) or not isinstance(positions, list):
            continue
        for pos in positions:
            if isinstance(pos, int) and pos >= 0:
                pairs.append((pos, word))
    if not pairs:
        return ""
    pairs.sort(key=lambda item: item[0])
    return _clean_text(" ".join(word for _, word in pairs))


def _tokenize(text: str) -> list[str]:
    """Extract lowercase ASCII sub-tokens (splitting hyphens/underscores/slashes) + CJK bigrams."""
    cleaned = _clean_text(text).lower()
    if not cleaned:
        return []
    tokens: list[str] = []
    # Split on non-alphanumeric so 'survey-raking-mi' and 'non-nested' emit component words.
    for word in re.findall(r"[a-z0-9]{2,}", cleaned):
        if word not in STOPWORDS and not word.isdigit():
            tokens.append(word)
    for chunk in re.findall(r"[\u4e00-\u9fff]+", cleaned):
        if len(chunk) == 1:
            tokens.append(chunk)
        else:
            for i in range(len(chunk) - 1):
                tokens.append(chunk[i : i + 2])
    return tokens


def _strip_domain_from_text(text: str, extra_strip: set[str] | None = None) -> str:
    """Remove common dataset/disease/cohort tokens while retaining methodological prose."""
    banned = set(DEFAULT_DOMAIN_STRIP_TERMS)
    if extra_strip:
        banned.update(t.lower() for t in extra_strip)
    out = _clean_text(text)
    for term in sorted(banned, key=len, reverse=True):
        if re.search(r"[\u4e00-\u9fff]", term):
            out = re.sub(re.escape(term), " ", out, flags=re.IGNORECASE)
        else:
            out = re.sub(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", " ", out, flags=re.IGNORECASE)
    return _clean_text(out)


def _distinctive_terms(text: str, *, strip_domain: bool = False, extra_strip: set[str] | None = None, limit: int = 8) -> list[str]:
    cleaned = _strip_pubmed_syntax(text)
    if strip_domain:
        cleaned = _strip_domain_from_text(cleaned, extra_strip=extra_strip)
    banned = set(STOPWORDS)
    if strip_domain:
        banned.update(DEFAULT_DOMAIN_STRIP_TERMS)
    if extra_strip:
        banned.update(t.lower() for t in extra_strip)
    seen: list[str] = []
    for word in re.findall(r"[a-z0-9]{2,}|[\u4e00-\u9fff]{2,}", cleaned.lower()):
        if word in banned or word.isdigit():
            continue
        if word not in seen:
            seen.append(word)
        if len(seen) >= limit:
            break
    return seen


def _extract_arxiv_id(raw_id: str) -> str:
    text = _clean_text(raw_id)
    match = re.search(r"arxiv\.org/abs/([^\s/?#]+)", text, re.IGNORECASE)
    value = match.group(1) if match else text
    if "arxiv.org/api/errors" in value.lower() or "://" in value:
        return ""
    return re.sub(r"v\d+$", "", value, flags=re.IGNORECASE)


def _positive_int(value, name: str, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must not exceed {maximum}")
    return value


def _ps_escape(text: str) -> str:
    """Escape characters that PowerShell double-quoted strings interpret."""
    return text.replace("`", "``").replace('"', '`"').replace("$", "`$")


def _default_session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = "epistat-workflow/0.2 public-bibliographic-research"
    retry = Retry(
        total=2,
        backoff_factor=1.0,
        status_forcelist=[429, 502, 503, 504],
        respect_retry_after_header=True,
        allowed_methods=["GET", "POST"],
    )
    adapter = HTTPAdapter(max_retries=retry)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    return s


class _RadarRequester:
    """Host-throttled HTTP client persisting every raw response with SHA-256."""

    def __init__(self, transport, raw_dir: Path, timeout: float, min_interval: float):
        self.transport = transport
        self.raw_dir = raw_dir
        self.timeout = timeout
        self.min_interval = min_interval
        self.last_by_host: dict[str, float] = {}
        self.logs: list[dict] = []
        self.artifacts: list[dict] = []

    def _throttle(self, url: str):
        host = urlparse(url).netloc.lower() or url
        last = self.last_by_host.get(host)
        if last is not None and self.min_interval > 0:
            delay = self.min_interval - (time.monotonic() - last)
            if delay > 0:
                time.sleep(delay)
        self.last_by_host[host] = time.monotonic()

    def request(
        self,
        method: str,
        source: str,
        url: str,
        *,
        params: dict | None = None,
        json_body: dict | None = None,
        suffix: str = "json",
        headers: dict | None = None,
    ):
        self._throttle(url)
        seq = len(self.logs) + 1
        entry = {
            "sequence": seq,
            "method": method,
            "source": source,
            "requested_at": core.now(),
            "api_source": url,
            "parameters": params if params is not None else json_body,
            "response_url": None,
            "http_status": None,
            "status": "requested",
        }
        self.logs.append(entry)
        try:
            if method == "POST":
                response = self.transport.post(
                    url,
                    json=json_body,
                    headers=headers,
                    timeout=self.timeout,
                    allow_redirects=True,
                )
            else:
                response = self.transport.get(
                    url,
                    params=params,
                    headers=headers,
                    timeout=self.timeout,
                    allow_redirects=True,
                )
        except requests.RequestException as exc:
            entry.update(
                status="transport_failed",
                error=f"{type(exc).__name__}: {exc}",
                finished_at=core.now(),
            )
            return entry, None, entry["error"]

        entry.update(
            response_url=getattr(response, "url", url),
            http_status=response.status_code,
            finished_at=core.now(),
            content_type=(getattr(response, "headers", {}) or {}).get("Content-Type", ""),
        )
        filename = f"{seq:04d}_{source}.{suffix}"
        artifact = _write_new_bytes(self.raw_dir / filename, response.content)
        rel = f"raw/{filename}"
        artifact.update(
            path=rel,
            source=source,
            api_source=url,
            response_url=entry["response_url"],
            retrieved_at=entry["finished_at"],
            parameters=entry["parameters"],
            http_status=response.status_code,
        )
        self.artifacts.append(artifact)
        entry["raw_response"] = rel
        entry["sha256"] = artifact["sha256"]
        try:
            response.raise_for_status()
            if not 200 <= response.status_code < 300:
                raise requests.HTTPError(f"Unexpected HTTP {response.status_code}")
        except requests.RequestException as exc:
            entry.update(status="http_failed", error=f"{type(exc).__name__}: {exc}")
            return entry, None, entry["error"]
        entry["status"] = "received"
        return entry, response.content, None

    def get(self, source: str, url: str, params: dict, suffix: str, *, headers: dict | None = None):
        return self.request("GET", source, url, params=params, suffix=suffix, headers=headers)

    def post_json(self, source: str, url: str, json_body: dict, suffix: str = "json", *, headers: dict | None = None):
        return self.request("POST", source, url, json_body=json_body, suffix=suffix, headers=headers)


def _make_record(
    *,
    source: str,
    lane: str,
    title: str,
    abstract: str,
    year: int | None,
    published_date: str,
    updated_date: str,
    url: str,
    doi: str = "",
    pmid: str = "",
    arxiv_id: str = "",
    nct_id: str = "",
    osf_id: str = "",
    nih_project_num: str = "",
    repo_full_name: str = "",
    r_package: str = "",
    venue_or_registry: str = "",
    publication_type: str = "",
    status_note: str = "",
    cited_by_count: int | None = None,
    active_hint: bool = False,
    date_precision: str | None = None,
    raw_artifact: dict | None = None,
    metadata_status: str = "UNVERIFIED",
) -> dict:
    _, inferred_prec = _parse_date_with_precision(published_date or (str(year) if year else ""))
    return {
        "lane": lane,
        "lanes": [lane],
        "sources": [source],
        "title": _clean_text(title),
        "abstract": _clean_text(abstract),
        "year": year,
        "published_date": _clean_text(published_date),
        "updated_date": _clean_text(updated_date),
        "date_precision": date_precision or inferred_prec,
        "url": _clean_text(url),
        "doi": _normalize_doi(doi),
        "pmid": _clean_text(pmid),
        "arxiv_id": _extract_arxiv_id(arxiv_id) if arxiv_id else "",
        "nct_id": _clean_text(nct_id).upper(),
        "osf_id": _clean_text(osf_id),
        "nih_project_num": _clean_text(nih_project_num).upper(),
        "repo_full_name": _clean_text(repo_full_name),
        "r_package": _clean_text(r_package),
        "venue_or_registry": _clean_text(venue_or_registry),
        "publication_type": _clean_text(publication_type) or lane,
        "status_note": _clean_text(status_note),
        "cited_by_count": cited_by_count,
        "active_hint": bool(active_hint),
        "metadata_status": metadata_status,
        "reading_scope": "metadata_only",
        "fulltext_read": False,
        "claim_supported": False,
        "novelty_status": "UNVERIFIED",
        "raw_artifacts": [raw_artifact] if raw_artifact else [],
    }


def _scan_pubmed(requester: _RadarRequester, query: str, limit: int) -> tuple[list[dict], dict]:
    eff_limit = min(limit, 100)
    params = {
        "db": "pubmed",
        "term": query,
        "retmode": "json",
        "retmax": eff_limit,
        "sort": "pub_date",
        "tool": "epistat",
    }
    entry, body, error = requester.get("pubmed_esearch", EUTILS + "esearch.fcgi", params, "json")
    info = {
        "source": "pubmed",
        "lane": "peer_reviewed",
        "covered_lanes": ["peer_reviewed"],
        "query": query,
        "status": "failed",
        "total_hits": None,
        "returned_records": 0,
        "truncated": False,
        "gaps": [],
        "raw_responses": [entry["raw_response"]] if entry.get("raw_response") else [],
        "primary_raw_response": entry.get("raw_response"),
    }
    if error:
        info["gaps"].append(f"PubMed ESearch failed: {error}")
        return [], info
    try:
        payload = core.strict_json(body)
        if not isinstance(payload, dict) or not isinstance(payload.get("esearchresult"), dict):
            raise ValueError("Expected esearchresult JSON object")
        es = payload["esearchresult"]
        if payload.get("error") or es.get("ERROR") or es.get("error"):
            raise ValueError(f"PubMed query error: {payload.get('error') or es.get('ERROR') or es.get('error')}")
        errlist = es.get("errorlist")
        if errlist is not None:
            if not isinstance(errlist, dict):
                raise ValueError(f"PubMed query error: {errlist}")
            fields_not_found = errlist.get("fieldsnotfound") or []
            if fields_not_found:
                raise ValueError(f"PubMed field syntax error (fieldsnotfound): {fields_not_found}")
            phrases_not_found = errlist.get("phrasesnotfound") or []
            if phrases_not_found:
                info["gaps"].append(
                    "PubMed phrasesnotfound (not in index): " + ", ".join(str(x) for x in phrases_not_found[:10])
                )
        if not str(es["count"]).isdecimal() or not isinstance(es.get("idlist"), list):
            raise ValueError("Invalid PubMed count or identifier list")
        total = int(es["count"])
        ids = [str(x) for x in es["idlist"]]
        if (len(ids) != min(total, eff_limit) or len(set(ids)) != len(ids)
                or not all(re.fullmatch(r"[1-9][0-9]*", x) for x in ids)):
            raise ValueError("PubMed search returned missing, duplicate or invalid identifiers")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        entry.update(status="parse_failed", error=str(exc))
        info["gaps"].append(f"PubMed ESearch parse failed: {exc}")
        return [], info
    info["total_hits"] = total
    info["truncated"] = total > len(ids)
    if info["truncated"]:
        info["gaps"].append(f"PubMed returned {len(ids)} of {total} hits (effective limit={eff_limit}).")
    if not ids:
        info["status"] = "partial" if info["gaps"] else "complete"
        return [], info

    f_params = {"db": "pubmed", "id": ",".join(ids), "retmode": "xml", "tool": "epistat"}
    f_entry, f_body, f_error = requester.get("pubmed_efetch", EUTILS + "efetch.fcgi", f_params, "xml")
    if f_entry.get("raw_response"):
        info["raw_responses"].append(f_entry["raw_response"])
        info["primary_raw_response"] = f_entry["raw_response"]
    if f_error:
        info["status"] = "partial"
        info["gaps"].append(f"PubMed EFetch failed: {f_error}")
        return [], info
    try:
        parsed = parse_pubmed(f_body)
    except (ET.ParseError, ValueError, AttributeError) as exc:
        f_entry.update(status="parse_failed", error=str(exc))
        info["status"] = "partial"
        info["gaps"].append(f"PubMed EFetch XML parse failed: {exc}")
        return [], info

    raw_ref = {"source": "pubmed", "raw_path": f_entry["raw_response"], "sha256": f_entry["sha256"]}
    records = []
    seen = set()
    for item in parsed:
        if item["pmid"] not in ids or item["pmid"] in seen or not item["metadata_verified"]:
            info["gaps"].append("Unexpected, missing-title or duplicate PubMed result excluded")
            continue
        seen.add(item["pmid"])
        pub_types = [t.lower() for t in item.get("publication_types", [])]
        is_preprint = any("preprint" in t for t in pub_types)
        records.append(_make_record(
            source="pubmed",
            lane="preprint" if is_preprint else "peer_reviewed",
            title=item.get("title", ""),
            abstract=item.get("abstract", ""),
            year=_parse_year(item.get("year")),
            published_date=item.get("published_date") or str(_parse_year(item.get("year")) or ""),
            updated_date="",
            date_precision=item.get("date_precision"),
            url=item.get("url", ""),
            doi=item.get("doi", ""),
            pmid=item.get("pmid", ""),
            venue_or_registry=item.get("journal", ""),
            publication_type="preprint" if is_preprint else "journal article",
            status_note=" | ".join(item["publication_alerts"]),
            active_hint=is_preprint,
            raw_artifact=raw_ref,
        ))
        if item["publication_alerts"]:
            records[-1]["publication_alerts"] = item["publication_alerts"]
    if set(ids) - seen:
        info["gaps"].append("EFetch omitted requested PMIDs: " + ", ".join(sorted(set(ids) - seen)))
    info["returned_records"] = len(records)
    info["status"] = "partial" if info["gaps"] else "complete"
    return records, info


def _parse_openalex_work(work: dict, source: str, raw_ref: dict) -> dict | None:
    if not isinstance(work, dict):
        return None
    wtype = _clean_text(work.get("type")).lower()
    primary_loc = work.get("primary_location") if isinstance(work.get("primary_location"), dict) else {}
    primary_src = primary_loc.get("source") if isinstance(primary_loc.get("source"), dict) else {}
    venue = _clean_text(primary_src.get("display_name"))
    venue_low = venue.lower()
    is_preprint = wtype in {"preprint", "posted-content"} or any(srv in venue_low for srv in KNOWN_PREPRINT_SERVERS)
    ids = work.get("ids") if isinstance(work.get("ids"), dict) else {}
    pmid_raw = _clean_text(ids.get("pmid"))
    pmid_match = re.search(r"(\d+)$", pmid_raw)
    doi = _normalize_doi(work.get("doi") or ids.get("doi"))
    arxiv_id = ""
    if "arxiv" in doi:
        m = re.search(r"arxiv\.(.+)$", doi, re.IGNORECASE)
        arxiv_id = m.group(1) if m else ""
    landing = _clean_text(primary_loc.get("landing_page_url") or work.get("id"))
    # OpenAlex updated_date is database index refresh time, NOT paper revision date!
    entry = _make_record(
        source=source,
        lane="preprint" if is_preprint else "peer_reviewed",
        title=work.get("title") or work.get("display_name") or "",
        abstract=_reconstruct_openalex_abstract(work.get("abstract_inverted_index")),
        year=_parse_year(work.get("publication_year") or work.get("publication_date")),
        published_date=_clean_text(work.get("publication_date") or work.get("publication_year")),
        updated_date="",
        url=landing,
        doi=doi,
        pmid=pmid_match.group(1) if pmid_match else "",
        arxiv_id=arxiv_id,
        venue_or_registry=venue,
        publication_type="preprint" if is_preprint else (wtype or "journal article"),
        cited_by_count=work.get("cited_by_count") if isinstance(work.get("cited_by_count"), int) else None,
        active_hint=is_preprint,
        raw_artifact=raw_ref,
    )
    if work.get("is_retracted") is True:
        entry["publication_alerts"] = ["OpenAlex is_retracted"]
        entry["status_note"] = "OpenAlex is_retracted"
    return entry


def _scan_openalex(requester: _RadarRequester, query: str, limit: int) -> tuple[list[dict], dict]:
    eff_limit = min(limit, 50)
    cleaned_q = _strip_pubmed_syntax(query)
    url = "https://api.openalex.org/works"
    params = {"search": cleaned_q, "per-page": eff_limit, "sort": "relevance_score:desc"}
    entry, body, error = requester.get("openalex", url, params, "json")
    info = {
        "source": "openalex",
        "lane": "multi_lane",
        "covered_lanes": ["peer_reviewed", "preprint"],
        "query": cleaned_q,
        "status": "failed",
        "total_hits": None,
        "returned_records": 0,
        "truncated": False,
        "gaps": [],
        "raw_responses": [entry["raw_response"]] if entry.get("raw_response") else [],
        "primary_raw_response": entry.get("raw_response"),
    }
    if error:
        info["gaps"].append(f"OpenAlex request failed: {error}")
        return [], info
    try:
        payload = json.loads(body)
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            raise ValueError("OpenAlex response missing results array")
        total = int((payload.get("meta") or {}).get("count", len(payload["results"])))
        results = payload["results"]
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        entry.update(status="parse_failed", error=str(exc))
        info["gaps"].append(f"OpenAlex parse failed: {exc}")
        return [], info

    raw_ref = {"source": "openalex", "raw_path": entry["raw_response"], "sha256": entry["sha256"]}
    records = []
    for work in results[:eff_limit]:
        try:
            rec = _parse_openalex_work(work, "openalex", raw_ref)
            if rec:
                records.append(rec)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            info["gaps"].append(f"Skipped malformed OpenAlex item: {exc}")
    info["total_hits"] = total
    info["returned_records"] = len(records)
    info["truncated"] = total > len(records)
    if info["truncated"]:
        info["gaps"].append(f"OpenAlex returned {len(records)} of {total} hits (effective limit={eff_limit}).")
    info["status"] = "partial" if info["truncated"] else "complete"
    return records, info


def _scan_europe_pmc(requester: _RadarRequester, query: str, limit: int) -> tuple[list[dict], dict]:
    eff_limit = min(limit, 50)
    url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
    params = {"query": query, "format": "json", "pageSize": eff_limit, "resultType": "core"}
    entry, body, error = requester.get("europe_pmc", url, params, "json")
    info = {
        "source": "europe_pmc",
        "lane": "multi_lane",
        "covered_lanes": ["peer_reviewed", "preprint"],
        "query": query,
        "status": "failed",
        "total_hits": None,
        "returned_records": 0,
        "truncated": False,
        "gaps": [],
        "raw_responses": [entry["raw_response"]] if entry.get("raw_response") else [],
        "primary_raw_response": entry.get("raw_response"),
    }
    if error:
        info["gaps"].append(f"Europe PMC request failed: {error}")
        return [], info
    try:
        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise ValueError("Europe PMC response must be a JSON object")
        total = int(payload.get("hitCount", 0))
        rlist = payload.get("resultList")
        results = rlist.get("result") if isinstance(rlist, dict) else None
        if not isinstance(results, list):
            raise ValueError("Europe PMC response missing resultList.result")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        entry.update(status="parse_failed", error=str(exc))
        info["gaps"].append(f"Europe PMC parse failed: {exc}")
        return [], info

    raw_ref = {"source": "europe_pmc", "raw_path": entry["raw_response"], "sha256": entry["sha256"]}
    records = []
    for item in results[:eff_limit]:
        if not isinstance(item, dict):
            continue
        try:
            src = _clean_text(item.get("source")).upper()
            pub_type = _clean_text(item.get("pubType")).lower()
            is_preprint = src == "PPR" or "preprint" in pub_type
            pmid = _clean_text(item.get("pmid"))
            doi = _normalize_doi(item.get("doi"))
            ext_id = _clean_text(item.get("id"))
            book_details = item.get("bookOrReportDetails") if isinstance(item.get("bookOrReportDetails"), dict) else {}
            rec_url = (
                f"https://europepmc.org/article/{src}/{ext_id}"
                if src and ext_id
                else (f"https://doi.org/{doi}" if doi else "")
            )
            records.append(_make_record(
                source="europe_pmc",
                lane="preprint" if is_preprint else "peer_reviewed",
                title=item.get("title", ""),
                abstract=item.get("abstractText", ""),
                year=_parse_year(item.get("pubYear") or item.get("firstPublicationDate")),
                published_date=_clean_text(item.get("firstPublicationDate") or item.get("pubYear")),
                updated_date="",
                url=rec_url,
                doi=doi,
                pmid=pmid,
                venue_or_registry=_clean_text(item.get("journalTitle") or book_details.get("publisher") or src),
                publication_type="preprint" if is_preprint else (pub_type or "journal article"),
                cited_by_count=item.get("citedByCount") if isinstance(item.get("citedByCount"), int) else None,
                active_hint=is_preprint,
                raw_artifact=raw_ref,
            ))
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            info["gaps"].append(f"Skipped malformed Europe PMC item: {exc}")
    info["total_hits"] = total
    info["returned_records"] = len(records)
    info["truncated"] = total > len(records)
    if info["truncated"]:
        info["gaps"].append(f"Europe PMC returned {len(records)} of {total} hits (effective limit={eff_limit}).")
    info["status"] = "partial" if info["truncated"] else "complete"
    return records, info


def _build_arxiv_queries(query: str) -> list[str]:
    if any(prefix in query for prefix in ("all:", "ti:", "abs:", "cat:")):
        return [query]
    terms = _distinctive_terms(query, strip_domain=False, limit=6)
    if not terms:
        return [f"all:{_strip_pubmed_syntax(query)}"]
    primary = " AND ".join(f"all:{t}" for t in terms)
    queries = [primary]
    # Bounded recall fallback if >=4 terms yield 0 hits: pick top 3 most specific (longest) terms.
    if len(terms) >= 4:
        focused = sorted(terms, key=lambda t: (-len(t), t))[:3]
        fallback = " AND ".join(f"all:{t}" for t in focused)
        if fallback != primary:
            queries.append(fallback)
    return queries


def _scan_arxiv(requester: _RadarRequester, query: str, limit: int) -> tuple[list[dict], dict]:
    eff_limit = min(limit, 50)
    url = "https://export.arxiv.org/api/query"
    probes = _build_arxiv_queries(query)
    info = {
        "source": "arxiv",
        "lane": "preprint",
        "covered_lanes": ["preprint"],
        "query": probes[0],
        "status": "failed",
        "total_hits": None,
        "returned_records": 0,
        "truncated": False,
        "gaps": [],
        "raw_responses": [],
        "primary_raw_response": None,
    }
    ns = {
        "a": "http://www.w3.org/2005/Atom",
        "o": "http://a9.com/-/spec/opensearch/1.1/",
        "x": "http://arxiv.org/schemas/atom",
    }
    for idx, expr in enumerate(probes):
        params = {
            "search_query": expr,
            "start": 0,
            "max_results": eff_limit,
            "sortBy": "submittedDate",
            "sortOrder": "descending",
        }
        entry, body, error = requester.get("arxiv", url, params, "xml")
        if entry.get("raw_response"):
            info["raw_responses"].append(entry["raw_response"])
            info["primary_raw_response"] = entry["raw_response"]
        if error:
            info["gaps"].append(f"arXiv request failed ({expr}): {error}")
            return [], info
        try:
            root = ET.fromstring(body)
            total_text = root.findtext("o:totalResults", namespaces=ns)
            total = int(total_text) if total_text and total_text.strip().isdigit() else 0
            entries = root.findall("a:entry", ns)
        except (ET.ParseError, ValueError) as exc:
            entry.update(status="parse_failed", error=str(exc))
            info["gaps"].append(f"arXiv Atom XML parse failed: {exc}")
            return [], info
        # Detect arXiv API HTTP-200 error sentinel entries.
        if len(entries) == 1:
            e0_id = _clean_text(entries[0].findtext("a:id", namespaces=ns))
            e0_title = _clean_text(entries[0].findtext("a:title", namespaces=ns))
            if "arxiv.org/api/errors" in e0_id.lower() or e0_title.lower() == "error":
                err_msg = _clean_text(entries[0].findtext("a:summary", namespaces=ns)) or "arXiv API error entry"
                entry.update(status="parse_failed", error=err_msg)
                info["gaps"].append(f"arXiv returned error entry: {err_msg}")
                return [], info
        if total > 0 or idx == len(probes) - 1:
            if idx > 0:
                info["query"] = expr
                info["gaps"].append(f"Exact arXiv query ({probes[0]}) returned 0 hits; fell back to focused terms ({expr}).")
            raw_ref = {"source": "arxiv", "raw_path": entry["raw_response"], "sha256": entry["sha256"]}
            records = []
            for node in entries[:eff_limit]:
                raw_id = _clean_text(node.findtext("a:id", namespaces=ns))
                title = _clean_text(node.findtext("a:title", namespaces=ns))
                summary = _clean_text(node.findtext("a:summary", namespaces=ns))
                published = _clean_text(node.findtext("a:published", namespaces=ns))
                updated = _clean_text(node.findtext("a:updated", namespaces=ns))
                doi = _normalize_doi(node.findtext("x:doi", namespaces=ns))
                cats = [c.attrib.get("term", "") for c in node.findall("a:category", ns) if c.attrib.get("term")]
                arxiv_id = _extract_arxiv_id(raw_id)
                if not doi and arxiv_id:
                    doi = f"10.48550/arxiv.{arxiv_id.lower()}"
                records.append(_make_record(
                    source="arxiv",
                    lane="preprint",
                    title=title,
                    abstract=summary,
                    year=_parse_year(published or updated),
                    published_date=published[:10],
                    updated_date=updated[:10],
                    url=raw_id,
                    doi=doi,
                    arxiv_id=arxiv_id,
                    venue_or_registry="arXiv (" + ", ".join(cats[:3]) + ")" if cats else "arXiv",
                    publication_type="versioned preprint",
                    active_hint=True,
                    raw_artifact=raw_ref,
                ))
            info["total_hits"] = total
            info["returned_records"] = len(records)
            info["truncated"] = total > len(records)
            if info["truncated"]:
                info["gaps"].append(f"arXiv returned {len(records)} of {total} hits (effective limit={eff_limit}).")
            info["status"] = "partial" if (info["truncated"] or idx > 0) else "complete"
            return records, info
    return [], info


def _scan_clinicaltrials(requester: _RadarRequester, query: str, limit: int) -> tuple[list[dict], dict]:
    eff_limit = min(limit, 50)
    cleaned_q = _strip_pubmed_syntax(query)
    url = "https://clinicaltrials.gov/api/v2/studies"
    params = {"query.term": cleaned_q, "pageSize": eff_limit, "countTotal": "true"}
    entry, body, error = requester.get("clinicaltrials", url, params, "json")
    info = {
        "source": "clinicaltrials",
        "lane": "registered_protocol",
        "covered_lanes": ["registered_protocol"],
        "query": cleaned_q,
        "status": "failed",
        "total_hits": None,
        "returned_records": 0,
        "truncated": False,
        "gaps": [],
        "raw_responses": [entry["raw_response"]] if entry.get("raw_response") else [],
        "primary_raw_response": entry.get("raw_response"),
    }
    if error:
        info["gaps"].append(f"ClinicalTrials.gov API v2 request failed: {error}")
        return [], info
    try:
        payload = json.loads(body)
        if not isinstance(payload, dict) or not isinstance(payload.get("studies"), list):
            raise ValueError("ClinicalTrials.gov response missing studies array")
        studies = payload["studies"]
        total = int(payload.get("totalCount", len(studies)))
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        entry.update(status="parse_failed", error=str(exc))
        info["gaps"].append(f"ClinicalTrials.gov parse failed: {exc}")
        return [], info

    raw_ref = {"source": "clinicaltrials", "raw_path": entry["raw_response"], "sha256": entry["sha256"]}
    records = []
    for st in studies[:eff_limit]:
        if not isinstance(st, dict):
            continue
        try:
            sec = st.get("protocolSection") if isinstance(st.get("protocolSection"), dict) else {}
            ident = sec.get("identificationModule") if isinstance(sec.get("identificationModule"), dict) else {}
            status_mod = sec.get("statusModule") if isinstance(sec.get("statusModule"), dict) else {}
            desc = sec.get("descriptionModule") if isinstance(sec.get("descriptionModule"), dict) else {}
            design = sec.get("designModule") if isinstance(sec.get("designModule"), dict) else {}
            nct = _clean_text(ident.get("nctId")).upper()
            overall_status = _clean_text(status_mod.get("overallStatus")).upper()
            start_struct = status_mod.get("startDateStruct") if isinstance(status_mod.get("startDateStruct"), dict) else {}
            upd_struct = status_mod.get("lastUpdatePostDateStruct") if isinstance(status_mod.get("lastUpdatePostDateStruct"), dict) else {}
            start_date = _clean_text(start_struct.get("date"))
            updated_date = _clean_text(upd_struct.get("date"))
            title = _clean_text(ident.get("officialTitle") or ident.get("briefTitle"))
            study_type = _clean_text(design.get("studyType"))
            records.append(_make_record(
                source="clinicaltrials",
                lane="registered_protocol",
                title=title,
                abstract=_clean_text(desc.get("briefSummary")),
                year=_parse_year(start_date or updated_date),
                published_date=start_date,
                updated_date=updated_date,
                url=f"https://clinicaltrials.gov/study/{nct}" if nct else "https://clinicaltrials.gov/",
                nct_id=nct,
                venue_or_registry="ClinicalTrials.gov",
                publication_type=f"registered_{study_type.lower()}" if study_type else "registered_protocol",
                status_note=overall_status,
                active_hint=overall_status in ACTIVE_TRIAL_STATUSES,
                raw_artifact=raw_ref,
            ))
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            info["gaps"].append(f"Skipped malformed ClinicalTrials item: {exc}")
    info["total_hits"] = total
    info["returned_records"] = len(records)
    info["truncated"] = total > len(records)
    if info["truncated"]:
        info["gaps"].append(f"ClinicalTrials.gov returned {len(records)} of {total} hits (effective limit={eff_limit}).")
    info["status"] = "partial" if info["truncated"] else "complete"
    return records, info


def _scan_osf(requester: _RadarRequester, query: str, limit: int) -> tuple[list[dict], dict]:
    cleaned_q = _strip_pubmed_syntax(query)
    terms = _distinctive_terms(cleaned_q, strip_domain=False, limit=4)
    probes = [cleaned_q] if cleaned_q else []
    if len(terms) >= 2:
        ranked = sorted(terms, key=lambda t: (-len(t), t))
        for tok in ranked[:2]:
            if tok not in probes:
                probes.append(tok)

    per_endpoint = max(1, min(limit // 2 or 1, 25))
    info = {
        "source": "osf",
        "lane": "multi_lane",
        "covered_lanes": [],
        "query": cleaned_q,
        "status": "failed",
        "total_hits": 0,
        "returned_records": 0,
        "truncated": False,
        "gaps": [
            "OSF API v2 title filter uses substring matching rather than Boolean full-text search; non-exhaustive coverage."
        ],
        "raw_responses": [],
        "primary_raw_response": None,
    }
    records: list[dict] = []
    seen_osf: set[str] = set()
    succeeded_lanes: list[str] = []

    endpoints = [
        ("osf_registrations", "https://api.osf.io/v2/registrations/", "registered_protocol", "osf_registration"),
        ("osf_preprints", "https://api.osf.io/v2/preprints/", "preprint", "osf_preprint"),
    ]
    for tag, url, lane, pub_type in endpoints:
        endpoint_hits = 0
        endpoint_ok = False
        for probe in probes:
            params = {"filter[title]": probe, "page[size]": per_endpoint}
            entry, body, error = requester.get(tag, url, params, "json")
            if entry.get("raw_response"):
                info["raw_responses"].append(entry["raw_response"])
            if error:
                info["gaps"].append(f"{tag} ({probe!r}) failed: {error}")
                break
            try:
                payload = json.loads(body)
                if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                    raise ValueError("OSF response missing data array")
                data = payload["data"]
                links_obj = payload.get("links") if isinstance(payload.get("links"), dict) else {}
                meta_obj = links_obj.get("meta") if isinstance(links_obj.get("meta"), dict) else {}
                total = int(meta_obj.get("total", len(data)))
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                entry.update(status="parse_failed", error=str(exc))
                info["gaps"].append(f"{tag} parse failed: {exc}")
                break
            endpoint_ok = True
            info["total_hits"] += total
            if total > len(data):
                info["truncated"] = True
            raw_ref = {"source": "osf", "raw_path": entry["raw_response"], "sha256": entry["sha256"]}
            for item in data:
                if not isinstance(item, dict):
                    continue
                oid = _clean_text(item.get("id"))
                if oid and oid in seen_osf:
                    continue
                if oid:
                    seen_osf.add(oid)
                attrs = item.get("attributes") if isinstance(item.get("attributes"), dict) else {}
                links = item.get("links") if isinstance(item.get("links"), dict) else {}
                pub_date = _clean_text(attrs.get("date_registered") or attrs.get("date_published") or attrs.get("date_created"))
                upd_date = _clean_text(attrs.get("date_modified"))
                records.append(_make_record(
                    source="osf",
                    lane=lane,
                    title=attrs.get("title", ""),
                    abstract=attrs.get("description", ""),
                    year=_parse_year(pub_date or upd_date),
                    published_date=pub_date[:10],
                    updated_date=upd_date[:10],
                    url=_clean_text(links.get("html") or (f"https://osf.io/{oid}/" if oid else "")),
                    doi=_normalize_doi(attrs.get("doi")),
                    osf_id=oid,
                    venue_or_registry="OSF Registries" if lane == "registered_protocol" else "OSF Preprints",
                    publication_type=pub_type,
                    active_hint=True,
                    raw_artifact=raw_ref,
                ))
                endpoint_hits += 1
            if endpoint_hits > 0:
                info["primary_raw_response"] = entry["raw_response"]
                break
        if endpoint_ok and lane not in succeeded_lanes:
            succeeded_lanes.append(lane)
    if not info["primary_raw_response"] and info["raw_responses"]:
        info["primary_raw_response"] = info["raw_responses"][0]
    info["covered_lanes"] = succeeded_lanes
    info["returned_records"] = len(records)
    info["status"] = "partial" if succeeded_lanes else "failed"
    return records, info


def _scan_nih_reporter(requester: _RadarRequester, query: str, limit: int) -> tuple[list[dict], dict]:
    """Search active/funded NIH grants via free NIH RePORTER API v2 (1-3y ahead of preprints)."""
    eff_limit = min(limit, 50)
    cleaned_q = _strip_pubmed_syntax(query)
    terms = _distinctive_terms(cleaned_q, strip_domain=False, limit=5)
    search_text = " ".join(terms) if terms else cleaned_q
    url = "https://api.reporter.nih.gov/v2/projects/search"
    body_req = {
        "criteria": {
            "advanced_text_search": {
                "operator": "and",
                "search_field": "projecttitle,abstracttext",
                "search_text": search_text,
            }
        },
        "offset": 0,
        "limit": eff_limit,
        "sort_field": "fiscal_year",
        "sort_order": "desc",
    }
    entry, body, error = requester.post_json("nih_reporter", url, body_req, "json")
    info = {
        "source": "nih_reporter",
        "lane": "registered_protocol",
        "covered_lanes": ["registered_protocol"],
        "query": search_text,
        "status": "failed",
        "total_hits": None,
        "returned_records": 0,
        "truncated": False,
        "gaps": [],
        "raw_responses": [entry["raw_response"]] if entry.get("raw_response") else [],
        "primary_raw_response": entry.get("raw_response"),
    }
    if error:
        info["gaps"].append(f"NIH RePORTER API v2 request failed: {error}")
        return [], info
    try:
        payload = json.loads(body)
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            raise ValueError("NIH RePORTER response missing results array")
        results = payload["results"]
        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        total = int(meta.get("total", len(results)))
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        entry.update(status="parse_failed", error=str(exc))
        info["gaps"].append(f"NIH RePORTER parse failed: {exc}")
        return [], info

    raw_ref = {"source": "nih_reporter", "raw_path": entry["raw_response"], "sha256": entry["sha256"]}
    # Prefer active and newest fiscal-year renewals before collapsing multi-year renewals of the same core_project_num.
    page_rows = [p for p in results[:eff_limit] if isinstance(p, dict)]
    ranked_rows = sorted(
        page_rows,
        key=lambda p: (
            0 if bool(p.get("is_active", False)) else 1,
            -(_parse_year(p.get("fiscal_year")) or 0),
        ),
    )
    records = []
    seen_core_grants: set[str] = set()
    for proj in ranked_rows:
        core_num = _clean_text(proj.get("core_project_num")).upper()
        pnum = _clean_text(proj.get("project_num") or core_num)
        if core_num:
            if core_num in seen_core_grants:
                continue
            seen_core_grants.add(core_num)
        org = proj.get("organization") if isinstance(proj.get("organization"), dict) else {}
        org_name = _clean_text(org.get("org_name"))
        start = _clean_text(proj.get("project_start_date"))[:10]
        award_notice = _clean_text(proj.get("award_notice_date"))[:10]
        end = _clean_text(proj.get("project_end_date"))[:10]
        fy = _parse_year(proj.get("fiscal_year"))
        # Calendar year from start/award date avoids NIH Oct-Dec FY (Y+1) exceeding cutoff year Y.
        cal_year = _parse_year(start) or _parse_year(award_notice) or fy
        is_active = bool(proj.get("is_active", False))
        records.append(_make_record(
            source="nih_reporter",
            lane="registered_protocol",
            title=proj.get("project_title", ""),
            abstract=proj.get("abstract_text") or proj.get("phr_text") or "",
            year=cal_year,
            published_date=start or award_notice or (str(cal_year) if cal_year else ""),
            updated_date=award_notice,
            url=_clean_text(proj.get("project_detail_url")) or (f"https://reporter.nih.gov/project-details/{proj.get('appl_id')}" if proj.get("appl_id") else "https://reporter.nih.gov/"),
            nih_project_num=core_num or pnum,
            venue_or_registry=f"NIH RePORTER ({org_name})" if org_name else "NIH RePORTER",
            publication_type="nih_funded_project",
            status_note=f"is_active={is_active}; fy={fy or 'unknown'}; end={end or 'unknown'}",
            active_hint=is_active,
            raw_artifact=raw_ref,
        ))
    info["total_hits"] = total
    info["returned_records"] = len(records)
    # Truncation compares total hits against fetched raw award rows capped by eff_limit (before renewal dedup).
    info["truncated"] = total > len(page_rows)
    if info["truncated"]:
        info["gaps"].append(f"NIH RePORTER returned {len(page_rows)} of {total} funded project rows ({len(records)} unique core grants; effective limit={eff_limit}).")
    info["status"] = "partial" if info["truncated"] else "complete"
    return records, info


def _scan_github(requester: _RadarRequester, query: str, limit: int) -> tuple[list[dict], dict]:
    eff_limit = min(limit, 30)
    url = "https://api.github.com/search/repositories"
    cleaned_q = _strip_pubmed_syntax(query)
    terms = _distinctive_terms(cleaned_q, strip_domain=False, limit=6)
    probes = [cleaned_q]
    if len(terms) >= 4:
        focused = " ".join(sorted(terms, key=lambda t: (-len(t), t))[:3])
        if focused and focused != cleaned_q:
            probes.append(focused)
    headers = {"Accept": "application/vnd.github+json"}
    info = {
        "source": "github",
        "lane": "active_code",
        "covered_lanes": ["active_code"],
        "query": probes[0],
        "status": "failed",
        "total_hits": None,
        "returned_records": 0,
        "truncated": False,
        "gaps": [],
        "raw_responses": [],
        "primary_raw_response": None,
    }
    for idx, q_probe in enumerate(probes):
        # Default GitHub sort is relevance (best match), avoiding irrelevant recently-bumped repos.
        params = {"q": q_probe, "per_page": eff_limit}
        entry, body, error = requester.get("github", url, params, "json", headers=headers)
        if entry.get("raw_response"):
            info["raw_responses"].append(entry["raw_response"])
            info["primary_raw_response"] = entry["raw_response"]
        if error:
            info["gaps"].append(f"GitHub search API failed ({q_probe}): {error}")
            return [], info
        try:
            payload = json.loads(body)
            if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
                raise ValueError("GitHub response missing items array")
            items = payload["items"]
            total = int(payload.get("total_count", len(items)))
            incomplete_results = bool(payload.get("incomplete_results", False))
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            entry.update(status="parse_failed", error=str(exc))
            info["gaps"].append(f"GitHub parse failed: {exc}")
            return [], info

        if total > 0 or idx == len(probes) - 1:
            if idx > 0:
                info["query"] = q_probe
                info["gaps"].append(f"Full GitHub query ({probes[0]}) returned 0 hits; fell back to focused terms ({q_probe}).")
            raw_ref = {"source": "github", "raw_path": entry["raw_response"], "sha256": entry["sha256"]}
            records = []
            for item in items[:eff_limit]:
                if not isinstance(item, dict):
                    continue
                full_name = _clean_text(item.get("full_name"))
                desc = _clean_text(item.get("description"))
                topics = [str(t) for t in (item.get("topics") or []) if isinstance(t, str)]
                lang = _clean_text(item.get("language"))
                stars = item.get("stargazers_count") if isinstance(item.get("stargazers_count"), int) else 0
                archived = bool(item.get("archived", False))
                pushed = _clean_text(item.get("pushed_at") or item.get("updated_at"))
                created = _clean_text(item.get("created_at"))
                abstract_parts = [desc]
                if topics:
                    abstract_parts.append("Topics: " + ", ".join(topics))
                if lang:
                    abstract_parts.append("Language: " + lang)
                records.append(_make_record(
                    source="github",
                    lane="active_code",
                    title=f"{full_name}: {desc}" if desc else full_name,
                    abstract=" | ".join(p for p in abstract_parts if p),
                    year=_parse_year(created or pushed),
                    published_date=created[:10],
                    updated_date=pushed[:10],
                    url=_clean_text(item.get("html_url")),
                    repo_full_name=full_name,
                    venue_or_registry="GitHub" + (f" ({lang})" if lang else ""),
                    publication_type="github_repository",
                    status_note=f"stars={stars}; archived={archived}",
                    cited_by_count=stars,
                    active_hint=not archived,
                    raw_artifact=raw_ref,
                ))
            info["total_hits"] = total
            info["returned_records"] = len(records)
            info["truncated"] = total > len(records) or incomplete_results
            if incomplete_results:
                info["gaps"].append("GitHub flagged incomplete_results=true.")
            if total > len(records):
                info["gaps"].append(f"GitHub returned {len(records)} of {total} repositories (effective limit={eff_limit}).")
            info["status"] = "partial" if (info["truncated"] or idx > 0) else "complete"
            return records, info
    return [], info


def _scan_r_universe(requester: _RadarRequester, query: str, limit: int) -> tuple[list[dict], dict]:
    """Search CRAN / Bioconductor / R-universe statistical R packages (free public API)."""
    eff_limit = min(limit, 50)
    cleaned_q = _strip_pubmed_syntax(query)
    terms = _distinctive_terms(cleaned_q, strip_domain=False, limit=4)
    q_expr = " ".join(terms) if terms else cleaned_q
    url = "https://r-universe.dev/api/search"
    params = {"q": q_expr, "limit": eff_limit}
    entry, body, error = requester.get("r_universe", url, params, "json")
    info = {
        "source": "r_universe",
        "lane": "active_code",
        "covered_lanes": ["active_code"],
        "query": q_expr,
        "status": "failed",
        "total_hits": None,
        "returned_records": 0,
        "truncated": False,
        "gaps": [],
        "raw_responses": [entry["raw_response"]] if entry.get("raw_response") else [],
        "primary_raw_response": entry.get("raw_response"),
    }
    if error:
        info["gaps"].append(f"R-universe search API failed: {error}")
        return [], info
    try:
        payload = json.loads(body)
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            raise ValueError("R-universe response missing results array")
        results = payload["results"]
        total = int(payload.get("total", len(results)))
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        entry.update(status="parse_failed", error=str(exc))
        info["gaps"].append(f"R-universe parse failed: {exc}")
        return [], info

    raw_ref = {"source": "r_universe", "raw_path": entry["raw_response"], "sha256": entry["sha256"]}
    records = []
    for pkg in results[:eff_limit]:
        if not isinstance(pkg, dict):
            continue
        name = _clean_text(pkg.get("Package"))
        if not name:
            continue
        user = _clean_text(pkg.get("_user")) or "cran"
        title = _clean_text(pkg.get("Title"))
        desc = _clean_text(pkg.get("Description"))
        updated = _clean_text(pkg.get("updated"))[:10]
        stars = pkg.get("stars") if isinstance(pkg.get("stars"), int) else None
        usedby = pkg.get("_usedby") if isinstance(pkg.get("_usedby"), int) else None
        records.append(_make_record(
            source="r_universe",
            lane="active_code",
            title=f"R package {name}: {title}" if title else f"R package {name}",
            abstract=desc,
            year=_parse_year(updated),
            published_date=updated,
            updated_date=updated,
            url=f"https://{user}.r-universe.dev/{name}",
            r_package=name,
            venue_or_registry=f"R-universe ({user})",
            publication_type="r_package",
            status_note=f"usedby={usedby}; stars={stars}",
            cited_by_count=usedby if usedby is not None else stars,
            active_hint=True,
            raw_artifact=raw_ref,
        ))
    info["total_hits"] = total
    info["returned_records"] = len(records)
    info["truncated"] = total > len(records)
    if info["truncated"]:
        info["gaps"].append(f"R-universe returned {len(records)} of {total} R packages (effective limit={eff_limit}).")
    info["status"] = "partial" if info["truncated"] else "complete"
    return records, info


def _named_studies(values):
    if values is None:
        return []
    if not isinstance(values, (list, tuple)) or any(
            not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", name) for name in values):
        raise ValueError("Name each comparison study by its local study ID")
    return sorted(set(values))


def _choose_sources(sources, defaults, named):
    chosen = list(dict.fromkeys(sources if sources is not None else defaults))
    if named and "local_studies" not in chosen:
        chosen.append("local_studies")
    if "local_studies" in chosen and not named:
        raise ValueError("Local comparisons require an explicit --compare-study ID")
    return chosen


_INTERNAL_LANES = {"internal_study", "internal_prior_studies"}


def _internal_record(row):
    # Older scans may preserve only a secondary lane after merging two records.
    return (row.get("lane") in _INTERNAL_LANES
            or any(lane in _INTERNAL_LANES for lane in (row.get("lanes") or []))
            or row.get("source") == "local_studies" or "local_studies" in (row.get("sources") or [])
            or row.get("publication_type") in {"internal_idea_candidate", "internal_protocol_note"}
            or str(row.get("url", "")).casefold().startswith("local-project:")
            or str(row.get("venue_or_registry", "")).casefold().startswith("local study: ")
            or any(a.get("source") == "local_studies" for a in (row.get("raw_artifacts") or []) if isinstance(a, dict)))


def _metadata_status(row):
    state = row.get("metadata_status")
    return state if state in ("VERIFIED", "UNVERIFIED", "UNKNOWN") else "UNKNOWN"


def _search_date(summary):
    # The literature cutoff and the export date are not the date the search ran.
    try:
        return datetime.fromisoformat(summary["started_at"]).date().isoformat()
    except (KeyError, TypeError, ValueError):
        return None


def _scan_local_studies(
    project_root: Path,
    query: str,
    *,
    compare_studies: list[str],
    exclude_studies: set[str] | None = None,
    exclude_paths: set[Path] | None = None,
) -> tuple[list[dict], dict]:
    """Read selected local protocols only. Never enumerate the studies directory."""
    root = Path(project_root).resolve()
    studies_dir = root / "studies"
    if studies_dir.resolve() != studies_dir:
        raise ValueError("A comparison cannot use a redirected study root")
    excluded_ids = {s.strip() for s in (exclude_studies or set()) if s and s.strip()}
    selected = [name for name in _named_studies(compare_studies) if name not in excluded_ids]
    excluded_resolved = {Path(p).resolve() for p in (exclude_paths or set())}
    info = {
        "source": "local_studies",
        "compared_studies": selected,
        "lane": "internal_study",
        "covered_lanes": ["internal_prior_studies"],
        "query": query,
        "status": "complete",
        "total_hits": 0,
        "returned_records": 0,
        "truncated": False,
        "gaps": [],
        "raw_responses": [],
        "primary_raw_response": None,
    }
    if not studies_dir.is_dir() or not selected:
        info.update(status="partial", covered_lanes=[])
        info["gaps"].append("No eligible comparison studies selected or available.")
        return [], info

    def _safe_protocol_file(study_dir: Path, path: Path) -> Path | None:
        proto_root = (study_dir / "protocol").resolve()
        if path.is_symlink():
            return None
        resolved = path.resolve()
        if not resolved.is_relative_to(proto_root) or not resolved.is_relative_to(studies_dir):
            return None
        if (resolved != path or resolved in excluded_resolved or not resolved.is_file()
                or resolved.stat().st_nlink != 1):
            return None
        return resolved

    records: list[dict] = []
    for name in selected:
        study_dir = studies_dir / name
        proto = study_dir / "protocol"
        if (study_dir.resolve() != study_dir or proto.resolve() != proto or not proto.is_dir()):
            info["gaps"].append(f"No eligible local protocol for {name}")
            continue
        cycle_candidates = [proto / "completed_cycle.json", *proto.glob("idea_cycles/*/cycle_final.json")]
        for cfile in sorted(cycle_candidates):
            safe_cfile = _safe_protocol_file(study_dir, cfile)
            if safe_cfile is None:
                continue
            try:
                data = json.loads(safe_cfile.read_text(encoding="utf-8-sig"))
                if not isinstance(data, dict):
                    continue
                file_sha = _sha256_file(safe_cfile)
                rel = safe_cfile.relative_to(root).as_posix()
                for cand in data.get("candidates", []):
                    if not isinstance(cand, dict):
                        continue
                    cid = _clean_text(cand.get("id"))
                    title = _clean_text(cand.get("title"))
                    decision = _clean_text(cand.get("decision"))
                    if not title:
                        continue
                    summary_parts = [
                        cand.get("population", ""),
                        cand.get("estimand", ""),
                        cand.get("hypothesis", ""),
                        cand.get("mechanism", ""),
                        cand.get("difference", ""),
                        cand.get("decision_reason", ""),
                    ]
                    records.append(_make_record(
                        source="local_studies",
                        lane="internal_study",
                        title=f"[{study_dir.name}:{cid}] {title}",
                        abstract=" | ".join(_clean_text(p) for p in summary_parts if _clean_text(p)),
                        year=_parse_year(data.get("as_of")),
                        published_date=_clean_text(data.get("as_of")),
                        updated_date="",
                        url=f"local-project:{rel}#{cid}",
                        venue_or_registry=f"local study: {study_dir.name}",
                        publication_type="internal_idea_candidate",
                        status_note=f"decision={decision}; novelty_status={cand.get('novelty_status', 'UNKNOWN')}",
                        active_hint=decision in {"shortlist", "hold"},
                        raw_artifact={"source": "local_studies", "raw_path": rel, "sha256": file_sha},
                    ))
            except (OSError, ValueError, TypeError) as exc:
                info["gaps"].append(f"Skipped unreadable local cycle {cfile.name}: {exc}")

        for md_name in ("project_context.md", "candidate_questions.md", "innovation_audit_v1.md"):
            safe_md = _safe_protocol_file(study_dir, proto / md_name)
            if safe_md is None:
                continue
            try:
                text = safe_md.read_text(encoding="utf-8-sig")
                file_sha = _sha256_file(safe_md)
                rel = safe_md.relative_to(root).as_posix()
                first_heading = next((line.lstrip("# ").strip() for line in text.splitlines() if line.strip()), md_name)
                records.append(_make_record(
                    source="local_studies",
                    lane="internal_study",
                    title=f"[{study_dir.name}] {first_heading}",
                    abstract=_clean_text(text[:1200]),
                    year=None,
                    published_date="",
                    updated_date="",
                    url=f"local-project:{rel}",
                    venue_or_registry=f"local study: {study_dir.name}",
                    publication_type="internal_protocol_note",
                    status_note=md_name,
                    active_hint=False,
                    raw_artifact={"source": "local_studies", "raw_path": rel, "sha256": file_sha},
                ))
            except OSError as exc:
                info["gaps"].append(f"Skipped unreadable {md_name}: {exc}")

    if info["gaps"] or not records:
        info.update(status="partial", covered_lanes=[])
    info["total_hits"] = len(records)
    info["returned_records"] = len(records)
    return records, info


def _select_primary_lane(lanes: list[str]) -> str:
    """Deterministic lane selection: published supersedes preprint while retaining all lanes."""
    lane_set = set(lanes)
    for preferred in ("peer_reviewed", "registered_protocol", "preprint", "active_code", "internal_study"):
        if preferred in lane_set:
            return preferred
    return lanes[0] if lanes else "peer_reviewed"


def _record_dedup_keys(rec: dict) -> list[str]:
    """Return all canonical stable identity keys for cross-source and multi-scan deduplication."""
    keys = []
    if rec.get("doi"):
        keys.append("doi:" + _normalize_doi(rec["doi"]))
    if rec.get("pmid"):
        keys.append("pmid:" + _clean_text(rec["pmid"]))
    if rec.get("arxiv_id"):
        keys.append("arxiv:" + _extract_arxiv_id(rec["arxiv_id"]).lower())
    if rec.get("nct_id"):
        keys.append("nct:" + _clean_text(rec["nct_id"]).upper())
    if rec.get("osf_id"):
        keys.append("osf:" + _clean_text(rec["osf_id"]).lower())
    if rec.get("nih_project_num"):
        keys.append("nih:" + _clean_text(rec["nih_project_num"]).upper())
    if rec.get("repo_full_name"):
        keys.append("gh:" + _clean_text(rec["repo_full_name"]).lower())
    if rec.get("r_package"):
        keys.append("rpkg:" + _clean_text(rec["r_package"]).lower())
    if rec.get("lane") == "internal_study":
        return ["local:" + _clean_text(rec["url"])] if rec.get("url") else []
    ntitle = _normalize_title(rec.get("title", ""))
    if ntitle and len(ntitle) >= 16:
        keys.append(f"title:{ntitle}:{rec.get('year') or 'nd'}")
    return [k for k in keys if k and not k.endswith(":")]


_IDENTITY_FIELDS = ("doi", "pmid", "arxiv_id", "nct_id", "osf_id", "nih_project_num", "repo_full_name", "r_package")


def _identity(row):
    if _internal_record(row):
        return {"local": "local:" + row["url"]} if row.get("url") else {}
    keys = _record_dedup_keys(row)
    strong = {k.partition(":")[0]: k for k in keys if not k.startswith("title:")}
    # A title alone cannot bridge two otherwise distinct works. Stable IDs take priority.
    if strong:
        return strong
    if row.get("url"):
        return {"url": "url:" + row["url"]}
    return {"title": keys[0]} if keys else {}


def _work_labels(entries):
    """Group strongest observations first. A shared key cannot overrule conflicting IDs."""
    by_key = {}
    identifiers = {}
    labels = [None] * len(entries)
    identities = [_identity(row) for row, _late in entries]
    # A source reporting both DOI and PMID can connect two single-ID records in either order.
    for index in sorted(range(len(entries)), key=lambda i: (-len(identities[i]), sorted(identities[i].values()))):
        row, late = entries[index]
        scope = (_internal_record(row), late)
        current = identities[index]
        possible = set()
        for key in current.values():
            possible.update(by_key.get((scope, key), ()))
        compatible = [i for i in possible if all(identifiers[i].get(k, v) == v for k, v in current.items())]
        group = compatible[0] if len(compatible) == 1 else index
        identifiers.setdefault(group, {}).update(current)
        labels[index] = group
        for key in current.values():
            by_key.setdefault((scope, key), set()).add(group)
    return labels


def _single_origin(row):
    """A single channel can return different responses, e.g. cited and related works."""
    sources = row.get("sources", [])
    refs = row.get("raw_artifacts", [])
    return len(sources) == 1 and all(
        isinstance(ref, dict) and ref.get("source", sources[0]) == sources[0] and ref == refs[0]
        for ref in refs
    )


def _source_observations(record):
    if "source_observations" in record:
        return record["source_observations"]
    if not _single_origin(record):
        return []  # A legacy preview cannot recreate a missing source observation.
    return [{k: deepcopy(v) for k, v in record.items() if k != "active_hint"}]


def _external_observations(record):
    """Validate source boundaries before flattening a cached merge. None indicates missing origins."""
    sources = record.get("sources", [])
    if "source_observations" not in record:
        return [record] if _single_origin(record) else None
    rows = record["source_observations"]
    if not isinstance(rows, list):
        raise ValueError("Invalid source observations in merged scan")
    for r in rows:
        if (not isinstance(r, dict) or "source_observations" in r
                or not isinstance(r.get("sources"), list) or len(r["sources"]) != 1
                or not isinstance(r["sources"][0], str) or not r["sources"][0].strip()
                or not isinstance(r.get("lane", ""), str) or not isinstance(r.get("publication_type", ""), str)
                or not isinstance(r.get("lanes", []), list) or any(not isinstance(k, str) for k in r.get("lanes", []))
                or not isinstance(r.get("raw_artifacts", []), list)
                or any(not isinstance(ref, dict) for ref in r.get("raw_artifacts", []))
                or _internal_record(r)):
            raise ValueError("Invalid source observation in merged scan")
    if not rows or {r["sources"][0] for r in rows} != set(sources) or not all(map(_single_origin, rows)):
        return None
    # Require the actual response identities, not just one observation per source name.
    listed = record.get("raw_artifacts", [])
    seen = [ref for r in rows for ref in r.get("raw_artifacts", [])]
    if any(ref not in seen for ref in listed) or any(ref not in listed for ref in seen):
        return None
    return rows


def _abstract_issue(record):
    """An incomplete observation in one scan stays incomplete after adding other scans."""
    if _internal_record(record):
        return
    rows = _external_observations(record)
    if (not rows or not isinstance(record.get("abstract"), str) or record.get("abstract_status") == "missing_source_text"
            or any(not isinstance(r.get("abstract"), str) or len(r.get("sources", ())) != 1 for r in rows)):
        return "missing_source_text"
    texts = {_clean_text(r["abstract"]) for r in rows} - {""}
    if len(texts) > 1 or texts != ({_clean_text(record.get("abstract"))} - {""}):
        return "different_texts"
    return record.get("abstract_status")


def _check_abstracts(record):
    if issue := _abstract_issue(record):
        record["abstract_status"] = issue


def _search_abstract(record):
    return "" if record.get("abstract_status") else record.get("abstract", "")


def _search_text(record, *, context=False):
    # GitHub displays its description in the title and its language in the venue as well.
    if record.get("abstract_status") and (record.get("repo_full_name") or "github" in record.get("sources", [])):
        return record.get("repo_full_name", "")
    fields = [record.get("title"), _search_abstract(record)]
    fields.extend(r["title"] for r in record.get("domestic_leads", []) if r["title"] != record.get("title"))
    if context:
        fields.extend((record.get("venue_or_registry"), record.get("status_note")))
    return " ".join(filter(None, fields))


def _abstract_review(records):
    return [{k: r.get(k) for k in ("record_id", "title", "doi", "pmid", "url", "sources", "abstract_status")}
            for r in records if r.get("abstract_status")]


def _abstract_notice(report):
    rows = report.get("abstract_review", [])
    if not rows:
        return ""
    items = [r["doi"] or r["pmid"] or r["url"] or r["title"] or r["record_id"] for r in rows]
    refs = ", ".join("`" + _clean_text(item).replace("`", "") + "`" for item in items)
    return f"- Abstracts excluded from scoring for {len(rows)} record(s) with different or unattributed versions. Check {refs}."


def _scan_observations(rows):
    """Read each recorded source separately, before date checks and matching raw files."""
    for row in rows:
        if _internal_record(row):
            # Never turn a mixed historical record into an independent public one.
            yield row
            continue
        observations = _external_observations(row)
        if observations is None:
            raise ValueError("Merged scan lacks source-specific identities and dates. Rebuild from originals.")
        for source_row in observations:
            yield {**source_row, "record_id": row.get("record_id")}


def _merge_record_fields(existing: dict, incoming: dict) -> None:
    """Merge observations. The longest text remains a display preview for older readers."""
    issues = {_abstract_issue(r) for r in (existing, incoming)}
    for issue in ("missing_source_text", "different_texts"):
        if issue in issues:
            existing["abstract_status"] = issue
            break
    observations = _source_observations(existing)
    observations.extend(_source_observations(incoming))
    existing["source_observations"] = observations
    if incoming.get("publication_alerts"):
        alerts = sorted(set(existing.get("publication_alerts", [])) | set(incoming["publication_alerts"]))
        existing["publication_alerts"] = alerts
        existing["status_note"] = " | ".join(dict.fromkeys(filter(None, [existing.get("status_note"), *alerts])))
    if _metadata_status(existing) != _metadata_status(incoming):
        existing["metadata_status"] = "UNVERIFIED"
    for s in incoming.get("sources", []):
        if s not in existing["sources"]:
            existing["sources"].append(s)
    for ln in incoming.get("lanes", []):
        if ln not in existing["lanes"]:
            existing["lanes"].append(ln)
    for art in incoming.get("raw_artifacts", []):
        if art not in existing.setdefault("raw_artifacts", []):
            existing["raw_artifacts"].append(art)
    for field in (
        "doi", "pmid", "arxiv_id", "nct_id", "osf_id", "nih_project_num",
        "repo_full_name", "r_package", "venue_or_registry", "published_date",
        "updated_date", "url",
    ):
        if not existing.get(field) and incoming.get(field):
            existing[field] = incoming[field]
    prec_rank = {"unknown": 0, "year": 1, "month": 2, "day": 3}
    if prec_rank.get(incoming.get("date_precision", "unknown"), 0) > prec_rank.get(existing.get("date_precision", "unknown"), 0):
        existing["published_date"] = incoming["published_date"]
        existing["date_precision"] = incoming["date_precision"]
    if isinstance(incoming.get("abstract"), str) and (
            not isinstance(existing.get("abstract"), str) or len(incoming["abstract"]) > len(existing["abstract"])):
        existing["abstract"] = incoming["abstract"]
    if existing.get("year") is None and incoming.get("year") is not None:
        existing["year"] = incoming["year"]
    if existing.get("cited_by_count") is None and incoming.get("cited_by_count") is not None:
        existing["cited_by_count"] = incoming["cited_by_count"]
    existing["active_hint"] = bool(existing.get("active_hint") or incoming.get("active_hint"))


def _deduplicate_records(raw_records: list[dict], cutoff: date, recent_months: int) -> list[dict]:
    """Merge cross-lane duplicates by stable identifiers while preserving all lanes."""
    recent_cutoff = cutoff - timedelta(days=int(recent_months * 30.5))
    labels = _work_labels([(r, _after_cutoff(r, cutoff) or bool(r.get("post_cutoff"))) for r in raw_records])
    groups = {}
    for label, rec in zip(labels, raw_records):
        if label in groups:
            _merge_record_fields(groups[label], rec)
        else:
            groups[label] = deepcopy(rec)
    merged = list(groups.values())

    for i, rec in enumerate(merged, start=1):
        _check_abstracts(rec)
        rec["record_id"] = f"R{i:04d}"
        rec["lane"] = _select_primary_lane(rec["lanes"])
        pub_dt, pub_prec = _parse_date_with_precision(rec.get("published_date") or rec.get("year"))
        upd_dt, upd_prec = _parse_date_with_precision(rec.get("updated_date"))
        if pub_prec == "year" and pub_dt is not None:
            rec["post_cutoff"] = bool(rec.get("post_cutoff") or pub_dt.year > cutoff.year)
            pub_recent = recent_cutoff.year <= pub_dt.year <= cutoff.year
        else:
            rec["post_cutoff"] = bool(rec.get("post_cutoff") or (pub_dt is not None and pub_dt > cutoff))
            pub_recent = bool(pub_dt is not None and recent_cutoff <= pub_dt <= cutoff)
        upd_post = bool(upd_dt is not None and (upd_dt.year > cutoff.year if upd_prec == "year" else upd_dt > cutoff))
        upd_recent = bool(
            upd_dt is not None
            and (
                recent_cutoff.year <= upd_dt.year <= cutoff.year
                if upd_prec == "year"
                else recent_cutoff <= upd_dt <= cutoff
            )
        )
        rec["updated_post_cutoff"] = upd_post
        # Active revision/push updates count as recent for preprints, registries, and active code (never past cutoff).
        use_upd = rec["lane"] in ("preprint", "registered_protocol", "active_code")
        rec["is_recent_window"] = bool(pub_recent or (use_upd and upd_recent and not rec["post_cutoff"]))
        if rec.get("publication_type") == "osf_registration":
            reg_active = bool(rec.get("active_hint") and (rec["is_recent_window"] or rec["year"] is None))
        else:
            # ClinicalTrials (ACTIVE_TRIAL_STATUSES) and NIH RePORTER (is_active) set active_hint explicitly.
            reg_active = bool(rec.get("active_hint"))
        rec["is_active_work"] = bool(
            (rec["lane"] == "registered_protocol" and reg_active and not rec["post_cutoff"])
            or (rec["lane"] == "preprint" and rec["is_recent_window"])
            or (
                rec["lane"] == "active_code"
                and rec.get("active_hint")
                and not rec["post_cutoff"]
                and (rec["is_recent_window"] or upd_recent or rec["year"] is None)
            )
            or (rec["lane"] == "internal_study" and rec.get("active_hint"))
        )
        rec.pop("active_hint", None)
    return merged


def _compute_crowding_matrix(records: list[dict]) -> dict:
    """Transparent keyword-heuristic crowding summary across design x estimand x failure_mode."""
    by_axis: dict[str, Counter[str]] = {axis: Counter() for axis in CROWDING_TAXONOMY}
    cells: Counter[str] = Counter()
    for rec in records:
        if rec.get("lane") == "internal_study":
            continue
        blob = _clean_text(_search_text(rec)).lower()
        hits: dict[str, list[str]] = {}
        for axis, buckets in CROWDING_TAXONOMY.items():
            matched = [
                label for label, kws in buckets.items()
                if any(re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", blob) for kw in kws)
            ]
            hits[axis] = matched
            for label in matched:
                by_axis[axis][label] += 1
        for d in hits["design"][:2]:
            for e in hits["estimand"][:2]:
                for f in hits["failure_mode"][:2]:
                    cells[f"{d} | {e} | {f}"] += 1
    return {
        "method": "transparent_keyword_heuristic_triage_not_scientific_coding",
        "counts_by_axis": {axis: dict(counter.most_common()) for axis, counter in by_axis.items()},
        "top_crowded_cells": [{"cell": cell, "count": count} for cell, count in cells.most_common(12)],
    }


def _render_landscape_md(summary: dict, records: list[dict], heading: str = "Multi-Source Prior-Art & Active-Work Landscape Scan") -> str:
    lines = [
        f"# {heading}",
        "",
        f"- **Query / Anchor:** `{summary['query']}`",
        f"- **As-of Cutoff:** `{summary['as_of']}` (recent window: {summary['recent_months']} months)",
        f"- **Crowding Triage Signal:** `{summary['crowding_signal']}`",
        _abstract_notice(summary),
        f"- **Unique Records:** {summary['unique_records']} (recent window: {summary['recent_window_records']}; active-work signals: {summary['active_work_records']})",
        "- **Scientific / Novelty Status:** `UNVERIFIED` (`scientific_approval=none` — retrieval is triage only, NEVER proof of novelty or exhaustive absence).",
        "",
        "## Per-Source Coverage & Gaps",
        "",
        "| Source | Lane | Status | Total Hits | Returned | Truncated | Gaps |",
        "|---|---|---|---:|---:|---|---|",
    ]
    for src in summary["source_reports"]:
        gap_txt = "; ".join(src["gaps"]) if src["gaps"] else "none recorded"
        lines.append(
            f"| {src['source']} | {src['lane']} | {src['status']} | {src['total_hits']} | {src['returned_records']} | {src['truncated']} | {gap_txt} |"
        )
    lines += ["", "## Counts by Lane", ""]
    for lane, count in summary["counts_by_lane"].items():
        lines.append(f"- `{lane}`: {count}")
    cm = summary.get("crowding_matrix") or {}
    if cm.get("top_crowded_cells"):
        lines += [
            "",
            "## Heuristic Crowding Matrix (`design | estimand | failure_mode`)",
            "",
            "| Design | Estimand | Failure Mode | External Hits |",
            "|---|---|---|---:|",
        ]
        for row in cm["top_crowded_cells"]:
            parts = row["cell"].split(" | ")
            lines.append(f"| {parts[0]} | {parts[1]} | {parts[2]} | {row['count']} |")
    lines += ["", "## Top Active-Work & Recent Signals (Inspect Before Ideating)", ""]
    highlighted = [r for r in records if r["is_active_work"] or r["is_recent_window"]][:30]
    if not highlighted:
        lines.append("- No recent/active records matched in this bounded scan. **Warning:** zero or sparse hits may indicate narrow/jargon queries or failed lanes, NOT originality.")
    else:
        for r in highlighted:
            ident = (
                r["doi"] or r["pmid"] or r["nct_id"] or r["nih_project_num"]
                or r["arxiv_id"] or r["repo_full_name"] or r["r_package"] or r["osf_id"] or r["url"]
            )
            flags = []
            if r["is_active_work"]:
                flags.append("ACTIVE_WORK")
            if r["is_recent_window"]:
                flags.append("RECENT")
            if r["post_cutoff"]:
                flags.append("POST_CUTOFF")
            if r.get("updated_post_cutoff"):
                flags.append("UPDATED_POST_CUTOFF")
            flag_str = f" [{' | '.join(flags)}]" if flags else ""
            lines.append(f"- **{r['record_id']}** (`{r['lane']}`, {r['year'] or 'n.d.'}){flag_str}: {r['title']} — `{ident}`")
    return "\n".join(lines) + "\n"


def scan_landscape(
    query: str,
    output,
    *,
    sources: list[str] | tuple[str, ...] | None = None,
    as_of: str | None = None,
    limit: int = 15,
    recent_months: int = 24,
    timeout: float = 20.0,
    source_queries: dict[str, str] | None = None,
    exclude_studies: list[str] | None = None,
    compare_studies: list[str] | None = None,
    project_root: Path | None = None,
    transport=None,
    min_interval: float = 0.35,
) -> dict:
    """Run an auditable multi-source prior-art & active-work landscape scan."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be a nonempty public search expression")
    _positive_int(limit, "limit", 100)
    _positive_int(recent_months, "recent_months", 120)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a finite positive number")
    cutoff = date.fromisoformat(as_of or core.now()[:10])
    if sources is not None and not list(sources):
        raise ValueError("sources must not be empty")
    named = _named_studies(compare_studies)
    chosen = _choose_sources(sources, DEFAULT_SOURCES, named)
    invalid = [s for s in chosen if s not in ALL_SOURCES]
    if invalid:
        raise ValueError("Unknown source(s): " + ", ".join(invalid))
    overrides = source_queries or {}
    bad_overrides = [k for k in overrides if k not in ALL_SOURCES]
    if bad_overrides:
        raise ValueError("Unknown source override(s): " + ", ".join(bad_overrides))

    folder = Path(output).resolve()
    folder.mkdir(parents=True, exist_ok=False)
    raw_dir = folder / "raw"
    raw_dir.mkdir()
    started_at = core.now()
    owned = transport is None
    if owned:
        transport = _default_session()
    requester = _RadarRequester(transport, raw_dir, timeout, min_interval)
    root = Path(project_root or core.ROOT).resolve()
    excl = set(exclude_studies or [])
    own = _infer_enclosing_study(root, folder)
    if own:
        excl.add(own)

    raw_records: list[dict] = []
    source_reports: list[dict] = []
    handlers = {
        "pubmed": lambda q: _scan_pubmed(requester, q, limit),
        "openalex": lambda q: _scan_openalex(requester, q, limit),
        "europe_pmc": lambda q: _scan_europe_pmc(requester, q, limit),
        "arxiv": lambda q: _scan_arxiv(requester, q, limit),
        "clinicaltrials": lambda q: _scan_clinicaltrials(requester, q, limit),
        "osf": lambda q: _scan_osf(requester, q, limit),
        "nih_reporter": lambda q: _scan_nih_reporter(requester, q, limit),
        "github": lambda q: _scan_github(requester, q, limit),
        "r_universe": lambda q: _scan_r_universe(requester, q, limit),
        "local_studies": lambda q: _scan_local_studies(root, q, compare_studies=named, exclude_studies=excl),
    }

    try:
        for src in chosen:
            src_query = _clean_text(overrides.get(src, query))
            recs, report = handlers[src](src_query)
            raw_records.extend(recs)
            source_reports.append(report)
    finally:
        if owned:
            transport.close()

    records = _deduplicate_records(raw_records, cutoff, recent_months)
    lane_counts = {lane: 0 for lane in ALL_LANES}
    for rec in records:
        lane_counts[rec["lane"]] = lane_counts.get(rec["lane"], 0) + 1
    recent_count = sum(1 for r in records if r["is_recent_window"] and r["lane"] != "internal_study")
    active_count = sum(1 for r in records if r["is_active_work"] and r["lane"] != "internal_study")
    failed_sources = [r["source"] for r in source_reports if r["status"] == "failed"]
    any_partial = any(r["status"] != "complete" or r["truncated"] for r in source_reports)

    if active_count >= 5 or recent_count >= 15:
        crowding_signal = "crowded_or_active_work_detected"
    elif recent_count >= 4 or active_count >= 1:
        crowding_signal = "moderate_activity"
    else:
        crowding_signal = "sparse_check_query_recall"

    summary = {
        "schema_version": 2,
        "query": query,
        "as_of": cutoff.isoformat(),
        "recent_months": recent_months,
        "started_at": started_at,
        "finished_at": core.now(),
        "output": str(folder),
        "sources_requested": chosen,
        "failed_sources": failed_sources,
        "source_reports": source_reports,
        "raw_record_count": len(raw_records),
        "unique_records": len(records),
        "counts_by_lane": lane_counts,
        "recent_window_records": recent_count,
        "active_work_records": active_count,
        "crowding_signal": crowding_signal,
        "abstract_review": _abstract_review(records),
        "crowding_matrix": _compute_crowding_matrix(records),
        "status": "failed" if len(failed_sources) == len(chosen) else ("partial" if any_partial else "complete"),
        "evidence_states": {
            "fulltext_read": False,
            "claim_supported": False,
            "novelty_status": "UNVERIFIED",
        },
        "scientific_approval": "none",
        "coverage_note": (
            "Bounded multi-source public metadata/registry/grant/code radar only. "
            "Sparse hits may reflect narrow queries, vocabulary mismatch, or failed lanes, "
            "NOT proof of originality or absence of competing work."
        ),
    }

    report_md = _render_landscape_md(summary, records)
    artifacts = requester.artifacts + [
        _write_new_json(folder / "records.json", records),
        _write_new_json(folder / "requests.json", requester.logs),
        _write_new_json(folder / "summary.json", summary),
        _write_new_text(folder / "landscape_report.md", report_md),
    ]
    _write_new_json(
        folder / "manifest.json",
        {
            "schema_version": 1,
            "kind": "idea_radar_scan",
            "query": query,
            "as_of": cutoff.isoformat(),
            "created_at": core.now(),
            "artifacts": artifacts,
            "self_hash_excluded": True,
        },
    )
    return summary


def snowball_citations(
    output,
    *,
    dois: list[str] | None = None,
    pmids: list[str] | None = None,
    work_ids: list[str] | None = None,
    as_of: str | None = None,
    limit: int = 20,
    recent_months: int = 24,
    include_related: bool = True,
    timeout: float = 20.0,
    transport=None,
    min_interval: float = 0.35,
) -> dict:
    """Free OpenAlex forward-citation & related-work snowballing from anchor papers.

    Catches zero-lexical-overlap competitors that cite the same anchor paper using
    different statistical terminology (e.g., raking vs entropy balancing vs GREG).
    """
    _positive_int(limit, "limit", 100)
    _positive_int(recent_months, "recent_months", 120)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a finite positive number")
    cutoff = date.fromisoformat(as_of or core.now()[:10])
    eff_limit = min(limit, 50)
    anchors: list[tuple[str, str]] = []
    for d in dois or []:
        nd = _normalize_doi(d)
        if nd:
            quoted_doi = requests.utils.quote(nd, safe="/")
            anchors.append(("doi:" + nd, f"https://api.openalex.org/works/https://doi.org/{quoted_doi}"))
    for p in pmids or []:
        np_id = re.sub(r"^pmid:?", "", _clean_text(p), flags=re.IGNORECASE)
        if np_id.isdigit():
            anchors.append(("pmid:" + np_id, f"https://api.openalex.org/works/pmid:{np_id}"))
    for w in work_ids or []:
        nw = _clean_text(w).rstrip("/").split("/")[-1]
        if nw:
            anchors.append(("work:" + nw, f"https://api.openalex.org/works/{nw}"))
    if not anchors:
        raise ValueError("Provide at least one --doi, --pmid, or --work-id anchor")

    folder = Path(output).resolve()
    folder.mkdir(parents=True, exist_ok=False)
    raw_dir = folder / "raw"
    raw_dir.mkdir()
    started_at = core.now()
    owned = transport is None
    if owned:
        transport = _default_session()
    requester = _RadarRequester(transport, raw_dir, timeout, min_interval)

    raw_records: list[dict] = []
    source_reports: list[dict] = []
    anchor_summaries: list[dict] = []
    try:
        for a_idx, (label, anchor_url) in enumerate(anchors, start=1):
            src_tag = f"openalex_snowball_{a_idx}"
            rep = {
                "source": src_tag,
                "database": "openalex_snowball",
                "lane": "multi_lane",
                "covered_lanes": ["peer_reviewed", "preprint"],
                "query": label,
                "status": "failed",
                "total_hits": 0,
                "returned_records": 0,
                "truncated": False,
                "gaps": [],
                "raw_responses": [],
                "primary_raw_response": None,
            }
            entry, body, err = requester.get("snowball_anchor", anchor_url, {}, "json")
            if entry.get("raw_response"):
                rep["raw_responses"].append(entry["raw_response"])
                rep["primary_raw_response"] = entry["raw_response"]
            if err:
                rep["gaps"].append(f"Anchor lookup failed ({label}): {err}")
                source_reports.append(rep)
                continue
            try:
                work = json.loads(body)
                if not isinstance(work, dict) or not work.get("id"):
                    raise ValueError("Invalid OpenAlex anchor work response")
            except (ValueError, TypeError) as exc:
                entry.update(status="parse_failed", error=str(exc))
                rep["gaps"].append(f"Anchor parse failed ({label}): {exc}")
                source_reports.append(rep)
                continue

            oa_id = _clean_text(work["id"]).rstrip("/").split("/")[-1]
            raw_ref = {"source": src_tag, "raw_path": entry["raw_response"], "sha256": entry["sha256"]}
            anchor_rec = _parse_openalex_work(work, src_tag, raw_ref)
            if anchor_rec:
                anchor_rec["status_note"] = f"anchor={label}"
                raw_records.append(anchor_rec)
            anchor_summaries.append({
                "anchor": label,
                "openalex_id": oa_id,
                "title": _clean_text(work.get("title")),
                "cited_by_count": work.get("cited_by_count"),
            })

            # 1. Forward citations bounded by as-of cutoff and sorted newest first.
            cite_params = {
                "filter": f"cites:{oa_id},to_publication_date:{cutoff.isoformat()}",
                "per-page": eff_limit,
                "sort": "publication_date:desc",
            }
            c_entry, c_body, c_err = requester.get("snowball_cites", "https://api.openalex.org/works", cite_params, "json")
            if c_entry.get("raw_response"):
                rep["raw_responses"].append(c_entry["raw_response"])
                rep["primary_raw_response"] = c_entry["raw_response"]
            fetched_here = 0
            if c_err:
                rep["gaps"].append(f"Forward citations failed for {oa_id}: {c_err}")
            else:
                try:
                    cp = json.loads(c_body)
                    c_results = cp.get("results") if isinstance(cp, dict) else None
                    if not isinstance(c_results, list):
                        raise ValueError("Missing results array in forward citations")
                    c_total = int((cp.get("meta") or {}).get("count", len(c_results)))
                    fetched_cites = c_results[:eff_limit]
                    rep["total_hits"] += c_total
                    if c_total > len(fetched_cites):
                        rep["truncated"] = True
                        rep["gaps"].append(
                            f"Forward citations for {oa_id}: fetched {len(fetched_cites)} of {c_total} (most recent <= {cutoff.isoformat()}, effective limit={eff_limit})."
                        )
                    c_ref = {"source": src_tag, "raw_path": c_entry["raw_response"], "sha256": c_entry["sha256"]}
                    for cw in fetched_cites:
                        rec = _parse_openalex_work(cw, src_tag, c_ref)
                        if rec:
                            rec["status_note"] = f"cites:{oa_id}"
                            raw_records.append(rec)
                            fetched_here += 1
                except (ValueError, KeyError, TypeError, AttributeError) as exc:
                    c_entry.update(status="parse_failed", error=str(exc))
                    rep["gaps"].append(f"Forward citations parse failed for {oa_id}: {exc}")

            # 2. Related works (same citation neighborhood even without direct citation).
            related_ids = [
                rid
                for r in (work.get("related_works") or [])[: min(eff_limit, 15)]
                for rid in (_clean_text(r).rstrip("/").split("/")[-1],)
                if rid
            ]
            if include_related and related_ids:
                r_params = {"filter": "openalex:" + "|".join(related_ids), "per-page": len(related_ids)}
                r_entry, r_body, r_err = requester.get("snowball_related", "https://api.openalex.org/works", r_params, "json")
                if r_entry.get("raw_response"):
                    rep["raw_responses"].append(r_entry["raw_response"])
                if r_err:
                    rep["gaps"].append(f"Related works fetch failed for {oa_id}: {r_err}")
                else:
                    try:
                        rp = json.loads(r_body)
                        r_results = rp.get("results") if isinstance(rp, dict) else []
                        if not isinstance(r_results, list):
                            raise ValueError("Missing results array in related works")
                        r_ref = {"source": src_tag, "raw_path": r_entry["raw_response"], "sha256": r_entry["sha256"]}
                        for rw in r_results:
                            rec = _parse_openalex_work(rw, src_tag, r_ref)
                            if rec:
                                rec["status_note"] = f"related_to:{oa_id}"
                                raw_records.append(rec)
                                fetched_here += 1
                    except (ValueError, KeyError, TypeError, AttributeError) as exc:
                        r_entry.update(status="parse_failed", error=str(exc))
                        rep["gaps"].append(f"Related works parse failed for {oa_id}: {exc}")

            rep["returned_records"] = fetched_here + (1 if anchor_rec else 0)
            rep["status"] = "partial" if (rep["truncated"] or rep["gaps"]) else "complete"
            source_reports.append(rep)
    finally:
        if owned:
            transport.close()

    records = _deduplicate_records(raw_records, cutoff, recent_months)
    lane_counts = {lane: 0 for lane in ALL_LANES}
    for rec in records:
        lane_counts[rec["lane"]] = lane_counts.get(rec["lane"], 0) + 1
    recent_count = sum(1 for r in records if r["is_recent_window"])
    active_count = sum(1 for r in records if r["is_active_work"])
    failed_sources = [r["query"] for r in source_reports if r["status"] == "failed"]

    summary = {
        "schema_version": 2,
        "query": "snowball:" + ",".join(lbl for lbl, _ in anchors),
        "anchors": anchor_summaries,
        "as_of": cutoff.isoformat(),
        "recent_months": recent_months,
        "started_at": started_at,
        "finished_at": core.now(),
        "output": str(folder),
        "sources_requested": ["openalex_snowball"],
        "failed_sources": failed_sources,
        "source_reports": source_reports,
        "raw_record_count": len(raw_records),
        "unique_records": len(records),
        "counts_by_lane": lane_counts,
        "recent_window_records": recent_count,
        "active_work_records": active_count,
        "crowding_signal": (
            "crowded_or_active_work_detected" if (active_count >= 3 or recent_count >= 12)
            else ("moderate_activity" if (recent_count >= 3 or active_count >= 1) else "sparse_check_query_recall")
        ),
        "crowding_matrix": _compute_crowding_matrix(records),
        "abstract_review": _abstract_review(records),
        "status": "failed" if len(failed_sources) == len(anchors) else ("partial" if any(r["status"] != "complete" for r in source_reports) else "complete"),
        "evidence_states": {"fulltext_read": False, "claim_supported": False, "novelty_status": "UNVERIFIED"},
        "scientific_approval": "none",
        "coverage_note": "OpenAlex forward-citation and related-work snowballing; catches synonym-shifted competitors but is not exhaustive.",
    }

    report_md = _render_landscape_md(summary, records, heading="OpenAlex Citation-Graph Snowball Scan")
    artifacts = requester.artifacts + [
        _write_new_json(folder / "records.json", records),
        _write_new_json(folder / "requests.json", requester.logs),
        _write_new_json(folder / "summary.json", summary),
        _write_new_text(folder / "snowball_report.md", report_md),
    ]
    _write_new_json(
        folder / "manifest.json",
        {
            "schema_version": 1,
            "kind": "idea_radar_snowball",
            "query": summary["query"],
            "as_of": cutoff.isoformat(),
            "created_at": core.now(),
            "artifacts": artifacts,
            "self_hash_excluded": True,
        },
    )
    return summary


def _domestic_plan(text, zh_query, zh_method):
    query = _clean_text(zh_query or text)
    method = _clean_text(zh_method)
    terms = list(dict.fromkeys(q for q in (query, method) if re.search(r"[\u4e00-\u9fff]", q)))
    return dict(status="planned", skill="cnki-literature-review-skill", queries=terms,
                channels=["journal", "thesis"], translation_required=query not in terms,
                method_query_needed=method not in terms or method == query, evidence="UNVERIFIED")


def _cnki_leads(path):
    """Import located metadata only. A journal portal cannot attest to KNS coverage."""
    if path is None:
        return [], dict(status="not_collected", evidence="UNVERIFIED")
    file = isolation.evidence_path(Path(path).absolute().parent, Path(path))
    raw = file.read_bytes()
    payload = core.strict_json(raw, label="cnki")
    if not isinstance(payload, dict) or set(payload) != {"channel", "query", "date", "status", "gap", "records"}:
        raise ValueError("Expected a CNKI search receipt")
    channel, status, rows = payload["channel"], payload["status"], payload["records"]
    if (not all(isinstance(v, str) for k, v in payload.items() if k != "records")
            or channel not in ("kns", "journal_portal") or not payload["query"].strip()
            or status not in ("retrieved", "partial", "blocked", "no_hits") or not isinstance(rows, list)
            or (status in ("blocked", "no_hits") and rows) or (status == "retrieved" and not rows)
            or (status in ("partial", "blocked") and not payload["gap"].strip())):
        raise ValueError("Inconsistent CNKI search status or gap")
    day = date.fromisoformat(payload["date"])
    if day > date.fromisoformat(core.now()[:10]):
        raise ValueError("Future search date")
    leads = []
    for row in rows:
        if (not isinstance(row, dict) or not {"title", "url", "year", "kind"} <= row.keys()
                or row.keys() - {"title", "url", "year", "kind", "doi"}
                or not all(isinstance(v, str) and v.strip() for k, v in row.items() if k != "year")
                or type(row["year"]) is not int or not 1000 <= row["year"] <= day.year + 1
                or row["kind"] not in ("journal", "thesis")
                or ("doi" in row and not re.fullmatch(r"10\.\d{4,9}/\S+", _normalize_doi(row["doi"])))):
            raise ValueError("Invalid CNKI lead")
        uri = urlparse(row["url"])
        if (uri.scheme != "https" or not re.fullmatch(r"(?:[a-z0-9-]+\.)*cnki\.net", uri.netloc.lower())
                or uri.fragment or uri.params or ";" in uri.path or "%" in uri.path
                or not re.fullmatch(r"[a-zA-Z0-9_./~-]+", uri.path)
                or any(k.casefold() not in {"dbcode", "dbname", "filename", "uniplatform", "language", "doi"}
                       or not re.fullmatch(r"[a-zA-Z0-9_./~-]+", value)
                       for k, value in parse_qsl(uri.query, keep_blank_values=True, strict_parsing=True))
                or (channel == "kns" and uri.hostname not in {
                    "kns.cnki.net", "kns8.cnki.net", "kns8s.cnki.net"})
                or not uri.path.strip("/") or re.search(r"[\s\\]", row["url"])
                or (channel == "journal_portal" and (row["kind"] != "journal"
                                                     or not uri.netloc.lower().endswith(".cbpt.cnki.net")))):
            raise ValueError("Expected a matching public CNKI record URL")
        rec = _make_record(source="cnki", lane="domestic_lead", title=row["title"], abstract="",
                           year=row["year"], published_date="", updated_date="", url=row["url"],
                           doi=row.get("doi", ""), publication_type=row["kind"], status_note="metadata_only")
        rec["domestic_leads"] = [row]
        leads.append(rec)
    binding = dict(payload, path=str(file), sha256=_sha256_bytes(raw), evidence="UNVERIFIED",
                   coverage="journal_portal_only" if channel == "journal_portal" else "reported_search_only")
    return leads, binding


def _dataset_page(body, provider):
    payload = core.strict_json(body, label=provider)
    if provider == "openalex":
        rows, count = payload["results"], payload["meta"]["count"]
    else:
        rows, count = payload["message"]["items"], payload["message"]["total-results"]
    if not isinstance(rows, list) or type(count) is not int or count < len(rows):
        raise ValueError("Invalid dataset page")
    leads = []
    for row in rows:
        if not isinstance(row, dict) or row.get("type") != "dataset":
            continue
        if provider == "openalex":
            loc = row.get("primary_location") or {}
            if not isinstance(loc, dict):
                continue
            title, doi = row.get("title"), row.get("doi")
            url, hint = loc.get("landing_page_url") or row.get("id"), loc.get("license")
        else:
            titles = row.get("title")
            title = titles[0] if isinstance(titles, list) and titles else None
            doi, url, hint = row.get("DOI"), row.get("URL"), None
        if (isinstance(title, str) and title.strip() and isinstance(url, str)
                and re.match(r"^https?://[^\s/]+/", url, re.I)):
            identifier = _normalize_doi(doi) if isinstance(doi, str) else ""
            software_hint = "/cran.package." in identifier or row.get("subtype") == "software"
            leads.append(dict(provider=provider, title=title, url=url, doi=identifier,
                              license_hint=hint, eligibility="UNVERIFIED",
                              check="distinguish_software_from_data" if software_hint else "verify_original_data"))
    return leads, count, len(rows) - len(leads)


def search_datasets(query, output, *, limit=10, transport=None, timeout=20, min_interval=0.35):
    """Public concept search only. Preserve independent source counts, including failed searches."""
    _positive_int(limit, "limit", 100)
    if not isinstance(query, str) or not query.strip() or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Provide public search terms and a positive timeout")
    isolation.check_io(core.ROOT, output=output)
    folder = Path(output).resolve()
    folder.mkdir(parents=True, exist_ok=False)
    client = _RadarRequester(transport or _default_session(), folder / "raw", timeout, min_interval)
    sources = {}
    records = []
    try:
        for provider, url, params in (
            ("openalex", "https://api.openalex.org/works", {"search": query, "per-page": limit}),
            ("crossref", "https://api.crossref.org/works", {"query": query, "rows": limit}),
        ):
            log, body, error = client.get(provider, url, dict(params, filter="type:dataset"), "json")
            if error:
                sources[provider] = dict(status="failed", reason=log["status"])
                continue
            try:
                leads, count, skipped = _dataset_page(body, provider)
            except (ValueError, KeyError, TypeError) as exc:
                sources[provider] = dict(status="failed", reason=f"invalid_response:{type(exc).__name__}")
                continue
            records.extend(leads)
            sources[provider] = dict(total=count, shown=len(leads), skipped=skipped,
                                     truncated=count > len(leads) + skipped,
                                     status="partial" if skipped or (count and not leads) else "ok" if count else "no_hits")
    finally:
        if transport is None:
            client.transport.close()
    statuses = {s["status"] for s in sources.values()}
    status = ("failed" if statuses == {"failed"} else "partial" if statuses & {"failed", "partial"}
              else "ok" if records else "no_hits")
    result = dict(status=status, query=query, sources=sources, records=records, scientific_approval="none",
                  note="First page per provider. Verify codebook, overlap, version, license and access with the owner.")
    artifacts = [*client.artifacts, _write_new_json(folder / "requests.json", client.logs),
                 _write_new_json(folder / "datasets.json", result)]
    _write_new_json(folder / "manifest.json", dict(kind="dataset_leads", created_at=core.now(), artifacts=artifacts))
    return result


def build_query_plan(
    *,
    output,
    query: str | None = None,
    facets: dict | None = None,
    zh_query: str | None = None,
    zh_method: str | None = None,
    strip_terms: list[str] | None = None,
    as_of: str | None = None,
) -> dict:
    """Build a deterministic 5-angle adversarial prior-art & scoop-risk query plan."""
    if not query and facets is None:
        raise ValueError("Provide --query or --facets JSON")
    if facets is not None and not isinstance(facets, dict):
        raise ValueError("--facets JSON must be an object mapping facet names to strings")
    cutoff = date.fromisoformat(as_of or core.now()[:10])
    facets_clean = {k: _clean_text((facets or {}).get(k, "")) for k in FACET_KEYS}
    combined = _clean_text(query or " ".join(v for v in facets_clean.values() if v))
    if not combined:
        raise ValueError("Empty query/facets input")
    extra_strip = {t.strip().lower() for t in (strip_terms or []) if t.strip()}

    exact_terms = _distinctive_terms(combined, strip_domain=False, limit=8)
    method_source = " ".join(filter(None, [facets_clean["method_mechanism"], facets_clean["estimand"], query or ""]))
    method_terms = _distinctive_terms(method_source, strip_domain=True, extra_strip=extra_strip, limit=7)
    failure_source = " ".join(filter(None, [facets_clean["assumption_or_failure_mode"], facets_clean["estimand"], facets_clean["problem"], query or ""]))
    failure_terms = _distinctive_terms(failure_source, strip_domain=True, extra_strip=extra_strip, limit=7)
    scoop_source = " ".join(filter(None, [facets_clean["method_mechanism"], facets_clean["population_domain"], facets_clean["problem"], query or ""]))
    scoop_terms = _distinctive_terms(scoop_source, strip_domain=False, limit=6)
    baseline_terms = _distinctive_terms(
        " ".join(filter(None, [facets_clean["estimand"], facets_clean["method_mechanism"], query or ""])),
        strip_domain=True,
        extra_strip=extra_strip,
        limit=5,
    )

    combined_low = combined.lower()
    stripped_hits = {
        term
        for term in (DEFAULT_DOMAIN_STRIP_TERMS | extra_strip)
        if (
            term in combined_low
            if re.search(r"[\u4e00-\u9fff]", term)
            else bool(re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", combined_low))
        )
    }

    angles = [
        {
            "id": "A1_exact_core",
            "query_angle": "exact_core",
            "purpose": "Direct overlap check combining target domain, estimand, and method.",
            "query": " ".join(exact_terms) or combined,
            "recommended_sources": ["pubmed", "openalex"],
        },
        {
            "id": "A2_method_domain_stripped",
            "query_angle": "method_domain_stripped",
            "purpose": "Strip dataset/disease names to catch identical statistical/methodological ideas already published in adjacent domains.",
            "query": " ".join(method_terms) or combined,
            "recommended_sources": ["openalex", "arxiv", "pubmed", "github", "r_universe"],
            "stripped_domain_terms": sorted(stripped_hits),
        },
        {
            "id": "A3_estimand_failure_mode",
            "query_angle": "estimand_failure_mode",
            "purpose": "Target the underlying assumption violation or failure mode regardless of method naming.",
            "query": (" ".join(failure_terms) + " bias variance coverage sensitivity").strip(),
            "recommended_sources": ["openalex", "pubmed", "arxiv"],
        },
        {
            "id": "A4_active_work_scoop",
            "query_angle": "active_work_scoop",
            "purpose": "Active-work scoop-risk sweep across preprints, registered protocols, NIH funded grants, clinical trials, R packages, and GitHub repositories.",
            "query": " ".join(scoop_terms) or combined,
            "recommended_sources": ["arxiv", "openalex", "clinicaltrials", "osf", "nih_reporter", "github", "r_universe"],
        },
        {
            "id": "A5_simple_baseline_falsifier",
            "query_angle": "simple_baseline_falsifier",
            "purpose": "Search whether a simple existing baseline, tutorial, R package, or practical guidance already resolves this problem.",
            "query": (" ".join(baseline_terms) + " tutorial practical guidance comparison benchmark").strip(),
            "recommended_sources": ["pubmed", "openalex", "github", "r_universe"],
        },
    ]

    plan = {
        "schema_version": 2,
        "kind": "adversarial_query_plan",
        "as_of": cutoff.isoformat(),
        "created_at": core.now(),
        "execution_status": "planned",
        "scientific_review_status": "UNVERIFIED",
        "scientific_approval": "none",
        "input_query": query,
        "input_facets": facets_clean,
        "domestic_search": _domestic_plan(combined, zh_query, zh_method or facets_clean["method_mechanism"]),
        "angles": angles,
        "note": "Deterministic query expansion plan only. Refine synonyms/MeSH and run `epistat radar snowball` on anchor DOIs; running a plan does not verify novelty.",
    }

    folder = Path(output).resolve()
    folder.mkdir(parents=True, exist_ok=False)
    lines = [
        "# 5-Angle Adversarial Prior-Art & Scoop-Risk Query Plan",
        "",
        f"- **As-of:** `{cutoff.isoformat()}` | **Status:** `planned` / `UNVERIFIED`",
        "",
    ]
    domestic = plan["domestic_search"]
    lines += ["## 中文反证检索（待执行）", *[f"- {q}" for q in domestic["queries"]]]
    if domestic["translation_required"] or domestic["method_query_needed"]:
        lines.append("- 补充中文主题词、同义词和去除疾病或数据集名称后的机制检索词。")
    lines += ["查知网期刊与学位论文，保存原件定位及受阻范围，用 --cnki 并入碰撞核对。", ""]
    for a in angles:
        srcs = ",".join(a["recommended_sources"])
        safe_q = _ps_escape(a["query"])
        lines += [
            f"## {a['id']} (`{a['query_angle']}`)",
            f"- **Why:** {a['purpose']}",
            f"- **Query:** `{a['query']}`",
            f"- **Sources:** `{srcs}`",
            f"- **Run:** `.\\.venv\\Scripts\\python.exe -m epistat radar scan --query \"{safe_q}\" --sources {srcs} --as-of {cutoff.isoformat()} --output <new_scan_dir>`",
            "",
        ]
    artifacts = [
        _write_new_json(folder / "query_plan.json", plan),
        _write_new_text(folder / "query_plan.md", "\n".join(lines)),
    ]
    _write_new_json(
        folder / "manifest.json",
        {
            "schema_version": 1,
            "kind": "idea_radar_query_plan",
            "created_at": core.now(),
            "artifacts": artifacts,
            "self_hash_excluded": True,
        },
    )
    return plan


def _load_verified_scan(scan_dir: Path, *, verified: dict | None = None) -> tuple[list[dict], dict]:
    """Fail-closed loader: requires manifest.json binding records.json, summary.json, and all listed files."""
    folder = Path(scan_dir).resolve()
    manifest_path = folder / "manifest.json"
    if not manifest_path.is_file() or manifest_path.resolve() != manifest_path or manifest_path.stat().st_nlink != 1:
        raise ValueError(f"Scan directory missing manifest.json or ambiguous ownership (fail-closed): {folder}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    if not isinstance(manifest, dict) or manifest.get("kind") not in {"idea_radar_scan", "idea_radar_snowball"}:
        raise ValueError(f"Unsupported or invalid scan manifest kind in {folder}")
    art_list = manifest.get("artifacts")
    if not isinstance(art_list, list) or not art_list:
        raise ValueError(f"Scan manifest has no recorded artifacts: {folder}")

    verified_paths: set[str] = set()
    for art in art_list:
        if not isinstance(art, dict) or not isinstance(art.get("path"), str) or not isinstance(art.get("sha256"), str):
            raise ValueError(f"Malformed artifact entry in scan manifest: {folder}")
        rel = art["path"]
        p = (folder / rel).resolve()
        if (not p.is_relative_to(folder) or not p.is_file() or p != folder / rel
                or p.stat().st_nlink != 1 or Path(rel).is_absolute()):
            raise ValueError(f"Scan artifact missing or escapes scan dir: {rel} in {folder}")
        if _sha256_file(p) != art["sha256"]:
            raise ValueError(f"Scan artifact SHA-256 mismatch: {rel} in {folder}")
        verified_paths.add(p.relative_to(folder).as_posix())
        if verified is not None:
            verified[p] = art["sha256"]

    for required_file in ("records.json", "summary.json"):
        if required_file not in verified_paths:
            raise ValueError(f"Scan manifest omits required file '{required_file}': {folder}")

    records_path = folder / "records.json"
    records = json.loads(records_path.read_text(encoding="utf-8-sig"))
    if not isinstance(records, list) or not all(isinstance(row, dict) for row in records):
        raise ValueError(f"Invalid records.json in {folder}")
    for row in records:
        for key in ("sources", "lanes", "raw_artifacts"):
            expected = dict if key == "raw_artifacts" else str
            items = row.get(key, [])
            if not isinstance(items, list) or any(not isinstance(v, expected) for v in items):
                raise ValueError(f"Invalid {key} in cached scan. Scan again.")
    meta = {
        "scan_dir": str(folder),
        "kind": manifest["kind"],
        "records_sha256": _sha256_file(records_path),
        "manifest_sha256": _sha256_file(manifest_path),
        "record_count": len(records),
    }
    return records, meta


def _extract_candidates(payload) -> list[dict]:
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = payload.get("candidates") or payload.get("contributions") or []
    else:
        raise ValueError("Candidates input must be a JSON object or array")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Candidates input contains no candidates")
    normalized = []
    for idx, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise ValueError(f"Candidate entry {idx} is not an object")
        cid = _clean_text(row.get("id") or f"C{idx}")
        title = _clean_text(row.get("title") or row.get("method_definition") or cid)
        raw_facets = row.get("facets") if isinstance(row.get("facets"), dict) else {}
        facets = {
            "problem": _clean_text(raw_facets.get("problem") or row.get("public_health_value") or row.get("public_health_significance") or title),
            "population_domain": _clean_text(raw_facets.get("population_domain") or row.get("population") or ""),
            "estimand": _clean_text(raw_facets.get("estimand") or row.get("estimand") or ""),
            "assumption_or_failure_mode": _clean_text(raw_facets.get("assumption_or_failure_mode") or row.get("limitation") or row.get("hypothesis") or ""),
            "method_mechanism": _clean_text(raw_facets.get("method_mechanism") or row.get("mechanism") or row.get("method_definition") or row.get("difference") or ""),
            "evaluation_regime": _clean_text(raw_facets.get("evaluation_regime") or row.get("minimal_test") or row.get("decisive_experiment") or ""),
        }
        full_text = " ".join(
            _clean_text(x)
            for x in [
                title,
                *facets.values(),
                row.get("hypothesis", ""),
                row.get("difference", ""),
                row.get("baseline", ""),
            ]
            if _clean_text(x)
        )
        method_core_text = _strip_domain_from_text(
            " ".join(filter(None, [facets["method_mechanism"], facets["assumption_or_failure_mode"], facets["estimand"]]))
        ) or full_text
        normalized.append({
            "id": cid,
            "title": title,
            "decision": _clean_text(row.get("decision") or row.get("disposition") or "pending"),
            "facets": facets,
            "full_text": full_text,
            "method_core_text": method_core_text,
        })
    return normalized


def _tfidf_vectors(texts: list[str]) -> list[dict[str, float]]:
    tokenized = [_tokenize(t) for t in texts]
    n_docs = max(1, len(tokenized))
    df: Counter[str] = Counter()
    for toks in tokenized:
        df.update(set(toks))
    vectors: list[dict[str, float]] = []
    for toks in tokenized:
        tf = Counter(toks)
        vec: dict[str, float] = {}
        norm_sq = 0.0
        for tok, count in tf.items():
            idf = math.log((n_docs + 1.0) / (df[tok] + 1.0)) + 1.0
            weight = (1.0 + math.log(count)) * idf
            vec[tok] = weight
            norm_sq += weight * weight
        norm = math.sqrt(norm_sq) or 1.0
        vectors.append({tok: w / norm for tok, w in vec.items()})
    return vectors


def _sparse_cosine(a: dict[str, float], b: dict[str, float]) -> float:
    if not a or not b:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    return sum(v * b[k] for k, v in a.items() if k in b)


def _facet_recall(facet_text: str, doc_tokens: set[str], *, strip_domain: bool = False) -> tuple[float, list[str]]:
    text = _strip_domain_from_text(facet_text) if strip_domain else facet_text
    ftoks = list(dict.fromkeys(_tokenize(text)))
    if not ftoks:
        return 0.0, []
    matched = [t for t in ftoks if t in doc_tokens]
    return len(matched) / len(ftoks), matched[:12]


E5_CALIBRATION_BANDS: dict[str, tuple[float, float]] = {
    "query_passage_en_en": (0.825, 0.920),
    "query_passage_zh_zh": (0.880, 0.950),
    "query_passage_cross_script": (0.795, 0.870),
    "passage_passage_en_en": (0.860, 0.950),
    "passage_passage_zh_zh": (0.915, 0.975),
    "passage_passage_cross_script": (0.805, 0.880),
}


def _encode_chunked_embeddings(root: Path, texts: list[str], *, kind: str):
    """Tokenizer-exact chunking (for both query and passage) + local offline E5 encoding (never enters public vector cache)."""
    import numpy as np
    from . import embeddings

    safe_texts = [_clean_text(t) or "empty" for t in texts]
    chunk_lists = embeddings.chunk_texts(root, safe_texts, kind=kind)

    flat_chunks: list[str] = []
    spans: list[tuple[int, int]] = []
    for chunks in chunk_lists:
        start = len(flat_chunks)
        valid_chunks = [c for c in chunks if isinstance(c, dict) and _clean_text(c.get("text"))]
        if not valid_chunks:
            flat_chunks.append("empty")
        else:
            # Bound per-document chunks to first 3 chunks (title+abstract/core) for bounded latency.
            for c in valid_chunks[:3]:
                flat_chunks.append(c["text"])
        spans.append((start, len(flat_chunks)))

    # Private idea drafts MUST pass public_flags=[False] so they never enter library/vectors/.
    vectors, identity = embeddings.encode_vectors(
        root,
        flat_chunks,
        kind=kind,
        public_flags=[False] * len(flat_chunks),
    )
    arr = np.asarray(vectors, dtype=np.float32)
    return arr, spans, identity


def _max_chunk_sim(query_mat, q_span: tuple[int, int], doc_mat, d_span: tuple[int, int]) -> float:
    q_slice = query_mat[q_span[0] : q_span[1]]
    d_slice = doc_mat[d_span[0] : d_span[1]]
    if len(q_slice) == 0 or len(d_slice) == 0:
        return 0.0
    sims = q_slice @ d_slice.T
    return float(sims.max())


def _is_cjk_heavy(text: str) -> bool:
    cleaned = _clean_text(text)
    if not cleaned:
        return False
    cjk = len(re.findall(r"[\u4e00-\u9fff]", cleaned))
    return (cjk / len(cleaned)) >= 0.15


def _e5_calibration_band(text_a: str, text_b: str, *, symmetric: bool = False) -> tuple[float, float]:
    """Empirical (unrelated_floor, true_match_ceiling) band for pinned multilingual-e5-small."""
    cjk_a, cjk_b = _is_cjk_heavy(text_a), _is_cjk_heavy(text_b)
    prefix = "passage_passage" if symmetric else "query_passage"
    if cjk_a and cjk_b:
        return E5_CALIBRATION_BANDS[f"{prefix}_zh_zh"]
    if not cjk_a and not cjk_b:
        return E5_CALIBRATION_BANDS[f"{prefix}_en_en"]
    return E5_CALIBRATION_BANDS[f"{prefix}_cross_script"]


def _calibrate_e5_cosine(raw_cos: float, *, floor: float, ceiling: float = 1.0) -> float:
    """Rescale anisotropic E5 cosine similarity from empirical [floor, ceiling] into [0, 1]."""
    if ceiling <= floor:
        raise ValueError("ceiling must exceed floor")
    if raw_cos <= floor:
        return 0.0
    if raw_cos >= ceiling:
        return 1.0
    return (raw_cos - floor) / (ceiling - floor)


def _infer_enclosing_study(root: Path, path: Path) -> str | None:
    studies_dir = (root / "studies").resolve()
    resolved = path.resolve()
    if resolved.is_relative_to(studies_dir):
        rel = resolved.relative_to(studies_dir)
        if rel.parts:
            return rel.parts[0]
    return None


def _dedup_corpus_across_scans(items: list[dict]) -> list[dict]:
    """Multi-key deduplication of records merged across scan dirs before TF-IDF / E5 scoring."""
    labels = _work_labels([(r, bool(r.get("post_cutoff"))) for r in items])
    groups = {}
    for label, rec in zip(labels, items):
        if label not in groups:
            groups[label] = {**deepcopy(rec), "record_id": f"C{len(groups) + 1:04d}"}
            continue
        existing = groups[label]
        _merge_record_fields(existing, rec)
        if rec.get("domestic_leads"):
            existing.setdefault("domestic_leads", []).extend(rec["domestic_leads"])
        existing["lane"] = _select_primary_lane(existing["lanes"])
        existing["is_active_work"] = bool(existing.get("is_active_work") or rec.get("is_active_work"))
        existing["is_recent_window"] = bool(existing.get("is_recent_window") or rec.get("is_recent_window"))
        existing.pop("active_hint", None)
    for item in groups.values():
        _check_abstracts(item)
    return list(groups.values())


def check_overlap(
    candidates_path,
    scan_dirs: list[str | Path],
    output,
    *,
    top_k: int = 8,
    cnki_path: str | Path | None = None,
    semantic: bool = False,
    include_local_studies: bool | None = None,
    exclude_studies: list[str] | None = None,
    compare_studies: list[str] | None = None,
    project_root: Path | None = None,
) -> dict:
    """Compute local facet-level, lexical, and optional calibrated offline E5 collision & proximity signals."""
    _positive_int(top_k, "top_k", 50)
    named = _named_studies(compare_studies)
    if include_local_studies is True and not named:
        raise ValueError("Local comparisons require an explicit --compare-study ID")
    if include_local_studies is False and named:
        raise ValueError("Cannot both select and disable comparison studies")
    if cnki_path is not None:
        isolation.check_io(project_root or core.ROOT, candidates_path, cnki_path, *scan_dirs, output=output)
    domestic, receipt = _cnki_leads(cnki_path)
    cand_file = Path(candidates_path).resolve()
    if not cand_file.is_file():
        raise ValueError(f"Candidates file not found: {cand_file}")
    cand_sha = _sha256_file(cand_file)
    candidates = _extract_candidates(json.loads(cand_file.read_text(encoding="utf-8-sig")))

    root = Path(project_root or core.ROOT).resolve()
    excluded = {s.strip() for s in (exclude_studies or []) if s and s.strip()}
    inferred_study = _infer_enclosing_study(root, cand_file)
    if inferred_study:
        excluded.add(inferred_study)

    raw_corpus: list[dict] = []
    scan_bindings: list[dict] = []
    for sd in scan_dirs:
        recs, meta = _load_verified_scan(Path(sd))
        scan_bindings.append(meta)
        for r in recs:
            # Never replay private history from a cached scan. A named comparison is read afresh below.
            if _internal_record(r):
                continue
            item = deepcopy(r)
            item["_scan_dir"] = meta["scan_dir"]
            raw_corpus.append(item)

    comparison_gaps = []
    if named:
        local_recs, local_info = _scan_local_studies(
            root,
            "local_studies_overlap",
            compare_studies=named, exclude_studies=excluded,
            exclude_paths={cand_file},
        )
        comparison_gaps = local_info["gaps"]
        for r in local_recs:
            r["is_recent_window"] = False
            r["is_active_work"] = bool(r.get("active_hint", False))
            r.pop("active_hint", None)
            raw_corpus.append(r)

    corpus = _dedup_corpus_across_scans(raw_corpus + domestic)
    if not corpus:
        raise ValueError("No prior-art or local study records available to compare against (after excluding self)")

    doc_texts = [_search_text(r, context=True) for r in corpus]
    cand_texts = [c["full_text"] for c in candidates]
    all_vecs = _tfidf_vectors(cand_texts + doc_texts)
    cand_vecs = all_vecs[: len(candidates)]
    doc_vecs = all_vecs[len(candidates) :]
    doc_token_sets = [set(_tokenize(t)) for t in doc_texts]

    semantic_meta = {
        "enabled": False,
        "model_identity": None,
        "calibration_bands": {k: list(v) for k, v in E5_CALIBRATION_BANDS.items()},
    }
    q_all_mat = q_full_spans = q_meth_spans = None
    p_all_mat = p_cand_spans = p_doc_spans = None
    if semantic:
        # Batch all query texts and all passage texts to halve local E5 worker startups.
        n_cands = len(candidates)
        method_core_texts = [c["method_core_text"] for c in candidates]
        q_all_mat, q_all_spans, ident = _encode_chunked_embeddings(root, cand_texts + method_core_texts, kind="query")
        q_full_spans = q_all_spans[:n_cands]
        q_meth_spans = q_all_spans[n_cands:]
        p_all_mat, p_all_spans, _ = _encode_chunked_embeddings(root, cand_texts + doc_texts, kind="passage")
        p_cand_spans = p_all_spans[:n_cands]
        p_doc_spans = p_all_spans[n_cands:]
        semantic_meta.update(enabled=True, model_identity=ident)

    candidate_reports = []
    for ci, cand in enumerate(candidates):
        scored = []
        for di, doc in enumerate(corpus):
            lex = _sparse_cosine(cand_vecs[ci], doc_vecs[di])
            facet_scores = {}
            matched_terms: dict[str, list[str]] = {}
            for fk in FACET_KEYS:
                strip = fk in ("method_mechanism", "estimand", "assumption_or_failure_mode")
                score, hits = _facet_recall(cand["facets"][fk], doc_token_sets[di], strip_domain=strip)
                facet_scores[fk] = round(score, 4)
                if hits:
                    matched_terms[fk] = hits
            method_est_lex = max(
                facet_scores["method_mechanism"],
                0.5 * (facet_scores["method_mechanism"] + facet_scores["estimand"]),
            )
            sem_raw = sem_cal = method_sem_raw = method_sem_cal = None
            if semantic and q_all_mat is not None and p_all_mat is not None:
                floor_full, ceil_full = _e5_calibration_band(cand["full_text"], doc_texts[di], symmetric=False)
                floor_meth, ceil_meth = _e5_calibration_band(cand["method_core_text"], doc_texts[di], symmetric=False)
                sem_raw = _max_chunk_sim(q_all_mat, q_full_spans[ci], p_all_mat, p_doc_spans[di])
                sem_cal = _calibrate_e5_cosine(sem_raw, floor=floor_full, ceiling=ceil_full)
                method_sem_raw = _max_chunk_sim(q_all_mat, q_meth_spans[ci], p_all_mat, p_doc_spans[di])
                method_sem_cal = _calibrate_e5_cosine(method_sem_raw, floor=floor_meth, ceiling=ceil_meth)
                method_signal = max(method_est_lex, 0.7 * method_sem_cal)
                combined_score = 0.40 * sem_cal + 0.35 * lex + 0.25 * method_signal
            else:
                combined_score = 0.55 * lex + 0.45 * method_est_lex

            colliding_facets = [fk for fk, sc in facet_scores.items() if sc >= 0.35]
            if method_sem_cal is not None and method_sem_cal >= 0.55 and "method_mechanism" not in colliding_facets:
                colliding_facets.append("method_mechanism")
            scored.append({
                "record_id": doc.get("record_id", f"C{di + 1:04d}"),
                "lane": doc.get("lane", "unknown"),
                "lanes": doc.get("lanes", [doc.get("lane", "unknown")]),
                "sources": doc.get("sources", []),
                "domestic_leads": doc.get("domestic_leads", []),
                "title": doc.get("title", ""),
                "year": doc.get("year"),
                "url": doc.get("url", ""),
                "doi": doc.get("doi", ""),
                "pmid": doc.get("pmid", ""),
                "nct_id": doc.get("nct_id", ""),
                "nih_project_num": doc.get("nih_project_num", ""),
                "arxiv_id": doc.get("arxiv_id", ""),
                "repo_full_name": doc.get("repo_full_name", ""),
                "r_package": doc.get("r_package", ""),
                "status_note": doc.get("status_note", ""),
                "abstract_status": doc.get("abstract_status"),
                "is_active_work": bool(doc.get("is_active_work", False)),
                "is_recent_window": bool(doc.get("is_recent_window", False)),
                "combined_score": round(combined_score, 4),
                "lexical_cosine": round(lex, 4),
                "semantic_cosine": round(sem_raw, 4) if sem_raw is not None else None,
                "semantic_calibrated": round(sem_cal, 4) if sem_cal is not None else None,
                "method_semantic_calibrated": round(method_sem_cal, 4) if method_sem_cal is not None else None,
                "facet_overlap": facet_scores,
                "colliding_facets": colliding_facets,
                "matched_terms": matched_terms,
            })

        scored.sort(key=lambda x: (-x["combined_score"], -x["lexical_cosine"], x["record_id"]))
        external_scored = [m for m in scored if m["lane"] != "internal_study"]
        internal_scored = [m for m in scored if m["lane"] == "internal_study"]
        top_matches = scored[:top_k]
        top_external_matches = external_scored[:top_k]
        top_internal_matches = internal_scored[:3]

        # Scan the FULL scored corpus (not just top_k!) separating external prior art from internal notes.
        active_hits = [
            m for m in external_scored
            if m["is_active_work"]
            and (m["combined_score"] >= 0.28 or (m["semantic_calibrated"] or 0.0) >= 0.50)
        ]
        method_transfer_hits = [
            m for m in external_scored
            if (m["facet_overlap"]["method_mechanism"] >= 0.45 or (m["method_semantic_calibrated"] or 0.0) >= 0.55)
            and m["facet_overlap"]["population_domain"] < 0.25
        ]
        internal_reject_hits = [
            m for m in internal_scored
            if (
                "decision=reject" in m.get("status_note", "")
                or "innovation_audit" in m.get("status_note", "")
            )
            and (
                m["combined_score"] >= 0.35
                or (m["lexical_cosine"] >= 0.14 and (m["semantic_calibrated"] or 0.0) >= 0.45)
                or (m["lexical_cosine"] >= 0.25)
            )
        ]
        strong_hits = [
            m for m in external_scored
            if m["combined_score"] >= 0.35 or (m["semantic_calibrated"] or 0.0) >= 0.60
        ]

        alerts = []
        if active_hits:
            alerts.append("active_work_scoop_alert")
        if method_transfer_hits:
            alerts.append("method_transfer_collision_alert")
        if internal_reject_hits:
            alerts.append("internal_prior_rejection_alert")
        if strong_hits:
            alerts.append("high_collision_alert")
        if not alerts:
            alerts.append("low_retrieval_overlap_check_recall")

        candidate_reports.append({
            "candidate_id": cand["id"],
            "title": cand["title"],
            "decision": cand["decision"],
            "triage_alerts": alerts,
            "top_score": top_matches[0]["combined_score"] if top_matches else 0.0,
            "top_external_score": top_external_matches[0]["combined_score"] if top_external_matches else 0.0,
            "active_work_collision_count": len(active_hits),
            "top_active_work_matches": active_hits[:5],
            "top_external_matches": top_external_matches,
            "top_internal_matches": top_internal_matches,
            "top_matches": top_matches,
            "top_domestic_matches": [m for m in external_scored if m["domestic_leads"]][:top_k],
        })

    # Intra-pool candidate proximity matrix (language-pair-calibrated passage:passage).
    intra_pool_pairs = []
    for i in range(len(candidates)):
        for j in range(i + 1, len(candidates)):
            lex = _sparse_cosine(cand_vecs[i], cand_vecs[j])
            sem_raw = sem_cal = None
            if semantic and p_all_mat is not None:
                floor_pp, ceil_pp = _e5_calibration_band(candidates[i]["full_text"], candidates[j]["full_text"], symmetric=True)
                sem_raw = _max_chunk_sim(p_all_mat, p_cand_spans[i], p_all_mat, p_cand_spans[j])
                sem_cal = _calibrate_e5_cosine(sem_raw, floor=floor_pp, ceiling=ceil_pp)
            toks_i = set(_tokenize(candidates[i]["facets"]["method_mechanism"] + " " + candidates[i]["facets"]["estimand"]))
            toks_j = set(_tokenize(candidates[j]["facets"]["method_mechanism"] + " " + candidates[j]["facets"]["estimand"]))
            jaccard = (len(toks_i & toks_j) / len(toks_i | toks_j)) if (toks_i and toks_j) else 0.0
            score = (0.45 * sem_cal + 0.35 * lex + 0.20 * jaccard) if sem_cal is not None else (0.60 * lex + 0.40 * jaccard)
            near_dup = bool(
                score >= 0.42
                or jaccard >= 0.45
                or (sem_cal is not None and sem_cal >= 0.50 and lex >= 0.15)
                or (sem_cal is not None and sem_cal >= 0.62)
            )
            intra_pool_pairs.append({
                "candidate_a": candidates[i]["id"],
                "candidate_b": candidates[j]["id"],
                "lexical_cosine": round(lex, 4),
                "semantic_cosine": round(sem_raw, 4) if sem_raw is not None else None,
                "semantic_calibrated": round(sem_cal, 4) if sem_cal is not None else None,
                "mechanism_estimand_jaccard": round(jaccard, 4),
                "proximity_score": round(score, 4),
                "near_duplicate_flag": near_dup,
            })
    intra_pool_pairs.sort(key=lambda x: (-x["proximity_score"], x["candidate_a"], x["candidate_b"]))

    report = {
        "schema_version": 2,
        "kind": "idea_overlap_audit",
        "created_at": core.now(),
        "candidates_path": str(cand_file),
        "candidates_sha256": cand_sha,
        "excluded_studies": sorted(excluded),
        "compared_studies": sorted(set(named) - excluded),
        "comparison_gaps": comparison_gaps,
        "abstract_review": _abstract_review(corpus),
        "scan_bindings": scan_bindings,
        "domestic_search": receipt,
        "corpus_size": len(corpus),
        "semantic_mode": semantic_meta,
        "candidate_reports": candidate_reports,
        "intra_pool_proximity": intra_pool_pairs,
        "scientific_approval": "none",
        "novelty_verified": False,
        "anti_illusion_warning": (
            "Lexical, facet, and calibrated local E5 similarity scores are retrieval triage signals ONLY. "
            "Low scores NEVER prove originality (may indicate narrow queries or vocabulary shift); "
            "high scores require reading primary texts before killing or pivoting a candidate."
        ),
    }

    folder = Path(output).resolve()
    folder.mkdir(parents=True, exist_ok=False)

    md_lines = [
        "# Candidate Prior-Art Collision & Intra-Pool Proximity Audit",
        f"- CNKI {receipt['status']} ({receipt.get('coverage', 'unknown')}) · {len(domestic)} metadata leads. "
        "No automatic originality or full-text credit.",
        "",
        f"- **Candidates Input:** `{cand_file.name}` (`sha256={cand_sha[:16]}...`)",
        f"- **Corpus Size (deduplicated):** {len(corpus)} records | **Offline E5 Semantic:** `{semantic_meta['enabled']}` | **Excluded self studies:** `{', '.join(sorted(excluded)) or 'none'}`",
        f"- **Guardrail:** `{report['anti_illusion_warning']}`",
        _abstract_notice(report),
        "",
        "## Per-Candidate Collision Summary",
        "",
        "| Candidate | Alerts | Top External Score | Active-Work Collisions | Top Closest External Match |",
        "|---|---|---:|---:|---|",
    ]
    for cr in candidate_reports:
        top = cr["top_external_matches"][0] if cr["top_external_matches"] else (cr["top_matches"][0] if cr["top_matches"] else None)
        top_desc = f"{top['record_id']} (`{top['lane']}`, {top['year'] or 'n.d.'}) {top['title'][:70]}" if top else "none"
        md_lines.append(
            f"| {cr['candidate_id']} | {', '.join(cr['triage_alerts'])} | {cr['top_external_score']:.3f} | {cr['active_work_collision_count']} | {top_desc} |"
        )
    flagged_pairs = [p for p in intra_pool_pairs if p["near_duplicate_flag"]]
    md_lines += ["", "## Intra-Pool Near-Duplicate Alerts", ""]
    if not flagged_pairs:
        md_lines.append("- No candidate pair crossed the automated proximity threshold (still inspect conceptual/mechanism overlap manually).")
    else:
        for p in flagged_pairs:
            sem_part = f", sem_cal={p['semantic_calibrated']:.3f} (raw={p['semantic_cosine']:.3f})" if p["semantic_calibrated"] is not None else ""
            md_lines.append(
                f"- **{p['candidate_a']} vs {p['candidate_b']}**: proximity={p['proximity_score']:.3f}, "
                f"mechanism/estimand Jaccard={p['mechanism_estimand_jaccard']:.3f}, lexical={p['lexical_cosine']:.3f}{sem_part}"
            )
    for cr in candidate_reports:
        md_lines += ["", f"### {cr['candidate_id']}: {cr['title']}", f"- Alerts: `{', '.join(cr['triage_alerts'])}`"]
        md_lines.append("- **Top External Prior-Art / Active-Work Matches:**")
        for m in cr["top_external_matches"][:5]:
            facets_str = ", ".join(m["colliding_facets"]) or "none>=0.35"
            sem_part = (
                f", sem_cal={m['semantic_calibrated']:.3f}, meth_sem_cal={m['method_semantic_calibrated']:.3f}"
                if m["semantic_calibrated"] is not None
                else ""
            )
            md_lines.append(
                f"  - **{m['record_id']}** (`{m['lane']}`, {m['year'] or 'n.d.'}, score={m['combined_score']:.3f}, "
                f"lex={m['lexical_cosine']:.3f}{sem_part}, colliding_facets={facets_str}): {m['title']} — {m['url']}"
            )
        if cr["top_internal_matches"]:
            md_lines.append("- **Closest Local Prior-Study Records:**")
            for im in cr["top_internal_matches"][:2]:
                md_lines.append(f"  - `{im['record_id']}` (score={im['combined_score']:.3f}, lex={im['lexical_cosine']:.3f}): {im['title']}")
        if cr["top_active_work_matches"]:
            md_lines.append("- **Active-Work Scoop Matches:**")
            for am in cr["top_active_work_matches"][:3]:
                md_lines.append(f"  - `{am['record_id']}` (`{am['lane']}`, {am['year'] or 'n.d.'}, score={am['combined_score']:.3f}): {am['title']} — {am['url']}")

    artifacts = [
        _write_new_json(folder / "overlap_report.json", report),
        _write_new_text(folder / "overlap_report.md", "\n".join(md_lines) + "\n"),
    ]
    _write_new_json(
        folder / "manifest.json",
        {
            "schema_version": 1,
            "kind": "idea_radar_overlap_audit",
            "created_at": core.now(),
            "artifacts": artifacts,
            "self_hash_excluded": True,
        },
    )
    return report


def _safe_bound_path(folder, relative, fallback, verified, expected=None):
    if not relative:
        return fallback
    if isinstance(relative, str) and not Path(relative).is_absolute():
        path = folder / relative
        if (path in verified and path.resolve() == path and path.stat().st_nlink == 1
                and (expected is None or expected == verified[path]) and _sha256_file(path) == verified[path]):
            return path
    raise ValueError("A cached source file is not bound by the scan manifest. Scan again.")


def _search_source(folder, summary, report, verified):
    """Use the same source report and raw response during export and cycle validation."""
    source = report["source"]
    internal = source == "local_studies"
    database = report.get("database") or ("openalex_snowball" if source.startswith("openalex_snowball") else source)
    raw = _safe_bound_path(folder, report.get("primary_raw_response") or (report.get("raw_responses") or [None])[-1],
                           folder / "manifest.json", verified)
    lane = report.get("lane", "multi_lane")
    covered = report.get("covered_lanes")
    if not isinstance(covered, list):
        covered = SOURCE_COVERED_LANES.get(database, ())
    return raw, {
        "query": report.get("query", summary.get("query", "")),
        "database": database,
        "lane": "internal_prior_studies" if lane == "internal_study" else lane,
        "covered_lanes": [name for name in covered if (name == "internal_prior_studies") == internal],
        "status": report.get("status", "partial"),
        "gaps": list(report.get("gaps", [])),
    }


def _after_cutoff(record, cutoff):
    published, precision = _parse_date_with_precision(record.get("published_date") or record.get("year"))
    return bool(cutoff and published and
                (published.year > cutoff.year if precision == "year" else published > cutoff))


def _origin_snapshots(folder, record, report, verified):
    """Bind the search hit to its original response, not a study document or the scan summary."""
    records = folder / "records.json"
    if report["source"] == "local_studies":
        return [records]
    listed = set(report.get("raw_responses") or [])
    if report.get("primary_raw_response"):
        listed.add(report["primary_raw_response"])
    artifacts = record.get("raw_artifacts") or []
    if not artifacts:
        if len(listed) == 1:
            artifacts = [{"raw_path": next(iter(listed))}]
        else:
            return [records]  # Metadata only. No response can be inferred among multiple files.
    paths = []
    for art in artifacts:
        relative = art.get("raw_path")
        if (art.get("source", report["source"]) != report["source"] or not relative
                or (listed and relative not in listed)):
            raise ValueError("A response is not bound by the scan manifest for this source")
        path = _safe_bound_path(folder, relative, None, verified, art.get("sha256"))
        if path.name.casefold() in {"summary.json", "manifest.json", "records.json"}:
            raise ValueError("A source response cannot be a scan summary or record index")
        paths.append(path)
    return paths


def _same_search_hit(hit, record):
    left, right = _identity(hit), _identity(record)
    shared = left.keys() & right.keys()
    return bool(shared) and all(left[k] == right[k] for k in shared)


def _reading_identifiers(records):
    """Collect all direct identifiers before any field can be replaced by a later registry entry."""
    stable = {}
    urls = set()
    for row in records:
        if not isinstance(row, dict) or _internal_record(row):
            raise ValueError("Internal material does not identify an external publication")
        keys = _identity(row)
        for scheme, value in keys.items():
            if scheme in ("title", "url"):
                continue
            if stable.setdefault(scheme, value) != value:
                raise ValueError(f"Conflicting {scheme} in reading sources")
        url = row.get("url")
        if isinstance(url, str) and url.strip():
            parsed = urlparse(url.strip())
            if parsed.scheme in ("https", "http") and parsed.hostname:
                urls.add(url.strip())
    return stable, urls


def verify_reading_identity(observed, registered, *, allow_original_url):
    """Use observed source identities, never a title or an edited URL as an identifier."""
    evidence, original_urls = _reading_identifiers(observed)
    article, registered_urls = _reading_identifiers(registered)
    common = evidence.keys() & article.keys()
    if any(evidence[k] != article[k] for k in common):
        raise ValueError("Reading snapshot conflicts with a retained source identifier")
    if common:
        return
    if allow_original_url and not (evidence and article) and original_urls & registered_urls:
        return
    raise ValueError("Reading snapshot lacks a shared stable identifier or an eligible original URL")


def verify_scan_identity(hit, matches):
    """Do not allow a draft entry itself to become the link between otherwise unrelated sources."""
    known = set()
    for record in matches:
        known.update(_identity(record).values())
    claimed = set(_identity(hit).values())
    if not claimed or not claimed <= known:
        raise ValueError("Unrecorded identifier in retained search hit")
    if len(set(_work_labels([(r, False) for r in matches]))) != 1:
        raise ValueError("The recorded identifiers do not establish one consistent work")


def verify_scan_search(summary_path, raw_path, item, hits, *, cache, matched_records=None):
    """Match a retained radar search. Does not grant support, authorship, novelty or approval."""
    folder = summary_path.parent
    if summary_path != folder / "summary.json":
        raise ValueError("Expected the original scan summary")
    if folder not in cache:
        verified = {}
        records, meta = _load_verified_scan(folder, verified=verified)
        data = summary_path.read_bytes()
        if hashlib.sha256(data).hexdigest() != verified[summary_path]:
            raise ValueError("Scan summary changed during validation")
        cache[folder] = list(_scan_observations(records)), meta, verified, json.loads(data.decode("utf-8-sig"))
    records, meta, verified, summary = cache[folder]
    binding = item["scan_summary"]
    index = binding.get("report_index")
    reports = summary["source_reports"]
    if (binding.get("manifest_sha256") != meta["manifest_sha256"]
            or binding.get("sha256") != verified[summary_path]
            or not isinstance(reports, list) or type(index) is not int or not 1 <= index <= len(reports)):
        raise ValueError("Missing or inconsistent scan manifest or source report")
    report = reports[index - 1]
    source = report["source"]
    internal = source == "local_studies"
    if internal:
        names = report.get("compared_studies")
        if (not isinstance(names, list) or not _named_studies(names) or report.get("database", source) != source
                or report.get("lane") not in _INTERNAL_LANES):
            raise ValueError("Missing named internal scan")
    elif (report.get("lane") in _INTERNAL_LANES or report.get("database") == "local_studies"
          or any(lane in _INTERNAL_LANES for lane in report.get("covered_lanes", []))):
        raise ValueError("Conflicting internal and external scan")
    raw, expected = _search_source(folder, summary, report, verified)
    gaps = expected.pop("gaps")
    if (raw != raw_path or _sha256_file(raw) != item["sha256"]
            or any(item.get(key) != value for key, value in expected.items())
            or not isinstance(item.get("gaps"), list) or any(gap not in item["gaps"] for gap in gaps)):
        raise ValueError("Search differs from retained source report or raw response")
    cutoff = date.fromisoformat(summary["as_of"])
    if item["date"] != _search_date(summary) or cutoff.isoformat() != item["as_of"]:
        raise ValueError("Search or coverage date disagrees with the scan")
    if not hits:
        return {}
    if expected["status"] == "failed":
        raise ValueError("A failed search cannot supply results")
    eligible = [record for record in records if source in record.get("sources", [])
                and _internal_record(record) == internal and not record.get("post_cutoff")
                and not _after_cutoff(record, cutoff)
                and (not internal or record.get("sources") == [source])]
    if internal:
        expected_urls = {r.get("url") for r in eligible if any(
            str(r.get("url")).startswith(f"local-project:studies/{name}/protocol/") for name in names)}
        if any(h.get("url") not in expected_urls for h in hits):
            raise ValueError("Internal result does not belong to the named scan")
    bindings = {}
    for hit in hits:
        matching = [r for r in eligible if _same_search_hit(hit, r)]
        if (_internal_record(hit) != internal or (hit.get("lane") in _INTERNAL_LANES) != internal or not matching):
            raise ValueError("Search result does not match a retained eligible record")
        originals = set()
        for record in matching:
            for path in _origin_snapshots(folder, record, report, verified):
                if path == folder / "records.json" and not internal and hit.get("reading_scope") == "abstract":
                    raise ValueError("Missing original response for the reported abstract snapshot")
                originals.add((path, verified[path]))
        bindings[hit["id"]] = originals
        if matched_records is not None:
            matched_records.setdefault(hit["id"], []).extend(matching)
    return bindings


def export_evidence_draft(
    scan_dirs: list[str | Path],
    output,
    *,
    query_angle: str = "exploratory",
    max_evidence: int = 40,
    study_dir: Path | None = None,
    compare_studies: list[str] | None = None,
    project_root: Path | None = None,
) -> dict:
    """Convert verified radar scan/snowball outputs into research_ideas.py v2 draft entries.

    Preserves missing years as null + year_gap, segregates post-cutoff records,
    maps lanes strictly to v2 lane_coverage keys, excludes failed searches from
    lane coverage, and leaves supported_claim='' and reading_scope='metadata_only'
    so Codex MUST read actual sources before a completed cycle can pass validation.
    """
    if query_angle not in QUERY_ANGLES:
        raise ValueError("Invalid query_angle; expected one of: " + ", ".join(sorted(QUERY_ANGLES)))
    _positive_int(max_evidence, "max_evidence", 500)
    study_root = Path(study_dir).resolve() if study_dir else None
    named = _named_studies(compare_studies)
    root = Path(project_root or core.ROOT).resolve()
    own = _infer_enclosing_study(root, study_root or Path(output))
    selected = [name for name in named if name != own]
    # A cached local comparison is usable only when explicitly named again and still current.
    eligible = {}
    if selected:
        local, _ = _scan_local_studies(root, "export", compare_studies=selected)
        eligible = {item["url"]: item for item in local}


    def _format_path(path: Path) -> str:
        resolved = path.resolve()
        if study_root is not None and resolved.is_relative_to(study_root):
            return resolved.relative_to(study_root).as_posix()
        return str(resolved)

    searches: list[dict] = []
    evidence: list[dict] = []
    excluded_post_cutoff: list[dict] = []
    excluded = {}
    exported = {}
    prepared = []
    observations = []
    lane_searches: dict[str, list[str]] = {lane: [] for lane in LANE_COVERAGE_KEYS}
    lane_failures: dict[str, list[str]] = {lane: [] for lane in LANE_COVERAGE_KEYS}

    for sd in scan_dirs:
        folder = Path(sd).resolve()
        bound_files = {}
        records, meta = _load_verified_scan(folder, verified=bound_files)
        records = list(_scan_observations(records))
        summary = json.loads((folder / "summary.json").read_text(encoding="utf-8-sig"))
        try:
            cutoff = date.fromisoformat(summary["as_of"])
        except (KeyError, TypeError, ValueError):
            cutoff = None
        active = {r["source"] for r in summary.get("source_reports", []) if r.get("status") != "failed"}
        prepared.append((folder, bound_files, meta, records, summary, cutoff, len(observations)))
        # Failed searches must not supply an identifier linking two otherwise unrelated results.
        for rec in records:
            usable = any(src in active for src in rec.get("sources", []))
            observations.append((rec if usable else {}, bool(rec.get("post_cutoff")) or _after_cutoff(rec, cutoff)))

    labels = _work_labels(observations)
    for s_idx, (folder, bound_files, meta, records, summary, cutoff, offset) in enumerate(prepared, start=1):
        search_date = _search_date(summary)
        for r_idx, srep in enumerate(summary.get("source_reports", []), start=1):
            src_name = srep["source"]
            internal = src_name == "local_studies"
            if not internal and (srep.get("lane") in _INTERNAL_LANES
                                 or srep.get("database") == "local_studies"
                                 or any(v in _INTERNAL_LANES for v in srep.get("covered_lanes", []))):
                # A conflicting source report cannot substantiate an external search.
                continue
            if internal:
                bound = srep.get("compared_studies", [])
                if not bound or not set(bound) <= set(selected):
                    continue
                for item in records:
                    if src_name not in item.get("sources", []):
                        continue
                    reference = eligible.get(item.get("url"))
                    if (not reference or item.get("sources") != [src_name]
                            or any(v not in _INTERNAL_LANES for v in item.get("lanes", []))
                            or any(item.get(k) != reference.get(k) for k in (
                                "lane", "title", "abstract", "venue_or_registry", "status_note", "raw_artifacts",
                                "publication_type", "doi", "pmid", "year"))):
                        raise ValueError("Local comparison changed or mixed with external evidence. Scan again.")
            sid = f"S{s_idx}_{r_idx}_{src_name}"
            raw_target, fields = _search_source(folder, summary, srep, bound_files)
            db_name, search_status, covered = fields["database"], fields["status"], fields["covered_lanes"]
            expected_lanes = list(SOURCE_COVERED_LANES.get(db_name, ()))
            ev_ids: list[str] = []

            if search_status != "failed":
                for pos_in_scan, rec in enumerate(records):
                    if _internal_record(rec) != internal or src_name not in rec.get("sources", []):
                        continue
                    group = labels[offset + pos_in_scan]
                    later = _after_cutoff(rec, cutoff)
                    if rec.get("post_cutoff") or later:
                        pos = excluded.setdefault(group, len(excluded_post_cutoff))
                        if pos == len(excluded_post_cutoff):
                            excluded_post_cutoff.append({
                                "record_id": rec.get("record_id"), "title": rec.get("title"),
                                "year": rec.get("year"), "doi": rec.get("doi"), "pmid": rec.get("pmid"),
                                "published_date": rec.get("published_date"), "observations": [],
                                "reason": (f"Published after scan cutoff {cutoff.isoformat()}" if cutoff and later
                                           else "Recorded as post-cutoff; check the original scan dates"),
                            })
                        excluded_post_cutoff[pos]["observations"].append({
                            "search_id": sid, "published_date": rec.get("published_date"),
                            "as_of": cutoff.isoformat() if cutoff else None,
                        })
                        continue
                    if group not in exported and len(evidence) >= max_evidence:
                        continue
                    snap_candidate = _origin_snapshots(folder, rec, srep, bound_files)[0]
                    if group in exported:
                        existing = exported[group]
                        if rec.get("publication_alerts"):
                            existing["publication_alerts"] = sorted(set(existing.get("publication_alerts", []))
                                                                    | set(rec["publication_alerts"]))
                        for field in _IDENTITY_FIELDS:
                            if rec.get(field) and not existing.get(field):
                                existing[field] = rec[field]
                        if existing.get("doi") or existing.get("pmid"):
                            existing["identifier_gap"] = None
                        if existing["metadata_status"] != _metadata_status(rec):
                            existing["metadata_status"] = "UNVERIFIED"
                        ev_ids.append(existing["id"])
                        continue
                    eid = f"E{len(evidence) + 1:03d}"
                    ev_ids.append(eid)
                    rec_year = rec.get("year") if isinstance(rec.get("year"), int) and not isinstance(rec.get("year"), bool) else None
                    ev_lane = "internal_prior_studies" if rec.get("lane") == "internal_study" else rec.get("lane", "peer_reviewed")
                    ev_item = {
                        "id": eid, "origin": "idea_radar",
                        "title": rec.get("title", ""),
                        "year": rec_year,
                        "year_gap": None if rec_year is not None else "Publication/registration year not reported in source metadata",
                        "url": rec.get("url", ""),
                        **{name: rec.get(name) or None for name in _IDENTITY_FIELDS},
                        "identifier_gap": None if (rec.get("doi") or rec.get("pmid")) else f"Non-DOI/PMID {ev_lane} record ({rec.get('nct_id') or rec.get('nih_project_num') or rec.get('arxiv_id') or rec.get('osf_id') or rec.get('repo_full_name') or rec.get('r_package') or 'url_only'})",
                        "lane": ev_lane,
                        "publication_type": rec.get("publication_type", "metadata_record"),
                        "publication_alerts": rec.get("publication_alerts", []),
                        "metadata_status": "UNVERIFIED" if internal else _metadata_status(rec),
                        "reading_scope": "metadata_only",
                        "source_location": "UNREAD_METADATA_DRAFT_REPLACE_AFTER_READING",
                        "supported_claim": "",
                        "fulltext_read": False,
                        "snapshot_path": _format_path(snap_candidate),
                        "sha256": _sha256_file(snap_candidate),
                    }
                    exported[group] = ev_item
                    evidence.append(ev_item)

            searches.append({
                "id": sid,
                "date": search_date,
                "as_of": cutoff.isoformat() if cutoff else None,
                "scan_summary": {"path": _format_path(folder / "summary.json"),
                                 "sha256": bound_files[folder / "summary.json"],
                                 "manifest_sha256": meta["manifest_sha256"], "report_index": r_idx},
                "date_gap": None if search_date else "Scan start time missing or invalid",
                **fields,
                "query_angle": query_angle,
                "result_evidence_ids": list(dict.fromkeys(ev_ids)),
                "raw_path": _format_path(raw_target),
                "sha256": _sha256_file(raw_target),
            })
            if search_status == "failed":
                for ln in (expected_lanes or covered):
                    if ln in lane_failures:
                        lane_failures[ln].append(f"{db_name} failed ({'; '.join(srep.get('gaps', [])) or 'no details'})")
            else:
                for ln in covered:
                    if ln in lane_searches:
                        lane_searches[ln].append(sid)
                for missing_ln in expected_lanes:
                    if missing_ln not in covered and missing_ln in lane_failures:
                        lane_failures[missing_ln].append(
                            f"{db_name} did not cover {missing_ln} ({'; '.join(srep.get('gaps', [])) or 'endpoint failed'})"
                        )

    lane_coverage = {}
    for lane in LANE_COVERAGE_KEYS:
        sids = list(dict.fromkeys(lane_searches[lane]))
        if sids:
            lane_coverage[lane] = {"search_ids": sids, "gap_reason": None}
        elif lane_failures[lane]:
            lane_coverage[lane] = {"search_ids": [], "gap_reason": "Attempted searches failed: " + "; ".join(lane_failures[lane])}
        else:
            lane_coverage[lane] = {"search_ids": [], "gap_reason": f"No scan covered {lane} lane yet; run radar scan or document explicit scope boundary."}

    draft = {
        "schema_version": 2,
        "kind": "evidence_draft_from_radar",
        "created_at": core.now(),
        "scientific_review_status": "UNVERIFIED",
        "searches": searches,
        "evidence": evidence,
        "excluded_post_cutoff": excluded_post_cutoff,
        "lane_coverage": lane_coverage,
        "note": "Draft only: supported_claim is intentionally blank and reading_scope is metadata_only. Inspect actual abstracts/full texts before moving into a completed cycle.",
    }
    folder = Path(output).resolve()
    folder.mkdir(parents=True, exist_ok=False)
    artifacts = [_write_new_json(folder / "evidence_draft.json", draft)]
    _write_new_json(
        folder / "manifest.json",
        {
            "schema_version": 1,
            "kind": "idea_radar_evidence_draft",
            "created_at": core.now(),
            "artifacts": artifacts,
            "self_hash_excluded": True,
        },
    )
    return draft


def _render_quick_digest_md(digest: dict) -> str:
    counts = digest["counts_by_lane"]
    q_label = "Domain-Stripped Query" if digest.get("domain_stripped", True) else "Fallback Unstripped Query"
    lines = [
        "# Quick Anti-Scoop & Prior-Art Digest (Mode 1 Thinking Check)",
        "",
        f"- **Input Query:** `{digest['input_query']}`",
        f"- **{q_label}:** `{digest['effective_query']}` (`as_of={digest['as_of']}`)",
        f"- **Status / Signal:** `{digest['status']}` / `{digest['crowding_signal']}` | **External Unique:** {digest['external_unique_records']} | **Active Work:** {digest['active_work_records']} | **Recent:** {digest['recent_window_records']}",
        (
            f"- **By Lane:** peer_reviewed={counts.get('peer_reviewed', 0)}, "
            f"preprint={counts.get('preprint', 0)}, "
            f"registered_protocol/grants={counts.get('registered_protocol', 0)}, "
            f"active_code/R={counts.get('active_code', 0)}, "
            f"local_matched={digest['local_matched_count']}/{digest['local_scanned_count']}"
        ),
    ]
    if digest.get("abstract_review"):
        lines.append(_abstract_notice(digest))
    if digest.get("snowball_anchors"):
        anchor_bits = [
            f"{a.get('anchor')} ({a.get('openalex_id')}, cited_by={a.get('cited_by_count')})"
            for a in digest["snowball_anchors"]
        ]
        lines.append(f"- **Snowball Anchors:** {'; '.join(anchor_bits)}")
    if digest.get("failed_sources"):
        lines.append(f"- **Failed Sources:** `{', '.join(digest['failed_sources'])}`")
    if digest.get("cjk_warning"):
        lines.append(f"- **Language Note:** {digest['cjk_warning']}")
    if digest.get("output"):
        lines.append(f"- **Saved Artifacts:** `{digest['output']}`")
    lines += ["", "## Top External Prior-Art & Active-Work Hits (Relevance + Lane-Balanced)", ""]
    if digest["crowding_signal"] == "external_sources_failed":
        lines.append("- **WARNING:** All requested external sources failed (network/API outage). Do **NOT** interpret zero hits as white space; retry once online.")
    elif not digest["top_external"]:
        lines.append("- No external matches returned in this quick sweep (**NOT** proof of originality; try broader English synonyms or `--doi` snowball).")
    else:
        for r in digest["top_external"]:
            flags = []
            if r.get("is_snowball"):
                flags.append("SNOWBALL")
            if r["is_active_work"]:
                flags.append("ACTIVE")
            if r["is_recent_window"]:
                flags.append("RECENT")
            if r.get("post_cutoff"):
                flags.append("POST_CUTOFF")
            ftag = f" [{' | '.join(flags)}]" if flags else ""
            ident = r["identifier"] or r["url"]
            lines.append(f"- (`{r['lane']}`, {r['year'] or 'n.d.'}){ftag} **{r['title']}** — `{ident}`")
    if digest["top_local"]:
        lines += ["", "## Local Project Prior-Study Signals", ""]
        for r in digest["top_local"]:
            lines.append(f"- (`internal_study`, {r['status_note'] or 'note'}) **{r['title']}**")
    elif digest.get("local_cjk_note"):
        lines += ["", "## Local Project Prior-Study Note", "", f"- {digest['local_cjk_note']}"]
    lines += [
        "",
        "> Guardrail: Fast triage only (`scientific_approval=none`, `novelty_verified=false`). Sparse hits never prove originality; read primary texts before pivoting or committing.",
    ]
    return "\n".join(lines) + "\n"


def quick_check(
    query: str,
    *,
    dois: list[str] | None = None,
    pmids: list[str] | None = None,
    work_ids: list[str] | None = None,
    strip_terms: list[str] | None = None,
    sources: list[str] | tuple[str, ...] | None = None,
    as_of: str | None = None,
    limit: int = 6,
    recent_months: int = 24,
    timeout: float = 15.0,
    output=None,
    exclude_studies: list[str] | None = None,
    compare_studies: list[str] | None = None,
    project_root: Path | None = None,
    transport=None,
    min_interval: float = 0.25,
) -> dict:
    """Fast single-command domain-stripped collision check for Mode 1 Thinking Studio.

    By default runs inside an auto-cleaned temporary workspace so brainstorming
    leaves zero clutter on disk; pass `output` to persist full auditable scan artifacts.
    """
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be a nonempty public search expression")
    _positive_int(limit, "limit", 100)
    _positive_int(recent_months, "recent_months", 120)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a finite positive number")
    date.fromisoformat(as_of or core.now()[:10])
    if sources is not None and not list(sources):
        raise ValueError("sources must not be empty")
    named = _named_studies(compare_studies)
    chosen = _choose_sources(sources, QUICK_SOURCES, named)
    invalid = [s for s in chosen if s not in ALL_SOURCES]
    if invalid:
        raise ValueError("Unknown source(s): " + ", ".join(invalid))

    anchor_flags_supplied = bool((dois or []) or (pmids or []) or (work_ids or []))
    if anchor_flags_supplied:
        valid_anchors = (
            [d for d in (dois or []) if _normalize_doi(d)]
            + [p for p in (pmids or []) if re.sub(r"^pmid:?", "", _clean_text(p), flags=re.IGNORECASE).isdigit()]
            + [w for w in (work_ids or []) if _clean_text(w).rstrip("/").split("/")[-1]]
        )
        if not valid_anchors:
            raise ValueError("Provided --doi/--pmid/--work-id flags contained no valid anchor identifier")

    extra_strip = {t.strip().lower() for t in (strip_terms or []) if t.strip()}
    stripped_terms = _distinctive_terms(query, strip_domain=True, extra_strip=extra_strip, limit=6)
    domain_stripped = bool(stripped_terms)
    effective_query = " ".join(stripped_terms) if stripped_terms else (_strip_pubmed_syntax(query) or _clean_text(query))

    # Keep CJK out of English AND-queries when >= 2 ASCII terms are present; warn otherwise.
    cjk_warning = None
    has_cjk_in_effective = bool(re.search(r"[\u4e00-\u9fff]", effective_query))
    ascii_tokens = re.findall(r"[a-zA-Z]{2,}", effective_query)
    if has_cjk_in_effective and len(ascii_tokens) >= 2:
        external_query = " ".join(ascii_tokens[:6])
        cjk_warning = (
            "Removed CJK tokens from external English-database query while keeping full query for local study matching."
        )
    else:
        external_query = effective_query
        if re.search(r"[\u4e00-\u9fff]", query) and len(ascii_tokens) < 2:
            cjk_warning = (
                "Query contains fewer than 2 English terms; international sources "
                "(PubMed/OpenAlex/arXiv/NIH/GitHub/R-universe) index in English, so "
                "sparse hits may reflect language mismatch rather than white space."
            )

    root_resolved = Path(project_root or core.ROOT).resolve()
    excl = list(exclude_studies or [])
    if output is not None:
        inferred = _infer_enclosing_study(root_resolved, Path(output).resolve())
        if inferred and inferred not in excl:
            excl.append(inferred)

    def _run_in(work_root: Path, persisted: bool) -> dict:
        scan_dir = work_root / "scan"
        scan_summary = scan_landscape(
            external_query,
            scan_dir,
            sources=chosen,
            as_of=as_of,
            limit=limit,
            recent_months=recent_months,
            timeout=timeout,
            exclude_studies=excl, compare_studies=named,
            project_root=project_root,
            transport=transport,
            min_interval=min_interval,
        )
        all_recs = json.loads((scan_dir / "records.json").read_text(encoding="utf-8-sig"))
        failed_sources = list(scan_summary["failed_sources"])
        snowball_anchors = []
        snow_status = None
        if anchor_flags_supplied:
            snow_dir = work_root / "snowball"
            snow_summary = snowball_citations(
                snow_dir,
                dois=dois,
                pmids=pmids,
                work_ids=work_ids,
                as_of=as_of,
                limit=max(limit, 10),
                recent_months=recent_months,
                timeout=timeout,
                transport=transport,
                min_interval=min_interval,
            )
            snow_status = snow_summary["status"]
            all_recs.extend(json.loads((snow_dir / "records.json").read_text(encoding="utf-8-sig")))
            snowball_anchors = snow_summary.get("anchors", [])
            if snow_summary.get("failed_sources"):
                failed_sources.extend(f"snowball:{x}" for x in snow_summary["failed_sources"])

        merged = _dedup_corpus_across_scans(all_recs)
        external = [r for r in merged if r["lane"] != "internal_study"]
        local_items = [r for r in merged if r["lane"] == "internal_study"]

        # Score external records by TF-IDF lexical relevance to external_query so irrelevant fallback hits never drown real hits.
        ext_texts = [_search_text(r) for r in external]
        if external:
            vecs = _tfidf_vectors([external_query, *ext_texts])
            q_vec, doc_vecs = vecs[0], vecs[1:]
            rel_scores = [_sparse_cosine(q_vec, dv) for dv in doc_vecs]
        else:
            rel_scores = []
        scored_ext = []
        for rec, rel in zip(external, rel_scores):
            is_snow = any(str(s).startswith("openalex_snowball") for s in rec.get("sources", []))
            scored_ext.append((rec, rel, is_snow))

        def _ext_rank(item):
            rec, rel, is_snow = item
            # Direct snowball citations & lexically relevant matches lead; active/recent break ties; post_cutoff goes last.
            eff_rel = rel + (0.25 if is_snow else 0.0)
            return (
                1 if rec.get("post_cutoff") else 0,
                -round(eff_rel, 4),
                0 if rec.get("is_active_work") else 1,
                0 if rec.get("is_recent_window") else 1,
                -(rec.get("year") if isinstance(rec.get("year"), int) else 0),
                rec.get("record_id", ""),
            )

        scored_ext.sort(key=_ext_rank)
        # Lane-balanced top 8: guarantee visibility for BOTH active work AND peer-reviewed/snowball literature.
        active_bucket = [item for item in scored_ext if item[0].get("is_active_work")]
        lit_bucket = [item for item in scored_ext if item[0].get("lane") == "peer_reviewed" or item[2]]
        chosen_ext: list[tuple[dict, float, bool]] = []
        chosen_ids: set[str] = set()
        for bucket, cap in ((active_bucket, 4), (lit_bucket, 4)):
            taken = 0
            for item in bucket:
                rid = item[0]["record_id"]
                if rid not in chosen_ids:
                    chosen_ext.append(item)
                    chosen_ids.add(rid)
                    taken += 1
                    if taken >= cap:
                        break
        for item in scored_ext:
            if len(chosen_ext) >= 8:
                break
            rid = item[0]["record_id"]
            if rid not in chosen_ids:
                chosen_ext.append(item)
                chosen_ids.add(rid)
        chosen_ext.sort(key=_ext_rank)

        # Match local records against full query (including Chinese terms); relax to >=1 overlap for 1-token queries.
        q_toks = set(_tokenize(query + " " + effective_query))
        min_local_hits = 1 if len(q_toks) <= 1 else 2
        local_scored = [
            (r, len(q_toks & set(_tokenize(f"{r.get('title', '')} {r.get('abstract', '')}"))))
            for r in local_items
        ]
        local_scored.sort(key=lambda pair: (-pair[1], pair[0].get("record_id", "")))
        matched_local = [r for r, hits in local_scored if hits >= min_local_hits]

        local_cjk_note = None
        if not matched_local and local_items and not re.search(r"[\u4e00-\u9fff]", query):
            cjk_local_count = sum(
                1 for r in local_items
                if re.search(r"[\u4e00-\u9fff]", f"{r.get('title', '')} {r.get('abstract', '')}")
            )
            if cjk_local_count:
                local_cjk_note = (
                    f"{cjk_local_count} local study record(s) contain Chinese text and cannot be matched lexically "
                    f"by an English query; inspect studies/ directly or run Mode 2 `check-overlap --semantic`."
                )

        counts_by_lane = {lane: 0 for lane in EXTERNAL_LANES}
        for rec in external:
            counts_by_lane[rec["lane"]] = counts_by_lane.get(rec["lane"], 0) + 1
        counts_by_lane["internal_study"] = len(matched_local)

        recent_count = sum(1 for r in external if r.get("is_recent_window"))
        active_count = sum(1 for r in external if r.get("is_active_work"))

        ext_sources_req = [s for s in chosen if s != "local_studies"]
        ext_sources_failed = [s for s in scan_summary["failed_sources"] if s != "local_studies"]
        all_ext_scan_failed = bool(ext_sources_req) and len(ext_sources_failed) == len(ext_sources_req)
        all_ext_failed = (
            (all_ext_scan_failed and (not anchor_flags_supplied or snow_status == "failed"))
            or (not ext_sources_req and anchor_flags_supplied and snow_status == "failed")
        )

        if all_ext_failed:
            combined_status = "failed"
            crowding_signal = "external_sources_failed"
        else:
            if (scan_summary["status"] != "complete") or (anchor_flags_supplied and snow_status != "complete"):
                combined_status = "partial"
            else:
                combined_status = "complete"
            if active_count >= 5 or recent_count >= 15:
                crowding_signal = "crowded_or_active_work_detected"
            elif recent_count >= 4 or active_count >= 1:
                crowding_signal = "moderate_activity"
            else:
                crowding_signal = "sparse_check_query_recall"

        def _brief(r: dict, *, rel: float | None = None, is_snow: bool = False) -> dict:
            ident = (
                r.get("doi") or r.get("pmid") or r.get("nct_id") or r.get("nih_project_num")
                or r.get("arxiv_id") or r.get("repo_full_name") or r.get("r_package") or r.get("osf_id") or ""
            )
            return {
                "lane": r.get("lane"),
                "year": r.get("year"),
                "title": r.get("title", ""),
                "identifier": ident,
                "url": r.get("url", ""),
                "status_note": r.get("status_note", ""),
                "abstract_status": r.get("abstract_status"),
                "publication_alerts": r.get("publication_alerts", []),
                "is_active_work": bool(r.get("is_active_work")),
                "is_recent_window": bool(r.get("is_recent_window")),
                "post_cutoff": bool(r.get("post_cutoff")),
                "is_snowball": is_snow,
                "relevance": round(rel, 4) if rel is not None else None,
            }

        digest = {
            "schema_version": 2,
            "kind": "idea_radar_quick_check",
            "input_query": query,
            "effective_query": external_query,
            "domain_stripped": domain_stripped,
            "as_of": scan_summary["as_of"],
            "sources_requested": chosen,
            "failed_sources": failed_sources,
            "snowball_anchors": snowball_anchors,
            "cjk_warning": cjk_warning,
            "local_cjk_note": local_cjk_note,
            "external_unique_records": len(external),
            "abstract_review": _abstract_review(external),
            "local_scanned_count": len(local_items),
            "local_matched_count": len(matched_local),
            "unique_records": len(external) + len(matched_local),
            "counts_by_lane": counts_by_lane,
            "recent_window_records": recent_count,
            "active_work_records": active_count,
            "crowding_signal": crowding_signal,
            "status": combined_status,
            "top_external": [_brief(r, rel=rel, is_snow=is_snow) for r, rel, is_snow in chosen_ext],
            "top_local": [_brief(r) for r in matched_local[:3]],
            "output": str(work_root) if persisted else None,
            "scientific_approval": "none",
            "novelty_verified": False,
        }
        digest["markdown"] = _render_quick_digest_md(digest)
        if persisted:
            _write_new_json(work_root / "quick_summary.json", {k: v for k, v in digest.items() if k != "markdown"})
            _write_new_text(work_root / "quick_digest.md", digest["markdown"])
        return digest

    if output is not None:
        folder = Path(output).resolve()
        folder.mkdir(parents=True, exist_ok=False)
        return _run_in(folder, persisted=True)
    with tempfile.TemporaryDirectory(prefix="epistat_radar_quick_") as tmp:
        return _run_in(Path(tmp), persisted=False)


def _parse_source_queries(items: list[str] | None) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"--source-query must use SOURCE=QUERY format: {item!r}")
        src, q = item.split("=", 1)
        src = src.strip()
        if src not in ALL_SOURCES:
            raise ValueError(f"Unknown source in --source-query: {src!r}")
        result[src] = q.strip()
    return result


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="epistat radar", description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)

    p_quick = sub.add_parser("quick", help="Fast single-command domain-stripped collision digest for Mode 1 Thinking Studio")
    p_quick.add_argument("--query", required=True, help="3-6 concise English methodological/estimand terms (dataset/disease stripped automatically)")
    p_quick.add_argument("--strip-term", action="append", default=[], help="Extra dataset/disease terms to strip")
    p_quick.add_argument("--doi", dest="dois", action="append", default=[], help="Optional anchor DOI for OpenAlex citation snowball")
    p_quick.add_argument("--pmid", dest="pmids", action="append", default=[], help="Optional anchor PMID for OpenAlex citation snowball")
    p_quick.add_argument("--work-id", dest="work_ids", action="append", default=[], help="Optional OpenAlex Work ID")
    p_quick.add_argument("--sources", default=",".join(QUICK_SOURCES), help="Comma-separated sources or 'all'")
    p_quick.add_argument("--as-of", help="ISO cutoff date YYYY-MM-DD")
    p_quick.add_argument("--limit", type=int, default=6, help="Max records per source (default 6)")
    p_quick.add_argument("--recent-months", type=int, default=24)
    p_quick.add_argument("--timeout", type=float, default=15.0)
    p_quick.add_argument("--exclude-study", action="append", default=[], help="Study ID(s) to exclude from local_studies")
    p_quick.add_argument("--output", help="Optional new directory to persist full scan/snowball artifacts; omitted runs cleanly in temp")
    p_quick.add_argument("--json", dest="as_json", action="store_true", help="Print JSON summary instead of Markdown digest")

    p_scan = sub.add_parser("scan", help="Scan public literature, preprints, registries, NIH grants, GitHub, R-universe, and local studies")
    p_scan.add_argument("--query", required=True, help="Public search expression")
    p_scan.add_argument("--output", required=True, help="New output directory; existing paths are refused")
    p_scan.add_argument("--sources", default=",".join(DEFAULT_SOURCES),
                        help="Comma-separated sources or 'all' (" + ",".join(PUBLIC_SOURCES) + ")")
    p_scan.add_argument("--as-of", help="ISO cutoff date YYYY-MM-DD")
    p_scan.add_argument("--limit", type=int, default=15, help="Max records per source (1-100)")
    p_scan.add_argument("--recent-months", type=int, default=24)
    p_scan.add_argument("--timeout", type=float, default=20.0)
    p_scan.add_argument("--exclude-study", action="append", default=[], help="Study ID(s) to exclude from local_studies")
    p_scan.add_argument("--source-query", action="append", default=[],
                        help="Optional per-source query override as SOURCE=QUERY (repeatable)")

    p_snow = sub.add_parser("snowball", help="OpenAlex forward-citation and related-work snowballing from anchor DOI/PMID/Work IDs")
    p_snow.add_argument("--doi", dest="dois", action="append", default=[], help="Anchor paper DOI (repeatable)")
    p_snow.add_argument("--pmid", dest="pmids", action="append", default=[], help="Anchor paper PMID (repeatable)")
    p_snow.add_argument("--work-id", dest="work_ids", action="append", default=[], help="OpenAlex Work ID e.g. W4376105135 (repeatable)")
    p_snow.add_argument("--as-of", help="ISO cutoff date YYYY-MM-DD")
    p_snow.add_argument("--limit", type=int, default=20, help="Max forward citations per anchor (1-100)")
    p_snow.add_argument("--recent-months", type=int, default=24)
    p_snow.add_argument("--no-related", action="store_true", help="Skip OpenAlex related_works neighborhood")
    p_snow.add_argument("--timeout", type=float, default=20.0)
    p_snow.add_argument("--output", required=True, help="New output directory")

    datasets = sub.add_parser("datasets", help="Look up public dataset metadata in OpenAlex and Crossref")
    datasets.add_argument("--query", required=True, help="Public keywords only")
    datasets.add_argument("--limit", type=int, default=10)
    datasets.add_argument("--timeout", type=float, default=20)
    datasets.add_argument("--output", required=True)
    p_plan = sub.add_parser("query-plan", help="Generate a 5-angle adversarial prior-art & active-work query plan")
    p_plan.add_argument("--zh-query")
    p_plan.add_argument("--zh-method")
    p_plan.add_argument("--query", help="Draft topic or hypothesis text")
    p_plan.add_argument("--facets", help="Optional JSON file containing 6 candidate facets")
    p_plan.add_argument("--strip-term", action="append", default=[], help="Extra dataset/disease terms to strip")
    p_plan.add_argument("--as-of", help="ISO cutoff date YYYY-MM-DD")
    p_plan.add_argument("--output", required=True, help="New output directory")

    p_ov = sub.add_parser("check-overlap", help="Run local facet-level, lexical, and optional calibrated offline E5 collision audit")
    p_ov.add_argument("--cnki", help="Located Chinese metadata and search gaps in JSON")
    p_ov.add_argument("--candidates", required=True, help="Path to cycle.json, initial_pool.json, or candidates JSON")
    p_ov.add_argument("--scan", dest="scans", action="append", required=True, help="Verified radar scan/snowball directory (repeatable)")
    p_ov.add_argument("--output", required=True, help="New output directory")
    p_ov.add_argument("--top-k", type=int, default=8)
    p_ov.add_argument("--semantic", action="store_true", help="Also run calibrated offline pinned multilingual-e5-small similarity")
    p_ov.add_argument("--exclude-study", action="append", default=[], help="Study ID(s) to exclude from local_studies")
    p_ov.add_argument("--no-local-studies", action="store_true", help="Exclude local project studies/ from overlap corpus")

    p_exp = sub.add_parser("export-evidence", help="Export radar scan/snowball(s) to research_ideas.py v2 evidence/search draft JSON")
    p_exp.add_argument("--scan", dest="scans", action="append", required=True, help="Verified radar scan/snowball directory (repeatable)")
    p_exp.add_argument("--output", required=True, help="New output directory")
    p_exp.add_argument("--query-angle", default="exploratory", choices=sorted(QUERY_ANGLES))
    p_exp.add_argument("--max-evidence", type=int, default=40)
    p_exp.add_argument("--study-dir", help="Optional study directory to format snapshot/raw paths relatively")

    for command in (p_quick, p_scan, p_ov, p_exp):
        command.add_argument("--compare-study", action="append", default=[], help="Explicit local study ID, repeatable")
    args = parser.parse_args(argv)
    try:
        isolation.check_io(core.ROOT, getattr(args, "candidates", None), getattr(args, "study_dir", None),
                           getattr(args, "cnki", None), getattr(args, "facets", None),
                           *getattr(args, "scans", []), output=args.output)
        if args.action == "datasets":
            result = search_datasets(args.query, args.output, limit=args.limit, timeout=args.timeout)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 1 if result["status"] == "failed" else 0
        if args.action == "quick":
            raw_sources = args.sources.strip()
            if not raw_sources:
                raise ValueError("--sources must not be empty")
            sources = list(PUBLIC_SOURCES) if raw_sources.lower() == "all" else [s.strip() for s in raw_sources.split(",") if s.strip()]
            result = quick_check(
                args.query,
                dois=args.dois,
                pmids=args.pmids,
                work_ids=args.work_ids,
                strip_terms=args.strip_term,
                sources=sources,
                as_of=args.as_of,
                limit=args.limit,
                recent_months=args.recent_months,
                timeout=args.timeout,
                output=args.output,
                exclude_studies=args.exclude_study, compare_studies=args.compare_study,
            )
            if args.as_json:
                print(json.dumps({k: v for k, v in result.items() if k != "markdown"}, ensure_ascii=False, indent=2))
            else:
                print(result["markdown"], end="")
            return 1 if result["status"] == "failed" else 0
        if args.action == "scan":
            raw_sources = args.sources.strip()
            if not raw_sources:
                raise ValueError("--sources must not be empty")
            sources = list(PUBLIC_SOURCES) if raw_sources.lower() == "all" else [s.strip() for s in raw_sources.split(",") if s.strip()]
            result = scan_landscape(
                args.query,
                args.output,
                sources=sources,
                as_of=args.as_of,
                limit=args.limit,
                recent_months=args.recent_months,
                timeout=args.timeout,
                exclude_studies=args.exclude_study, compare_studies=args.compare_study,
                source_queries=_parse_source_queries(args.source_query),
            )
            print(json.dumps({
                "status": result["status"],
                "crowding_signal": result["crowding_signal"],
                "unique_records": result["unique_records"],
                "abstract_review": result.get("abstract_review", []),
                "recent_window_records": result["recent_window_records"],
                "active_work_records": result["active_work_records"],
                "counts_by_lane": result["counts_by_lane"],
                "failed_sources": result["failed_sources"],
                "output": result["output"],
                "scientific_approval": result["scientific_approval"],
            }, ensure_ascii=False, indent=2))
            return 1 if result["status"] == "failed" else 0
        if args.action == "snowball":
            result = snowball_citations(
                args.output,
                dois=args.dois,
                pmids=args.pmids,
                work_ids=args.work_ids,
                as_of=args.as_of,
                limit=args.limit,
                recent_months=args.recent_months,
                include_related=not args.no_related,
                timeout=args.timeout,
            )
            print(json.dumps({
                "status": result["status"],
                "anchors": result["anchors"],
                "unique_records": result["unique_records"],
                "abstract_review": result.get("abstract_review", []),
                "recent_window_records": result["recent_window_records"],
                "active_work_records": result["active_work_records"],
                "counts_by_lane": result["counts_by_lane"],
                "output": result["output"],
                "scientific_approval": result["scientific_approval"],
            }, ensure_ascii=False, indent=2))
            return 1 if result["status"] == "failed" else 0
        if args.action == "query-plan":
            facets = json.loads(Path(args.facets).read_text(encoding="utf-8-sig")) if args.facets else None
            result = build_query_plan(
                output=args.output,
                query=args.query,
                facets=facets, zh_query=args.zh_query, zh_method=args.zh_method,
                strip_terms=args.strip_term,
                as_of=args.as_of,
            )
            print(json.dumps({"output": str(Path(args.output).resolve()), "angles": len(result["angles"]),
                              "execution_status": result["execution_status"]}, ensure_ascii=False, indent=2))
            return 0
        if args.action == "check-overlap":
            result = check_overlap(
                args.candidates,
                args.scans,
                args.output,
                top_k=args.top_k, cnki_path=args.cnki,
                semantic=args.semantic,
                include_local_studies=False if args.no_local_studies else None,
                exclude_studies=args.exclude_study, compare_studies=args.compare_study,
            )
            print(json.dumps({
                "output": str(Path(args.output).resolve()),
                "corpus_size": result["corpus_size"],
                "abstract_review": result.get("abstract_review", []),
                "excluded_studies": result["excluded_studies"],
                "semantic_enabled": result["semantic_mode"]["enabled"],
                "candidates_checked": len(result["candidate_reports"]),
                "near_duplicate_pairs": sum(1 for p in result["intra_pool_proximity"] if p["near_duplicate_flag"]),
                "scientific_approval": result["scientific_approval"],
            }, ensure_ascii=False, indent=2))
            return 0
        result = export_evidence_draft(
            args.scans,
            args.output,
            query_angle=args.query_angle,
            max_evidence=args.max_evidence,
            study_dir=Path(args.study_dir) if args.study_dir else None, compare_studies=args.compare_study,
        )
        print(json.dumps({
            "output": str(Path(args.output).resolve()),
            "searches": len(result["searches"]),
            "evidence": len(result["evidence"]),
            "excluded_post_cutoff": len(result["excluded_post_cutoff"]),
            "scientific_review_status": result["scientific_review_status"],
        }, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, OSError, RuntimeError, KeyError, TypeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
