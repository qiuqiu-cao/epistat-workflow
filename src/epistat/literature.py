from __future__ import annotations
import csv
from datetime import date
from pathlib import Path
import re
import time
import uuid
import xml.etree.ElementTree as ET
import requests
from . import core, isolation
from .contracts import check_source_identity, merge_source, review_alerts
from .core import json_read, json_write, now

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"

def session():
    s = requests.Session()
    s.headers["User-Agent"] = "epistat-workflow/0.1 public-bibliographic-research"
    return s

def text_of(node):
    return " ".join("".join(node.itertext()).split()) if node is not None else ""

def parse_pubmed(xml):
    root = ET.fromstring(xml)
    records = []
    for article in root.findall(".//PubmedArticle"):
        citation = article.find("MedlineCitation")
        if citation is None:
            continue
        a = citation.find("Article")
        if a is None:
            continue
        pmid = text_of(citation.find("PMID"))
        # A PubmedArticle can also contain reference-list ArticleId elements.
        # Only PubmedData identifiers describe the article being catalogued.
        ids = {"pmid": pmid}
        for node in article.findall("PubmedData/ArticleIdList/ArticleId"):
            kind, value = node.get("IdType"), text_of(node)
            if kind in ("pmc", "pmcid", "pmcaid"):
                kind = "pmcid"
                if not re.fullmatch(r"(?i)(?:PMC)?[1-9][0-9]*", value):
                    raise ValueError("Invalid PMCID")
                value = "PMC" + re.sub(r"(?i)^pmc", "", value)
            if kind in ("pmid", "pubmed", "doi", "pmcid") and value:
                kind = "pmid" if kind == "pubmed" else kind
                check_source_identity(ids, {kind: value})
                ids[kind] = value
        title = text_of(a.find("ArticleTitle"))
        types = [text_of(n) for n in a.findall("PublicationTypeList/PublicationType")]
        alerts = [v for v in types if v.casefold() in {"retracted publication", "retraction of publication",
                  "expression of concern", "published erratum", "corrected and republished article"}]
        for link in citation.findall("CommentsCorrectionsList/CommentsCorrections"):
            relation = link.get("RefType", "")
            if relation.startswith(("Retraction", "Retracted", "Erratum", "ExpressionOfConcern", "Corrected")):
                alerts.append(relation + " " + (text_of(link.find("PMID")) or "unlinked"))
        pub = a.find("Journal/JournalIssue/PubDate")
        year_text = (text_of(pub.find("Year")) or text_of(pub.find("MedlineDate"))) if pub is not None else ""
        year_match = re.search(r"\d{4}", year_text)
        month_raw = text_of(pub.find("Month")) if pub is not None else ""
        day_raw = text_of(pub.find("Day")) if pub is not None else ""
        months = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
                  "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
        pub_year = int(year_match.group()) if year_match else None
        pub_month = int(month_raw) if month_raw.isdigit() and 1 <= int(month_raw) <= 12 else months.get(month_raw[:3].lower())
        pub_day = int(day_raw) if day_raw.isdigit() and 1 <= int(day_raw) <= 31 else None
        if pub_year and pub_month and pub_day:
            try:
                date(pub_year, pub_month, pub_day)
                pub_date_iso, date_precision = f"{pub_year:04d}-{pub_month:02d}-{pub_day:02d}", "day"
            except ValueError:
                pub_date_iso, date_precision = f"{pub_year:04d}-{pub_month:02d}", "month"
        elif pub_year and pub_month:
            pub_date_iso, date_precision = f"{pub_year:04d}-{pub_month:02d}", "month"
        elif pub_year:
            pub_date_iso, date_precision = f"{pub_year:04d}", "year"
        else:
            pub_date_iso, date_precision = "", "unknown"
        authors = []
        for author in a.findall("AuthorList/Author"):
            collective = text_of(author.find("CollectiveName"))
            authors.append(collective or (text_of(author.find("LastName")) + ", " + text_of(author.find("ForeName"))).strip(", "))
        records.append({"source_id": "PMID" + pmid, "pmid": pmid, "doi": ids.get("doi", ""),
                        "pmcid": ids.get("pmcid", ""), "title": title,
                        "journal": text_of(a.find("Journal/Title")), "year": pub_year,
                        "published_date": pub_date_iso, "date_precision": date_precision,
                        "authors": authors, "abstract": "\n".join(text_of(n) for n in a.findall("Abstract/AbstractText")),
                        "publication_types": types, "publication_alerts": sorted(set(alerts)),
                        "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                        "metadata_verified": bool(title and re.fullmatch("[1-9][0-9]*", pmid)),
                        "fulltext_available": bool(ids.get("pmcid")), "fulltext_read": False, "claim_supported": False})
    return records

def escape_bib(text):
    return str(text).replace("\\", "\\textbackslash{}").replace("{", "\\{").replace("}", "\\}").replace("&", "\\&").replace("%", "\\%").replace("_", "\\_").replace("#", "\\#")

def exports(path, records):
    bib, ris = [], []
    for r in records:
        bib.append("@article{" + r["source_id"] + ",\n" + ",\n".join(
            f"  {k} = {{{escape_bib(v)}}}" for k, v in {"title": r["title"], "author": " and ".join(r["authors"]),
                "journal": r["journal"], "year": r["year"] or "", "doi": r["doi"], "url": r["url"]}.items()) + "\n}")
        ris += ["TY  - JOUR", "ID  - " + r["source_id"], "TI  - " + r["title"]]
        ris += ["AU  - " + a for a in r["authors"]]
        ris += ["JO  - " + r["journal"], "PY  - " + str(r["year"] or ""), "DO  - " + r["doi"], "UR  - " + r["url"], "ER  - ", ""]
    (path / "references.bib").write_text("\n\n".join(bib) + "\n", encoding="utf-8")
    (path / "references.ris").write_text("\n".join(ris), encoding="utf-8")

def _crossref(transport, record):
    doi = record["doi"]
    response = transport.get("https://api.crossref.org/works/" + requests.utils.quote(doi, safe=""),
                             timeout=20, allow_redirects=False)
    response.raise_for_status()
    item = core.strict_json(response.content)["message"]
    if str(item.get("DOI") or "").strip().casefold() != doi.casefold():
        raise ValueError("Crossref returned a different DOI")
    other = (item.get("title") or [""])[0]
    def normalize(title):
        return "".join(c for c in title.casefold() if c.isalnum())
    title = normalize(record["title"])
    record["crossref_status"] = ("title_match" if title and normalize(other) == title
                                 else "title_diff_review_needed")
    for relation in ("update-to", "updated-by"):
        for update in item.get(relation, []):
            record["publication_alerts"].append(
                f"Crossref {relation} {update.get('type', 'unknown')} {update.get('DOI', '')}".strip())
    return {"source_id": record["source_id"], "doi": doi, "crossref_title": other,
            "status": record["crossref_status"], "publication_alerts": record["publication_alerts"]}


def _fulltext(transport, record, folder, fetch, attempt, downloads):
    """Only reuse or store an identified full article. Never overwrite original bytes."""
    from .evidence import checked_xml, verify_fulltext
    filename = "fulltext/" + record["pmcid"] + ".xml"
    target = folder / filename
    if target.resolve() != target or (target.is_file() and target.stat().st_nlink != 1):
        raise ValueError("Redirected or ambiguous full text")
    if target.is_file():
        content = target.read_bytes()
        status = "retained"
    elif fetch:
        time.sleep(0.35)
        response = transport.get(EUTILS + "efetch.fcgi", params={"db": "pmc",
            "id": record["pmcid"].removeprefix("PMC"), "retmode": "xml", "tool": "epistat"},
            timeout=60, allow_redirects=False)
        response.raise_for_status()
        content, status = response.content, "downloaded"
        # Preserve rejected responses outside the evidence index. A later row can still veto this batch.
        incoming = isolation.evidence_path(attempt, attempt / filename)
        incoming.parent.mkdir(exist_ok=True)
        with incoming.open("xb") as stream:
            stream.write(content)
    else:
        return
    article, _, _ = checked_xml({}, content, filename)
    digest = verify_fulltext(record, content, filename, article=article)
    if status == "downloaded":
        downloads.append((incoming, target, digest, article))
    record.update(fulltext_download_status=status, fulltext_file=filename, fulltext_sha256=digest)


def _prior_reviews(path):
    if not path.exists():
        return {}, []
    rows = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        columns = reader.fieldnames or []
        if len(set(columns)) != len(columns) or "source_id" not in columns:
            raise ValueError("Invalid review matrix header")
        for row in reader:
            key = row["source_id"]
            if not key or key in rows or None in row:
                raise ValueError("Ambiguous prior review")
            rows[key] = row
    return rows, columns


def _retrieved_ids(folder, records, *, articles=()):
    """Remember only identity constraints. The current book and original reviews remain separate."""
    from .contracts import _link_witnesses, source_identifiers, usable_identifiers
    from .documents import _registered, check_registration
    from .evidence import _record_list

    retained = {}
    inputs = []
    for name in ("retrieved_ids.json", "records.json"):
        path = isolation.evidence_path(folder.parent, folder / name)
        if path.is_file():
            inputs.extend(_registered(row) for row in _record_list(path.read_bytes()))
    inputs.extend(records)
    _link_witnesses({}, [], [], inputs, complete=True)
    check_registration(folder.parent, [*records, *articles])
    for item in inputs:
        ids = usable_identifiers(source_identifiers(item))
        aliases = item.get("aliases", [])
        if not ids and not aliases:
            continue
        key = item.get("source_id")
        saved = retained.setdefault(key, {"source_id": key})
        saved.update(ids)
        if aliases:
            saved["aliases"] = sorted(set(saved.get("aliases", [])).union(aliases))
    return list(retained.values())


def _publish(folder, records, xml, log, crossref, *, downloads=()):
    from .documents import _immutable, sha
    review = folder / "review_matrix.csv"
    old, extra = _prior_reviews(review)
    fields = ["source_id", "title", "year", "doi", "pmid", "pmcid", "metadata_verified", "fulltext_available",
              "fulltext_sha256", "fulltext_read", "claim_supported", "crossref_status", "publication_alerts"]
    manual = ["target_parameter", "design", "missingness", "variance_method", "scope_boundary",
              "evidence_location", "review_note"]
    reviewed, bibliography = [], []
    for record in records:
        previous = old.pop(record["source_id"], {})
        record["publication_alerts"] = review_alerts(record, previous)
        row = {k: record.get(k, "") for k in fields}
        row["publication_alerts"] = " | ".join(record["publication_alerts"])
        check_source_identity(previous, row)
        if previous and any(previous.get(k) and not row[k] for k in ("doi", "pmid", "pmcid")):
            raise ValueError("Lost bibliographic identifier. Reconcile the prior review first.")
        has_reading = any(str(previous.get(k, "")).strip().casefold() in {"1", "true", "yes"}
                          for k in ("fulltext_read", "claim_supported"))
        if has_reading and not previous.get("fulltext_sha256"):
            raise ValueError("Recheck the unbound historical reading before refreshing its source")
        if previous.get("title") and previous["title"] != row["title"]:
            raise ValueError("Changed title. Reconcile the prior review before replacing metadata.")
        if previous.get("fulltext_sha256") and not row["fulltext_sha256"]:
            raise ValueError("Missing previously registered original")
        bibliography.append(row)
        decision = {k: previous[k] for k in ("fulltext_read", "claim_supported") if k in previous}
        if has_reading:
            # Current metadata belongs in the bibliography. Never append new
            # identifying facts to the evidence under an existing judgment.
            decision.update({k: previous.get(k, "") for k in ("doi", "pmid", "pmcid", "fulltext_sha256")})
        reviewed.append({**previous, **row, **decision})
    reviewed.extend(old.values())
    identities = _retrieved_ids(folder, records, articles=[article for _, _, _, article in downloads])
    for incoming, target, digest, _ in downloads:
        content = isolation.evidence_path(folder.parent, incoming).read_bytes()
        if sha(content) != digest:
            raise ValueError("Full text changed before registration")
        _immutable(isolation.evidence_path(folder.parent, target), content)
        incoming.unlink()
    if identities:
        json_write(folder / "retrieved_ids.json", identities)
    for name, columns, rows in [("bibliography.csv", fields, bibliography),
                                ("review_matrix.csv", list(dict.fromkeys(fields + manual + extra)), reviewed)]:
        with (folder / name).open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)
    (folder / "pubmed_records.xml").write_bytes(ET.tostring(xml, encoding="utf-8", xml_declaration=True))
    json_write(folder / "records.json", records)
    json_write(folder / "search_log.json", log)
    json_write(folder / "crossref_verification.json", crossref)
    exports(folder, records)


def _observe_alerts(observed, rows, *, registered=False):
    """Preserve negative notices from identified responses even if refresh later aborts."""
    for row in rows:
        if row.get("publication_alerts") and (registered or row.get("metadata_verified") is True):
            key = row["source_id"]
            fields = ("source_id", "pmid", "pmcid", "doi", "doi_or_pmid", "publication_alerts")
            note = {k: row[k] for k in fields if k in row}
            observed[key] = merge_source(observed.get(key, {}), note)


def search_literature(study, as_of=None, limit=20, fulltext=False, *, queries=None, include_seed_pmids=None):
    """Bounded study search using the same auditable PubMed retrieval as batch mode."""
    from .pubmed_batch import retrieve_pubmed
    from .documents import _registered
    from .evidence import _record_list
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("Literature limit must be 1–200 per query")
    if isinstance(queries, str):
        queries = [queries]
    if (include_seed_pmids or not isinstance(queries, (list, tuple)) or not queries
            or not all(isinstance(q, str) and q.strip() for q in queries)):
        raise ValueError("Supply this study's explicit public --query. No automatic seeds.")
    end = date.fromisoformat(as_of or now()[:10])
    study = isolation.require_study(Path(study))
    if not study.is_dir():
        raise ValueError("Create the study before retrieving literature")
    folder = study / "literature"
    for name in ("", "fulltext", "retrieval", "records.json", "search_log.json", "pubmed_records.xml",
                 "bibliography.csv", "review_matrix.csv", "crossref_verification.json", "references.bib", "references.ris",
                 "publication_alerts.json", "retrieved_ids.json"):
        path = folder / name
        if path.resolve() != path or (path.is_file() and path.stat().st_nlink != 1):
            raise ValueError("Ambiguous literature path")
    isolation.check_io(core.ROOT, study, output=folder)
    attempt = folder / "retrieval" / uuid.uuid4().hex
    log = dict(searched_at=now(), as_of=str(end), queries=[], seed_pmids=[], failures=[],
               retrieval=attempt.relative_to(study).as_posix(),
               coverage="Bounded PubMed query. Inspect returned dates. Not a systematic review or proof of novelty.")
    notices = folder / "publication_alerts.json"
    observed = {}
    if notices.is_file():
        for note in json_read(notices):
            key = note["source_id"]
            observed[key] = merge_source(observed.get(key, {}), note)
    transport = session()
    records, crossref = {}, []
    xml = ET.Element("PubmedArticleSet")
    try:
        for i, expr in enumerate(queries, start=1):
            if i > 1:
                time.sleep(0.35)
            term = f'({expr.strip()}) AND ("1800/01/01"[Date - Publication] : "{end:%Y/%m/%d}"[Date - Publication])'
            label = f"custom_{i}"
            location = attempt / label
            summary = retrieve_pubmed(term, location, page_size=limit, max_records=limit, transport=transport)
            log["queries"].append(dict(label=label, query=term, total_hits=summary["total_hits"],
                returned_ids=summary["requested_pmids"], truncated=not summary["query_coverage_complete"],
                status=summary["status"], manifest_sha256=core.digest(location / "manifest.json")))
            rows = json_read(location / "records.json")
            _observe_alerts(observed, rows)
            if not summary["requested_scope_complete"]:
                log["failures"].append({"operation": "search", "label": label, "issues": summary["issues"]})
                continue
            for batch in summary["fetch_batches"]:
                xml.extend(ET.fromstring((location / batch["raw_response"]).read_bytes()))
            for row in rows:
                key = row["source_id"]
                row["raw_response"] = (location / row["raw_response"]).relative_to(study).as_posix()
                if key in records and records[key]["title"] != row["title"]:
                    raise ValueError("PubMed title changed during retrieval")
                records[key] = merge_source(records.get(key, {}), row)
        if log["failures"]:
            reason = "All PubMed search queries failed" if len(log["failures"]) == len(queries) else "Incomplete PubMed retrieval"
            raise RuntimeError(f"{reason}. Existing bibliography preserved. See {attempt}")
        prior = {}
        if (folder / "records.json").exists():
            for row in _record_list((folder / "records.json").read_bytes()):
                row = _registered(row)
                if row["source_id"] in prior:
                    raise ValueError("Ambiguous previous bibliographic records")
                prior[row["source_id"]] = row
            # Existing local alerts may predate both the notice file and the review matrix.
            _observe_alerts(observed, prior.values(), registered=True)
        seen, downloads = {}, []
        for key, record in records.items():
            previous = prior.get(key, {})
            check_source_identity(previous, record)
            for ident in ("doi", "pmcid"):
                value = record.get(ident, "").casefold()
                if value and seen.setdefault((ident, value), key) != key:
                    raise ValueError(f"Two PMIDs share a {ident}. Reconcile identities before merging.")
            if record["doi"]:
                try:
                    crossref.append(_crossref(transport, record))
                    _observe_alerts(observed, [record])
                except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError) as exc:
                    record["crossref_status"] = "lookup_failed"
                    crossref.append({"source_id": key, "error": str(exc)})
                    log["failures"].append({"operation": "crossref", "source_id": key, "error": str(exc)})
                time.sleep(0.15)
            if record["pmcid"]:
                try:
                    _fulltext(transport, record, folder, fulltext, attempt, downloads)
                except (requests.RequestException, ValueError, OSError) as exc:
                    record["fulltext_download_status"] = "failed"
                    log["failures"].append({"operation": "fulltext", "source_id": key, "error": str(exc)})
            if previous.get("fulltext_file") and not record.get("fulltext_file"):
                raise ValueError("Missing or inconsistent previously retrieved full text")
            check_source_identity(previous, record)
            record["publication_alerts"] = merge_source(previous, record)["publication_alerts"]
            if key in observed:
                record["publication_alerts"] = merge_source(observed[key], record)["publication_alerts"]
        log["record_count"] = len(records)
        _publish(folder, list(records.values()), xml, log, crossref, downloads=downloads)
        log["refreshed"] = True
    except Exception as exc:
        log.update(refreshed=False, error=str(exc))
        raise
    finally:
        transport.close()
        if attempt.is_dir():
            json_write(attempt / "outcome.json", log)
            if observed:
                json_write(notices, list(observed.values()))
    return {"records": len(records), "search_failures": log["failures"], "output": str(folder),
            "retrieval": log["retrieval"], "publication_alerts": {
                k: v["publication_alerts"] for k, v in records.items() if v["publication_alerts"]}}
