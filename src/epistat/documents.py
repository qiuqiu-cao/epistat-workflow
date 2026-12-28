"""Explicit, local document ingestion; public originals contain no review state."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from typing import Any
import uuid

if __package__:  # The separate document parser runs this file directly without project imports.
    from . import contracts, core, isolation

MAX_DOCUMENT_BYTES = 128 * 1024 * 1024
METADATA_FIELDS = {"source_id", "doi", "pmid", "pmcid", "title", "authors", "journal", "year",
                   "volume", "issue", "pages", "url", "abstract", "metadata_verified"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def project_root(study: Path) -> Path:
    study = Path(study).resolve()
    if study.parent.name.casefold() == "studies":
        return study.parent.parent
    for parent in (study, *study.parents):
        if (parent / "config/tool_runtime.json").is_file() or (parent / "config/knowledge.json").is_file():
            return parent
        if parent.name == "studies":
            return parent.parent
    # Isolated studies in tests need no globally shared state.
    return study.parent


def _bounded(root: Path, path: Path) -> Path:
    return isolation.evidence_path(root, path)


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    os.replace(tmp, path)


def _immutable(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.parent / (".tmp-" + uuid.uuid4().hex[:12])
    stream = temp.open("xb")
    try:
        with stream:
            stream.write(data)
        try:
            # Windows rename is exclusive. Linking first leaves two names that
            # the research-command ownership guard correctly refuses to mutate.
            if os.name == "nt":
                os.rename(temp, path)
            else:
                os.link(temp, path)
        except FileExistsError:
            if _bounded(path.parent, path).read_bytes() != data:
                raise ValueError("Immutable original or parse record has changed: " + str(path))
    finally:
        temp.unlink(missing_ok=True)


def normalize_doi(value):
    return contracts.source_identifier("doi", value)


def _registered(row):
    if row.get("source_id") not in (None, "") or not (row.get("doi") or row.get("pmid")):
        return row
    # Use only this observation's explicit fields. Never borrow a key from a later supplement.
    ids = contracts.usable_identifiers({"doi": normalize_doi(row.get("doi")),
                                        "pmid": contracts.source_identifier("pmid", row.get("pmid"))})
    if not ids:
        raise ValueError("Missing source ID and no usable DOI or PMID")
    key = "DOI:" + ids["doi"] if "doi" in ids else "PMID" + ids["pmid"]
    return {**row, "source_id": key}


def _attachment_ids(item):
    ids = item.get("source_identity")
    if ids is None:
        return {}
    if not isinstance(ids, dict) or contracts.usable_identifiers(ids) != ids:
        raise ValueError("Invalid attachment source identity")
    return ids


def retain_identities(index, study=None, *, data=None, originals=None):
    """Retain negative constraints only. Never supply an article, a text or a positive review."""
    checked = index.copy()
    for kind, group in (("attachments", "documents"), ("library_links", "links")):
        name = f"literature/{kind}.json"
        if data is None:
            path = _bounded(study, study / name)
            if not path.exists():
                continue
            raw = path.read_bytes()
        elif name in data:
            raw = data[name]
        else:
            continue
        value = core.strict_json(raw)
        if not isinstance(value, dict) or not isinstance(value.get(group), list):
            raise ValueError("Invalid local source associations")
        rows = value[group]
        if group == "links":
            retired = value.get("retained_identities", [])
            if not isinstance(retired, list):
                raise ValueError("Invalid prior bibliographic identities")
            rows = rows + retired
        for item in rows:
            if not isinstance(item, dict):
                raise ValueError("Invalid source association")
            ids = _attachment_ids(item) if group == "documents" else contracts.source_identifiers(item, constraint=True)
            if ids:
                if originals is not None and group == "documents" and item.get("original_sha256"):
                    originals[item["original_sha256"]] = ids
                # The catalog may add a veto but cannot identify a page that was read under fewer IDs.
                linked = ids
                if group == "documents" and "catalog_identity" in item:
                    public = item["catalog_identity"]
                    if (item.get("visibility") != "public" or not isinstance(public, dict)
                            or contracts.usable_identifiers(public) != public or not ids.items() <= public.items()):
                        raise ValueError("Inconsistent public identifiers for this document")
                    linked = public
                row = {"source_id": item.get("source_id"), "aliases": item.get("aliases", []), **linked}
                key = contracts.bind_source(checked, row)
                current = {k for k in ("pmid", "pmcid", "doi") if ("bound:" + k, key) in index}
                if current and not current.intersection(ids):
                    raise ValueError("Historical and current source have no common identifier. Verify before use")
    return checked


def source_groups(study, *, for_linking=False, query=None):
    """Local source state remains in the study; never read it from the library."""
    from .evidence import _record_list
    study = isolation.require_study(study)
    groups, identities = {}, {}
    for relative in ("literature/combined_records.json", "literature/records.json", "protocol/evidence_sources.json"):
        path = _bounded(study, study / relative)
        if path.exists():
            # Validate the entire registration before exposing even the first row for sharing.
            for item in _record_list(path.read_bytes()):
                row = _registered(item)
                key = contracts.bind_source(identities, row)
                groups.setdefault(key, []).append(row)
    checks = retain_identities(identities, study)
    if query is not None:
        local_identity(checks, query)  # Historical ambiguity can only veto a lookup.
    return groups, checks if for_linking else identities


def source_records(study):
    return [r for rows in source_groups(study)[0].values() for r in rows]


def local_identity(identities, source):
    """Use both namespaces. A naked number can name two different works."""
    key = str(source).strip()
    if not key:
        raise ValueError("Source identifier cannot be empty")
    named = contracts.source_identifiers({"doi_or_pmid": key})
    facts = [("source_id", key), *named.items()]
    matched = {identities[f] for f in facts if f in identities}
    if len(matched) > 1:
        raise ValueError("Ambiguous source: distinguish the local ID from the public identifier")
    return next(iter(matched), None)


def matching_source_records(study, source):
    """Return the individual registrations, including sparse rows of the same work."""
    groups, identities = source_groups(study, query=source)
    key = local_identity(identities, source)
    if key not in groups:
        raise ValueError("Source is not registered in this study: " + str(source))
    return groups[key]


def _article(rows):
    # Preserve all identity constraints, even when a later row replaces aliases or a mixed field.
    record, known, names = {}, {}, set()
    for row in rows:
        record = contracts.merge_source(record, row)
        known.update(contracts.source_identifiers(row))
        names.update([row["source_id"], *row.get("aliases", [])])
    names.discard(record["source_id"])
    if names:
        record["aliases"] = sorted(names)
    # An alias alone does not authorize making a document public.
    if any(row.get("doi") or row.get("pmid") for row in rows):
        record.update(known)
    return record


def resolve_source(study, source):
    return _article(matching_source_records(study, source))


def _catalog(library):
    library.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(_bounded(library, library / "catalog.sqlite3"), timeout=30)
    conn.execute("CREATE TABLE IF NOT EXISTS sources (id TEXT PRIMARY KEY, doi TEXT UNIQUE, pmid TEXT UNIQUE, metadata TEXT NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS aliases (alias TEXT PRIMARY KEY, source_id TEXT NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS alias_scopes (alias TEXT NOT NULL, study_root TEXT NOT NULL, source_id TEXT NOT NULL, PRIMARY KEY(alias,study_root))")
    return conn


def _public_ids(record):
    contracts.bind_source({}, record)
    if not (record.get("doi") or record.get("pmid")):
        raise ValueError("Public sharing requires a DOI or PMID identity")
    ids = contracts.source_identifiers(record)
    valid = contracts.usable_identifiers(ids)
    if "pmcid" in ids and "pmcid" not in valid:
        raise ValueError("Invalid public PMCID")
    if valid != ids or not (ids.get("doi") or ids.get("pmid")):
        raise ValueError("Invalid public DOI or PMID")
    return ids


def scoped_name(name):
    """Keep legacy bare PMID keys unchanged. Local number keys need a separate namespace."""
    return "source_id:" + name if name.isdecimal() or name.startswith("source_id:") else name


def _store_source(conn, record, ids, scope, public_index):
    doi, pmid = ids.get("doi", ""), ids.get("pmid", "")
    metadata = {k: v for k, v in record.items() if k in METADATA_FIELDS and k != "metadata_verified"}
    canonical = ({"DOI:" + doi, doi} if doi else set()) | ({"PMID" + pmid, pmid} if pmid else set())
    if ids.get("pmcid"):
        canonical.add(ids["pmcid"].upper())
    local = {record["source_id"], *record.get("aliases", [])}
    # Bare PMIDs are global aliases. A numeric local key lives only in its own scope.
    scoped_names = local | (canonical - {pmid})
    aliases = local | canonical
    matched = {public_index[pair] for pair in ids.items() if pair in public_index}
    if len(matched) > 1:
        raise ValueError("DOI, PMID or PMCID refer to conflicting public sources")
    if matched:
        sid = next(iter(matched))
        old_doi, old_pmid, old_meta = conn.execute("SELECT doi,pmid,metadata FROM sources WHERE id=?", (sid,)).fetchone()
        if any(value != public_index.get(("bound:" + kind, sid), value) for kind, value in ids.items() if kind != "pmcid"):
            raise ValueError("Public source identifier conflict")
        previous = core.strict_json(old_meta)
        contracts.check_source_identity(previous, record)
        known = contracts.source_identifiers(previous)
        metadata = {**previous, **{k: v for k, v in metadata.items() if v is not None and v != ""}, **known}
    else:
        sid = "paper_" + sha(("doi:" + doi if doi else "pmid:" + pmid).encode())[:24]
        old_doi = old_pmid = None
    contracts.bind_source(public_index, {"source_id": sid, **ids})
    metadata.update(ids)
    if metadata.get("pmcid"):
        metadata["pmcid"] = metadata["pmcid"].upper()
    for alias in aliases:
        old = conn.execute("SELECT source_id FROM aliases WHERE alias=?", (alias,)).fetchone()
        # DOI/PMID aliases are global; arbitrary local source IDs are scoped.
        if old and old[0] != sid and (scope is None or alias in canonical):
            raise ValueError("Public source alias conflicts with another article: " + alias)
        if scope is not None and alias in scoped_names:
            key = scoped_name(alias)
            if key != alias:
                legacy = conn.execute("SELECT id,pmid,metadata FROM alias_scopes JOIN sources ON sources.id=source_id "
                                      "WHERE alias=? AND study_root=?", (alias, str(scope))).fetchone()
                if legacy and legacy[0] != sid and (legacy[1] != alias or core.strict_json(legacy[2]).get("source_id") == alias):
                    raise ValueError("Conflicting legacy local source name: " + alias)
            scoped = conn.execute("SELECT source_id FROM alias_scopes WHERE alias=? AND study_root=?", (key, str(scope))).fetchone()
            if scoped and scoped[0] != sid:
                raise ValueError("Public source alias conflicts within this study: " + alias)
    conn.execute("INSERT OR REPLACE INTO sources VALUES (?,?,?,?)", (sid, doi or old_doi, pmid or old_pmid, json.dumps(metadata, ensure_ascii=False)))
    for alias in aliases:
        if alias in canonical or not alias.isdecimal():
            conn.execute("INSERT OR IGNORE INTO aliases VALUES (?,?)", (alias, sid))
        if scope is not None and alias in scoped_names:
            conn.execute("INSERT OR IGNORE INTO alias_scopes VALUES (?,?,?)", (scoped_name(alias), str(scope), sid))
    return sid


def _public_index(conn, identities):
    """Only validate connected registrations. A disjoint legacy conflict cannot veto an import."""
    related = {}
    for sid, doi, pmid, stored in conn.execute("SELECT id,doi,pmid,CAST(metadata AS BLOB) FROM sources"):
        # SQLite JSON extraction would collapse true into integer 1. Preserve
        # the actual type and defer failure on corrupt, unconnected rows.
        try:
            metadata = core.strict_json(stored)
        except (ValueError, TypeError, RecursionError):
            metadata = None
        readable = isinstance(metadata, dict)
        raw = dict(doi=doi, pmid=pmid, pmcid=metadata.get("pmcid") if readable else None)
        # Candidate lookup only. One bad field must neither hide other shared
        # identifiers nor force validation of an unrelated legacy entry.
        candidates = {kind: contracts.source_identifier(kind, value) for kind, value in raw.items()
                      if isinstance(value, str) or type(value) is int}
        for pair in contracts.usable_identifiers(candidates).items():
            related.setdefault(pair, []).append((sid, raw, readable))
    index, seen = {}, set()
    pending = {pair for ids in identities for pair in ids.items()}
    while pending:
        for sid, raw, readable in related.pop(pending.pop(), ()):
            if sid in seen:
                continue
            seen.add(sid)
            if not readable:
                raise ValueError("Invalid metadata for a connected public article")
            ids = contracts.source_identifiers(raw, constraint=True)
            key = contracts.bind_source(index, {"source_id": sid, **ids})
            if key != sid:
                raise ValueError("Ambiguous legacy public article identity")
            pending.update(ids.items())
    return index


def check_registration(study, records):
    """Apply the study's own identity vetoes before writing. Never import an old review or alias."""
    from .workflow import source_registry
    fields = ("source_id", "aliases", "doi", "pmid", "pmcid", "doi_or_pmid")
    proposed = [{k: row[k] for k in fields if k in row} for row in records]
    source_registry(isolation.require_study(study), initial=proposed)


def _catalog_ids(index, sid):
    return {k: index["bound:" + k, sid] for k in ("doi", "pmid", "pmcid") if ("bound:" + k, sid) in index}


def _register_batch(library, records, scope, *, original=None):
    identities = [_public_ids(r) for r in records]
    if scope is not None:
        check_registration(scope, records)
    if not identities:
        return []
    _bounded(library, library)
    with closing(_catalog(library)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        # Older catalogs did not index PMCID aliases. Match on their stored identifiers
        # without copying any study metadata or rewriting the historical aliases.
        public_index = _public_index(conn, identities)
        if scope is not None and public_index:
            # A match on one identifier may imply another from a shared article.
            # Validate that implication without importing other studies' local names or decisions.
            additions = []
            for row, ids in zip(records, identities, strict=True):
                for sid in {public_index[pair] for pair in ids.items() if pair in public_index}:
                    known = _catalog_ids(public_index, sid)
                    if known.keys() - ids.keys():
                        additions.append({"source_id": row["source_id"], **known})
            if additions:
                check_registration(scope, [*records, *additions])
        keys = [_store_source(conn, row, ids, scope, public_index) for row, ids in zip(records, identities, strict=True)]
        if original:
            key, = keys
            conn.execute("CREATE TABLE IF NOT EXISTS originals (digest TEXT PRIMARY KEY, source_id TEXT NOT NULL)")
            old = conn.execute("SELECT source_id FROM originals WHERE digest=?", (original,)).fetchone()
            if old and old[0] != key:
                raise ValueError("This public original is already associated with another article")
            conn.execute("INSERT OR IGNORE INTO originals VALUES (?,?)", (original, key))
        return [(sid, _catalog_ids(public_index, sid)) for sid in keys]


def register_public(library, record, scope=None):
    """Use the same identity and transaction checks as a batch of public metadata."""
    return _register_batch(library, [record], scope)[0][0]


def link_public_sources(study: Path):
    """Share published metadata while retaining study-specific IDs and review files."""
    study = isolation.require_study(study)
    project = project_root(study)
    library = _bounded(project, project / "library")
    registry = _bounded(study, study / "literature/library_links.json")
    previous = core.json_read(registry) if registry.exists() else None
    groups, identities = source_groups(study, for_linking=True)
    eligible = []
    skipped: list[str] = []
    for rows in groups.values():
        article = _article(rows)
        if article.get("doi") or article.get("pmid"):
            eligible.append(article)
        else:
            skipped.extend(row["source_id"] for row in rows)
    registered = _register_batch(library, eligible, study)
    local_names: dict[str, set[str]] = {}
    for (kind, name), key in identities.items():
        if kind == "source_id":
            local_names.setdefault(key, set()).add(name)
    links = {}
    for record, (sid, known) in zip(eligible, registered, strict=True):
        for row in groups[record["source_id"]]:
            source = row["source_id"]
            names = {k: identities.get(("bound:" + k, record["source_id"]), "") for k in ("doi", "pmid", "pmcid")}
            names.update(known)
            prior = local_names[record["source_id"]] - {source}
            links[source] = {"source_id": source, "library_source_id": sid, "aliases": sorted(prior), **names}
    value = {"schema_version": 1, "links": [links[k] for k in sorted(links)], "unshared_source_ids": sorted(set(skipped))}
    if previous:
        # A temporarily empty retrieval must not erase identifiers needed to veto a stale claim.
        retired = {r["source_id"]: {"source_id": r["source_id"], "aliases": r.get("aliases", []), **contracts.source_identifiers(r)}
                   for r in previous.get("retained_identities", []) + previous["links"] if r["source_id"] not in links}
        if retired:
            value["retained_identities"] = [retired[k] for k in sorted(retired)]
    if previous != value:
        _write(registry, value)
    return {"status": "linked", "sources": len({x["library_source_id"] for x in links.values()}),
            "aliases": len(links), "skipped": value["unshared_source_ids"], "registry": str(registry),
            "review_state_shared": False}


def parse_document(file, project):
    config = project / "config/tool_runtime.json"
    if not config.exists():
        raise RuntimeError("Bundled document runtime is not configured; run doctor --all")
    python = Path(json.loads(config.read_text(encoding="utf-8-sig"))["python"])
    if not python.is_file():
        raise RuntimeError("Configured bundled Python is missing")
    proc = subprocess.run([str(python), str(Path(__file__).resolve()), "--parse", str(file)],
                          capture_output=True, text=True, encoding="utf-8", timeout=180,
                          env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
    if proc.returncode:
        raise RuntimeError("Document parser failed: " + proc.stderr[-2000:])
    return json.loads(proc.stdout)


def _check_original(item, record):
    """An attachment's bytes and the work they were registered against are separate facts."""
    if item.get("original_sha256") != item.get("document_id") or item.get("visibility") not in {"public", "study"}:
        raise ValueError("Invalid source document binding")
    earlier = _attachment_ids(item)
    if not earlier:
        return  # Legacy attachments are available only as unattributed local material.
    now = contracts.source_identifiers(record)
    if not earlier.keys() & now.keys() or any(earlier[k] != now[k] for k in earlier.keys() & now.keys()):
        raise ValueError("Attachment source identity changed. Check the original and its registration")


def import_document(study: Path, file: Path, source: str, visibility="study"):
    study = isolation.require_study(study)
    supplied = Path(file).absolute()
    file = supplied.resolve(strict=True)
    if visibility not in {"study", "public"}:
        raise ValueError("visibility must be study or public")
    if file.suffix.lower() not in {".pdf", ".docx"}:
        raise ValueError("Only explicit PDF and DOCX imports are supported")
    # A registered attachment is no justification to ingest participant data.
    raw_paths = (supplied, file)
    if any(path.is_relative_to(study / "data") or {"data", "raw"}.issubset({part.lower() for part in path.parts}) for path in raw_paths):
        raise ValueError("Participant data cannot be registered as evidence documents")
    project = project_root(study)
    isolation.check_io(project, study, supplied)
    file = _bounded(supplied.parent, supplied)
    if visibility == "public" and file.is_relative_to(project / "workflow"):
        raise ValueError("Local work products cannot enter the public library")
    if file.is_relative_to(study):
        parts = isolation.normalized_parts(file.relative_to(study).parts)
        # Only the study's literature area is a source of public material.
        if ((visibility == "public" and parts[0] != "literature")
                or parts[0] in {"manuscript", "manuscripts", "review", "reviews", "workflow", "protocol", "runs", "results", "data"}
                or parts[:2] == ("literature", "documents")):
            raise ValueError("Private study material cannot be imported as literature")
    if file.stat().st_size > MAX_DOCUMENT_BYTES:
        raise ValueError("Document exceeds 128 MiB")
    content = file.read_bytes()
    if file.suffix.lower() == ".pdf" and not content.startswith(b"%PDF-"):
        raise ValueError("PDF download is not a PDF file")
    if file.suffix.lower() == ".docx" and not content.startswith(b"PK"):
        raise ValueError("DOCX file is not an Office ZIP document")
    record = resolve_source(study, source)
    if visibility == "study":
        check_registration(study, [record])
    digest = sha(content)
    associations = _bounded(study, study / "literature/attachments.json")
    values: dict[str, Any] = core.json_read(associations) if associations.exists() else {"schema_version": 1, "documents": []}
    if values.get("schema_version") != 1 or not isinstance(values.get("documents"), list):
        raise ValueError("Unsupported attachment registry")
    existing = None
    for item in values["documents"]:
        if digest in (item["document_id"], item["original_sha256"]):
            _check_original(item, record)
            if item["visibility"] != visibility:
                raise ValueError("Existing document binding conflicts with the requested visibility")
            if item["source_id"] not in {record["source_id"], *record.get("aliases", [])}:
                raise ValueError("Original already registered to a different study source")
            existing = item
    library = _bounded(project, project / "library") if visibility == "public" else None
    resource_root = project / "library" if visibility == "public" else study / "literature/documents"
    _bounded(project if visibility == "public" else study, resource_root)
    folder = _bounded(resource_root, resource_root / "objects" / digest)
    original = _bounded(folder, folder / ("original" + file.suffix.lower()))
    parsed_path = _bounded(folder, folder / "parse.json")
    library_id, known = _register_batch(library, [record], study, original=digest)[0] if library else (None, {})
    _immutable(original, content)
    if parsed_path.exists():
        parsed = core.json_read(parsed_path)
        if parsed.get("original_sha256") != digest:
            raise ValueError("Cached document parse has a conflicting original hash")
    else:
        parsed = {**parse_document(original, project), "original_sha256": digest, "parser_schema": 1}
        if parsed.get("status") not in {"parsed", "partial", "needs_ocr", "encrypted"} or not isinstance(parsed.get("segments"), list):
            raise RuntimeError("Document parser returned an invalid extraction record")
        _immutable(parsed_path, json.dumps(parsed, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    binding = {"document_id": digest, "source_id": record["source_id"], "library_source_id": library_id,
               "aliases": record.get("aliases", []),
               "source_identity": contracts.usable_identifiers(contracts.source_identifiers(record)),
               "visibility": visibility, "format": file.suffix.lower()[1:], "original_sha256": digest,
               "parse_sha256": sha(parsed_path.read_bytes()), "parse_status": parsed["status"],
               "original_filename": file.name, "imported_at": datetime.now(timezone.utc).isoformat()}
    if existing:
        if any(existing.get(k) != binding.get(k) for k in ("visibility", "original_sha256", "parse_sha256", "library_source_id")):
            raise ValueError("Existing document binding conflicts; preserve it and use an explicit new source")
        binding = existing
    else:
        values["documents"].append(binding)
    ids = _attachment_ids(binding)
    earlier = binding.get("catalog_identity", {})
    observed = {**earlier, **known}
    added = bool(ids and ids.items() < observed.items() and earlier != observed)
    if added:
        binding["catalog_identity"] = observed
    if not existing or added:
        _write(associations, values)
    return {"status": parsed["status"], "binding": binding, "original": str(original), "parse": str(parsed_path),
            "segments": len(parsed["segments"]), "gaps": parsed.get("gaps", []), "fulltext_read": False,
            "note": "Import and extraction do not establish full-text reading or claim support."}


def attachment_snapshot(study):
    """Return searchable bytes for all attachments, usable bindings only for identified works."""
    study = isolation.require_study(study)
    data, hashes, errors, bindings = {}, {}, [], []
    try:
        associations = _bounded(study, study / "literature/attachments.json")
        if not associations.exists():
            return {}, {}, [], []
        raw = associations.read_bytes()
        data["literature/attachments.json"] = raw
        hashes["literature/attachments.json"] = sha(raw)
        value = core.strict_json(raw)
        if value.get("schema_version") != 1 or not isinstance(value.get("documents"), list):
            raise ValueError("Unsupported attachment registry")
        groups, identities = source_groups(study)
        seen = set()
        for item in value["documents"]:
            digest, kind = item.get("document_id", ""), item.get("format")
            if len(digest) != 64 or any(x not in "0123456789abcdef" for x in digest) or kind not in {"pdf", "docx"}:
                raise ValueError("Invalid attachment identity")
            key = identities.get(("source_id", item["source_id"]))
            if item.get("source_identity") and (key is None or digest in seen):
                raise ValueError("Attachment source no longer registered or ambiguously bound")
            _check_original(item, _article(groups[key]) if key else {})
            seen.add(digest)
            base = project_root(study) / "library" if item.get("visibility") == "public" else study / "literature/documents"
            _bounded(project_root(study) if item.get("visibility") == "public" else study, base)
            folder = _bounded(base, base / "objects" / digest)
            for name, expected in (("original." + kind, item["original_sha256"]), ("parse.json", item["parse_sha256"])):
                path = _bounded(base, folder / name)
                content = path.read_bytes()
                if sha(content) != expected:
                    raise ValueError("Attachment SHA-256 conflict: " + name)
                key = ("PUBLIC:" if item.get("visibility") == "public" else "ATTACHMENT:") + digest + "/" + name
                hashes[key] = sha(content)
                if name == "parse.json":
                    if core.strict_json(content).get("original_sha256") != digest:
                        raise ValueError("Cached parse does not match the original document")
                    data[key] = content
            if item.get("source_identity"):
                bindings.append(item)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        errors.append({"path": "literature/attachments.json", "error": str(exc)})
        hashes["literature/attachments.json:error"] = "unreadable"
    return data, hashes, errors, bindings


def _parse_worker(file):
    from importlib.metadata import version
    segments, gaps = [], []
    if file.suffix == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(file)
        if reader.is_encrypted:
            return {"status": "encrypted", "segments": [], "gaps": [{"reason": "encrypted_document"}],
                    "parser": "pypdf", "parser_version": version("pypdf"), "runtime_python": sys.version,
                    "parser_code_sha256": sha(Path(__file__).read_bytes())}
        for number, page in enumerate(reader.pages, 1):
            try:
                text = page.extract_text() or ""
                if text.strip():
                    segments.append({"text": text, "location": f"PDF page {number}", "page": number, "section": ""})
                else:
                    gaps.append({"page": number, "reason": "needs_ocr_or_empty_page"})
            except Exception as exc:
                gaps.append({"page": number, "reason": "extraction_failed", "error": str(exc)})
        total = len(reader.pages)
    else:
        from docx import Document
        from docx.oxml.ns import qn
        from docx.table import Table
        from docx.text.paragraph import Paragraph
        doc, paragraph, table, heading = Document(file), 0, 0, ""
        for element in doc.element.body.iterchildren():
            if element.tag == qn("w:p"):
                paragraph += 1
                obj = Paragraph(element, doc)
                if obj.style and obj.style.name.startswith("Heading"):
                    heading = obj.text
                if obj.text.strip():
                    segments.append({"text": obj.text, "location": f"Word paragraph {paragraph}",
                                     "paragraph_number": paragraph, "section": heading, "style": obj.style.name})
                if element.xpath(".//w:txbxContent"):
                    gaps.append({"paragraph": paragraph, "reason": "text_box_not_extracted"})
            elif element.tag == qn("w:tbl"):
                table += 1
                obj = Table(element, doc)
                for rowno, row in enumerate(obj.rows, 1):
                    seen = set()
                    for colno, cell in enumerate(row.cells, 1):
                        if cell._tc in seen:
                            continue
                        seen.add(cell._tc)
                        if cell.text.strip():
                            segments.append({"text": cell.text, "location": f"Word table {table}, row {rowno}, cell {colno}",
                                             "table_number": table, "row_number": rowno, "cell_number": colno, "section": heading})
        total = paragraph + table
    return {"status": "partial" if segments and gaps else "parsed" if segments else "needs_ocr",
            "segments": segments, "gaps": gaps, "units": total, "parser": "pypdf" if file.suffix == ".pdf" else "python-docx",
            "parser_version": version("pypdf" if file.suffix == ".pdf" else "python-docx"), "runtime_python": sys.version,
            "parser_code_sha256": sha(Path(__file__).read_bytes())}


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "--parse":
        raise SystemExit("Use --parse FILE")
    print(json.dumps(_parse_worker(Path(sys.argv[2])), ensure_ascii=False))
