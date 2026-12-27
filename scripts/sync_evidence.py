"""Rebuild the bibliography, retaining curated sources outside PubMed."""
from __future__ import annotations
import argparse
import csv
from epistat import core, isolation
from epistat.contracts import bind_source, check_source_identity, merge_source
from epistat.literature import exports


def combine(study):
    """Keep distinct aliases for review. Reject conflicting identifiers before any output."""
    folder = study / "literature"
    primary, supplement = folder / "records.json", study / "protocol/evidence_sources.json"
    for path in (primary, supplement, folder / "combined_records.json", folder / "claim_support.csv",
                 folder / "references.ris", folder / "references.bib"):
        if path.resolve() != path or (path.is_file() and path.stat().st_nlink != 1):
            raise ValueError("Redirected or ambiguous bibliography path")
    isolation.check_io(core.ROOT, study, primary, supplement)
    records = core.json_read(primary)
    if supplement.exists():
        records += core.json_read(supplement)
    unique, identities = {}, {}
    for record in records:
        key = record["source_id"]
        canonical = bind_source(identities, record)
        if canonical in unique:
            old = unique[canonical]
            check_source_identity(old, record)
            if old["title"].strip().casefold() != record["title"].strip().casefold():
                raise ValueError("One identifier has conflicting titles")
            # Keep the original reading state. An alias may add an identifier or alert, never a verdict.
            combined = merge_source(old, {k: record[k] for k in ("doi", "pmid", "pmcid") if record.get(k)} | {
                "publication_alerts": record.get("publication_alerts", [])})
            combined["aliases"] = sorted((set(old.get("aliases", [])) | {key, *record.get("aliases", [])}) - {canonical})
            unique[canonical] = combined
        else:
            unique[canonical] = record
    combined = list(unique.values())
    core.json_write(folder / "combined_records.json", combined)
    exports(folder, combined)
    # This file can contain human decisions. Never recreate it from metadata after initialization.
    claims = folder / "claim_support.csv"
    if not claims.exists():
        fields = ["source_id", "claim", "supported", "location", "scope"]
        with claims.open("x", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=fields)
            writer.writeheader()
            for row in records:
                for claim in row.get("local_claims", []):
                    writer.writerow({"source_id": row["source_id"], **{k: claim.get(k, "") for k in fields[1:]}})
    print(f"Combined bibliography: {len(combined)} sources; retained local claim ledger; {folder}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study")
    args = parser.parse_args()
    with isolation.research_command(core.ROOT, generic=True):
        combine(core.study_path(args.study))


if __name__ == "__main__":
    main()
