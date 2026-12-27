"""Bounded public PubMed metadata retrieval with auditable partial failures.

Run ``python -m epistat.pubmed_batch --query QUERY --output NEW_DIRECTORY``.
This retrieves metadata only. Query coverage and requested-scope completion are
reported separately; neither establishes full-text reading or claim support.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import time
import xml.etree.ElementTree as ET

import requests

from . import core, isolation
from .core import now
from .literature import EUTILS, parse_pubmed

PUBMED_WINDOW = 10_000
MIN_REQUEST_INTERVAL = 0.34  # Below 3 requests/s; no hidden retries.


def _write_new(path: Path, payload: bytes) -> dict:
    with path.open("xb") as stream:
        stream.write(payload)
    return {"path": path.name, "sha256": hashlib.sha256(payload).hexdigest(),
            "bytes": len(payload), "format": path.suffix.lstrip(".")}


def _write_json(path: Path, value) -> dict:
    return _write_new(path, (json.dumps(value, ensure_ascii=False, indent=2,
                                      allow_nan=False) + "\n").encode("utf-8"))


def _positive_int(value, name: str, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must not exceed {maximum}")
    return value


class _Requester:
    def __init__(self, transport, folder: Path, timeout: float):
        self.transport = transport
        self.folder = folder
        self.timeout = timeout
        self.last_started = None
        self.logs = []
        self.artifacts = []

    def get(self, endpoint: str, params: dict, suffix: str):
        if self.last_started is not None:
            delay = MIN_REQUEST_INTERVAL - (time.monotonic() - self.last_started)
            if delay > 0:
                time.sleep(delay)
        self.last_started = time.monotonic()
        url = EUTILS + endpoint
        entry = {"sequence": len(self.logs) + 1, "operation": endpoint,
                 "requested_at": now(), "api_source": url, "parameters": params,
                 "response_url": None, "http_status": None, "status": "requested"}
        self.logs.append(entry)
        try:
            response = self.transport.get(url, params=params, timeout=self.timeout, allow_redirects=False)
        except requests.RequestException as exc:
            entry.update(status="transport_failed", error=f"{type(exc).__name__}: {exc}",
                         finished_at=now())
            return entry, None, entry["error"]
        entry.update(response_url=response.url, http_status=response.status_code,
                     finished_at=now(), content_type=response.headers.get("Content-Type", ""))
        # Persist unsuccessful/malformed responses too, before parsing or HTTP checks.
        filename = f"{entry['sequence']:04d}_{endpoint.removesuffix('.fcgi')}.{suffix}"
        artifact = _write_new(self.folder / filename, response.content)
        artifact.update(api_source=url, response_url=response.url,
                        retrieved_at=entry["finished_at"], parameters=params,
                        http_status=response.status_code)
        self.artifacts.append(artifact)
        entry["raw_response"] = artifact["path"]
        entry["sha256"] = artifact["sha256"]
        try:
            response.raise_for_status()
            if not 200 <= response.status_code < 300:
                raise requests.HTTPError(f"Unexpected HTTP {response.status_code}; automatic redirects are disabled")
        except requests.RequestException as exc:
            entry.update(status="http_failed", error=f"{type(exc).__name__}: {exc}")
            return entry, None, entry["error"]
        entry["status"] = "received"
        return entry, response.content, None


def retrieve_pubmed(query: str, output, *, page_size: int = 100,
                    max_records: int = 1000, fetch_size: int = 200,
                    timeout: float = 60, sort: str = "pub_date", transport=None) -> dict:
    """Retrieve a bounded scope into a new directory, returning its summary.

    ``complete_with_user_limit`` means all requested records were obtained, with
    explicit query truncation. A PubMed API window that prevents the requested
    scope, query drift, duplicate/missing IDs, or any failed request is incomplete.
    The caller must inspect ``query_coverage_complete`` even on exit code 0.
    A supplied transport is intended for offline tests, not API-key configuration.
    """
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be a nonempty public PubMed search expression")
    _positive_int(page_size, "page_size", PUBMED_WINDOW)
    _positive_int(max_records, "max_records")
    _positive_int(fetch_size, "fetch_size", 200)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a finite positive number")
    if sort not in {"pub_date", "relevance"}:
        raise ValueError("sort must be pub_date or relevance")
    isolation.check_io(core.ROOT, output=output)
    folder = Path(output).resolve()
    # mkdir(exist_ok=False) protects even an empty existing output directory.
    folder.mkdir(parents=True, exist_ok=False)
    started_at = now()
    owned = transport is None
    if owned:
        transport = requests.Session()
        transport.headers["User-Agent"] = "epistat-workflow/0.1 public-bibliographic-research"
    requester = _Requester(transport, folder, timeout)
    issues, pages, batches, records, ids = [], [], [], [], []
    seen_ids = set()
    duplicate_search_ids, invalid_search_ids = [], []
    total_hits = None
    target = None
    retstart = 0
    search_occurrences = 0
    searched_slots = 0
    failed_fetch_ids, missing_fetch_ids = [], []

    def issue(kind: str, **details):
        issues.append({"kind": kind, "status": "incomplete", **details})

    try:
        while target is None or retstart < target:
            requested = min(page_size, max_records, PUBMED_WINDOW) if target is None else min(page_size, target - retstart)
            params = {"db": "pubmed", "term": query, "retmode": "json",
                      "retstart": retstart, "retmax": requested, "sort": sort, "tool": "epistat"}
            entry, body, error = requester.get("esearch.fcgi", params, "json")
            if error:
                issue("search_request_failed", retstart=retstart, error=error, request=entry["sequence"])
                break
            try:
                payload = core.strict_json(body)
                if not isinstance(payload, dict) or not isinstance(payload.get("esearchresult"), dict):
                    raise ValueError("Expected an esearchresult object")
                result = payload["esearchresult"]
                query_errors = payload.get("error") or payload.get("ERROR") or result.get("error") or result.get("ERROR") or result.get("errorlist")
                if query_errors:
                    raise ValueError(f"PubMed query errors: {query_errors}")
                count_text = str(result["count"])
                if not count_text.isdecimal():
                    raise ValueError("count must be a nonnegative integer")
                count = int(count_text)
                page_ids = result["idlist"]
                if not isinstance(page_ids, list):
                    raise ValueError("idlist must be a list")
            except (ValueError, KeyError, TypeError) as exc:
                entry.update(status="parse_failed", error=str(exc))
                issue("search_response_invalid", retstart=retstart, error=str(exc), request=entry["sequence"])
                break
            if total_hits is None:
                total_hits = count
                target = min(total_hits, max_records, PUBMED_WINDOW)
                if total_hits > PUBMED_WINDOW and max_records > PUBMED_WINDOW:
                    issue("pubmed_10000_window", total_hits=total_hits, requested_max_records=max_records,
                          retrievable_target=target,
                          remedy="Narrow the query into documented non-overlapping subqueries; retstart cannot bypass 10000.")
            elif count != total_hits:
                issue("search_count_drift", retstart=retstart, initial_count=total_hits, observed_count=count)
            expected = min(requested, max(0, target - retstart))
            if len(page_ids) != expected:
                issue("search_page_cardinality", retstart=retstart, expected=expected, returned=len(page_ids))
            if "retstart" in result and str(result["retstart"]) != str(retstart):
                issue("search_retstart_mismatch", expected=retstart, returned=result["retstart"])
            pages.append({"retstart": retstart, "requested_retmax": requested, "expected_ids": expected,
                          "total_hits": count, "returned_ids": page_ids,
                          "raw_response": entry["raw_response"],
                          "query_translation": result.get("querytranslation"),
                          "warnings": result.get("warninglist", {})})
            search_occurrences += len(page_ids)
            searched_slots += expected
            # Never import IDs beyond the requested bounded scope.
            for value in page_ids[:expected]:
                if isinstance(value, bool) or not str(value).isdecimal() or int(str(value)) < 1:
                    invalid_search_ids.append(value)
                    issue("invalid_search_pmid", retstart=retstart, value=value)
                    continue
                pmid = str(value)
                if pmid in seen_ids:
                    duplicate_search_ids.append(pmid)
                    issue("duplicate_search_pmid", retstart=retstart, pmid=pmid)
                    continue
                seen_ids.add(pmid)
                ids.append(pmid)
            entry["status"] = "parsed"
            retstart += requested
            if target == 0:
                break

        if target is not None and len(ids) != target:
            issue("search_scope_missing_ids", target=target, unique_ids=len(ids), missing_count=target - len(ids))

        for offset in range(0, len(ids), fetch_size):
            expected_ids = ids[offset:offset + fetch_size]
            params = {"db": "pubmed", "id": ",".join(expected_ids), "retmode": "xml", "tool": "epistat"}
            entry, body, error = requester.get("efetch.fcgi", params, "xml")
            batch = {"requested_ids": expected_ids, "request": entry["sequence"], "parsed_ids": [],
                     "raw_response": entry.get("raw_response"), "status": "incomplete"}
            batches.append(batch)
            if error:
                failed_fetch_ids.extend(expected_ids)
                issue("fetch_request_failed", requested_ids=expected_ids, error=error, request=entry["sequence"])
                continue
            try:
                tree = ET.fromstring(body)
                if tree.tag != "PubmedArticleSet":
                    raise ValueError(f"Expected PubmedArticleSet, received {tree.tag}")
            except (ValueError, ET.ParseError) as exc:
                entry.update(status="parse_failed", error=str(exc))
                failed_fetch_ids.extend(expected_ids)
                issue("fetch_response_invalid", requested_ids=expected_ids, error=str(exc), request=entry["sequence"])
                continue
            found = set()
            batch_issue_start = len(issues)
            for position, node in enumerate(tree, start=1):
                if node.tag == "PubmedBookArticle":
                    issue("unsupported_pubmed_book", request=entry["sequence"], element=position,
                          raw_response=entry["raw_response"])
                    continue
                if node.tag != "PubmedArticle":
                    issue("unexpected_xml_element", tag=node.tag, request=entry["sequence"], element=position)
                    continue
                try:
                    wrapper = ET.Element("PubmedArticleSet")
                    wrapper.append(node)
                    record = parse_pubmed(ET.tostring(wrapper, encoding="utf-8"))[0]
                    pmid = record["pmid"]
                    if not pmid.isdecimal() or int(pmid) < 1:
                        raise ValueError("Article PMID is missing or invalid")
                except (AttributeError, KeyError, IndexError, TypeError, ValueError, ET.ParseError) as exc:
                    issue("article_parse_failed", request=entry["sequence"], element=position,
                          raw_response=entry["raw_response"], error=str(exc))
                    continue
                if pmid not in expected_ids:
                    issue("unexpected_fetch_pmid", pmid=pmid, request=entry["sequence"])
                    continue
                if pmid in found:
                    issue("duplicate_fetch_pmid", pmid=pmid, request=entry["sequence"])
                    continue
                found.add(pmid)
                record.update(fulltext_read=False, claim_supported=False, novelty_status="UNVERIFIED",
                              fulltext_download_status="not_attempted", crossref_status="not_checked",
                              metadata_status="complete", api_source=EUTILS + "efetch.fcgi",
                              raw_response=entry["raw_response"], raw_sha256=entry["sha256"],
                              retrieved_at=entry["finished_at"])
                if not record["title"]:
                    record.update(metadata_status="incomplete", metadata_verified=False)
                    issue("missing_article_title", pmid=pmid, request=entry["sequence"])
                records.append(record)
                batch["parsed_ids"].append(pmid)
            missing = [pmid for pmid in expected_ids if pmid not in found]
            batch["missing_ids"] = missing
            if missing:
                missing_fetch_ids.extend(missing)
                issue("missing_fetch_pmids", missing_ids=missing, request=entry["sequence"])
            if len(issues) == batch_issue_start:
                batch["status"] = "complete"
            entry["status"] = "parsed" if batch["status"] == "complete" else "parsed_incomplete"
    finally:
        if owned:
            transport.close()

    user_limit = total_hits is not None and total_hits > max_records
    api_limit = total_hits is not None and total_hits > PUBMED_WINDOW and max_records > PUBMED_WINDOW
    incomplete = bool(issues)
    coverage_complete = not incomplete and total_hits == len(records)
    summary = {"schema_version": 1, "query": query, "searched_at": started_at, "finished_at": now(),
               "api_source": EUTILS, "output": str(folder), "page_size": page_size,
               "fetch_size": fetch_size, "requested_max_records": max_records, "sort": sort,
               "total_hits": total_hits, "bounded_target": target,
               "search_requested_slots": searched_slots, "search_returned_id_occurrences": search_occurrences,
               "search_unique_ids": len(ids), "requested_pmids": ids,
               "returned_records": len(records), "missing_search_count": None if target is None else target - len(ids),
               "duplicate_search_ids": duplicate_search_ids, "invalid_search_ids": invalid_search_ids,
               "failed_fetch_ids": failed_fetch_ids, "missing_fetch_ids": missing_fetch_ids,
               "truncated": total_hits is not None and total_hits > len(records),
               "truncation_reasons": (["user_max_records"] if user_limit else []) + (["pubmed_10000_window"] if api_limit else []),
               "pubmed_result_window": PUBMED_WINDOW, "total_exceeds_pubmed_window": total_hits is not None and total_hits > PUBMED_WINDOW,
               "requested_scope_complete": not incomplete, "query_coverage_complete": coverage_complete,
               "status": "incomplete" if incomplete else "complete_with_user_limit" if user_limit else "complete",
               "pages": pages, "fetch_batches": batches, "issues": issues,
               "coverage_note": "Public metadata retrieval only; user limits and the PubMed 10000 window are explicit. Query drift without count changes or duplicate IDs is not detectable. Not a systematic review or proof of novelty.",
               "evidence_states": {"fulltext_read": False, "claim_supported": False, "novelty_status": "UNVERIFIED"},
               "rate_limit": {"minimum_request_interval_seconds": MIN_REQUEST_INTERVAL, "retries": 0,
                              "scope": "This process only; other processes on the same IP must share the NCBI quota."}}
    artifacts = requester.artifacts + [_write_json(folder / "records.json", records),
                                       _write_json(folder / "requests.json", requester.logs),
                                       _write_json(folder / "summary.json", summary)]
    _write_json(folder / "manifest.json", {"schema_version": 1, "query": query, "created_at": now(),
                                         "artifacts": artifacts, "self_hash_excluded": True})
    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--query", required=True, help="Public PubMed search expression")
    parser.add_argument("--output", required=True, help="New directory; existing directories are refused")
    parser.add_argument("--page-size", type=int, default=100)
    parser.add_argument("--max-records", type=int, default=1000)
    parser.add_argument("--fetch-size", type=int, default=200)
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--sort", choices=["pub_date", "relevance"], default="pub_date")
    args = parser.parse_args(argv)
    try:
        summary = retrieve_pubmed(args.query, args.output, page_size=args.page_size,
                                  max_records=args.max_records, fetch_size=args.fetch_size,
                                  timeout=args.timeout, sort=args.sort)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps({key: summary[key] for key in
                      ("status", "total_hits", "returned_records", "requested_scope_complete",
                       "query_coverage_complete", "output")}, ensure_ascii=False))
    return 1 if summary["status"] == "incomplete" else 0


if __name__ == "__main__":
    raise SystemExit(main())
