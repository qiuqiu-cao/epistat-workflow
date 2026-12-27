"""Independent local fixtures for provenance, citation and review-state checks."""

import contextlib
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

import pytest

from epistat.claim_check import check_claim, main


class ClaimCheckTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "source.json"
        self.review = Path(temp.name) / "review.json"
        self.claim = "成人随访六个月。"
        self.text = "We followed adults in Town A for six months."
        self.record = {
            "source_id": "TEST-A", "title": "Local fixture", "url": "https://example.org/fixture",
            "access": "full_text", "passages": [
                {"location": "Methods p1", "text": self.text},
                {"location": "Results p1", "text": "Twelve adults completed follow-up."},
            ],
        }
        self.write(self.source, self.record)
        self.packet = check_claim(self.source, self.claim)

    @staticmethod
    def write(path, obj):
        path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")

    def decision(self, **updates):
        review = dict(self.packet["review_template"])
        review.update(
            verdict="supported", population="Adults in Town A", time="Six months",
            reason="The authors specify the participants and follow-up.",
            citations=[{"location": "Methods p1", "quote": self.text}], rewrite=self.claim,
        )
        review.update(updates)
        self.write(self.review, review)
        return check_claim(self.source, self.claim, self.review)

    def test_pending_packet_exact_bindings_and_passages(self):
        self.assertEqual(self.packet["status"], "awaiting_review")
        self.assertIsNone(self.packet["verdict"])
        for verdict in ("supported", "partial", "contradicted", "insufficient"):
            self.assertIn(verdict, self.packet["review_instructions"])
        self.assertEqual(self.packet["claim_sha256"], hashlib.sha256(self.claim.encode()).hexdigest())
        self.assertEqual(self.packet["source_sha256"], hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.assertEqual(self.packet["passages"], self.record["passages"])

    def test_four_reviewer_verdicts(self):
        for claim, verdict, reason in [
            (self.claim, "supported", "Both age group and duration match."),
            ("Adults and children were followed for six months.", "partial", "Adults and duration match. Children are unreported."),
            ("The stated adult follow-up lasted three years.", "contradicted", "The stated period was six months."),
            ("The intervention lowered blood pressure.", "insufficient", "The passages give no blood-pressure outcome."),
        ]:
            with self.subTest(verdict=verdict):
                self.claim = claim
                self.packet = check_claim(self.source, claim)
                result = self.decision(verdict=verdict, reason=reason)
                self.assertEqual((result["status"], result["verdict"]), ("reviewed", verdict))
                self.assertEqual(result["citation_status"], "verbatim_verified")
                self.assertEqual(result["reason"], reason)

    def test_insufficient_without_quote_requires_a_scope_and_reason(self):
        outcome = self.decision(verdict="insufficient", citations=[], reason="Time of onset is unreported.", rewrite="")
        self.assertEqual(outcome["citation_status"], "no_quotation_supplied")
        self.assertEqual(outcome["citations"], [])
        for field in ("population", "time", "reason"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.decision(verdict="insufficient", citations=[], **{field: "  "})
        for verdict in ("supported", "partial", "contradicted"):
            with self.subTest(verdict=verdict), self.assertRaisesRegex(ValueError, "exact quotation"):
                self.decision(verdict=verdict, citations=[])

    def test_rejects_wrong_location_fabrication_and_whitespace_changes(self):
        for location, quote in [
            ("p999", self.text), ("Results p1", self.text), ("Methods p1", "sixty months"),
            ("Methods p1", "six  months"), ("Methods p1", "SIX MONTHS"), ("Methods p1", ""),
        ]:
            with self.subTest(location=location, quote=quote), self.assertRaises(ValueError):
                self.decision(citations=[{"location": location, "quote": quote}])

    def test_rejects_changed_claim_and_reformatted_source(self):
        self.decision()
        with self.assertRaisesRegex(ValueError, "claim_sha256"):
            check_claim(self.source, self.claim + " ", self.review)
        self.source.write_bytes(self.source.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "source_sha256"):
            check_claim(self.source, self.claim, self.review)

    def test_duplicate_locations_and_citations(self):
        citation = {"location": "Methods p1", "quote": self.text}
        with self.assertRaisesRegex(ValueError, "Duplicate citation"):
            self.decision(citations=[citation, citation])
        self.record["passages"].append({"location": "Methods p1", "text": "Another passage"})
        self.write(self.source, self.record)
        with self.assertRaisesRegex(ValueError, "Duplicate passage location"):
            check_claim(self.source, self.claim)

    def test_review_types_and_unknown_verdict(self):
        for field, value in [
            ("verdict", "possibly"), ("verdict", []), ("citations", {}),
            ("citations", [4]), ("population", 1), ("time", []), ("rewrite", None),
        ]:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                self.decision(**{field: value})

    def test_abstract_and_metadata_access(self):
        self.record["access"] = "abstract_only"
        self.write(self.source, self.record)
        self.packet = check_claim(self.source, self.claim)
        reviewed = self.decision()
        self.assertIn("abstract", reviewed["access_note"])
        self.assertEqual(reviewed["verdict"], "supported")
        self.record["access"] = "metadata"
        self.write(self.source, self.record)
        self.packet = check_claim(self.source, self.claim)
        for verdict in ("supported", "partial", "contradicted"):
            with self.subTest(verdict=verdict), self.assertRaisesRegex(ValueError, "Metadata"):
                self.decision(verdict=verdict)
        self.record["passages"] = []
        self.write(self.source, self.record)
        self.packet = check_claim(self.source, self.claim)
        self.assertEqual(self.decision(verdict="insufficient", citations=[])["verdict"], "insufficient")

    def test_parse_pubmed_record_limits_binding_to_actual_text(self):
        record = {key: self.record[key] for key in ("source_id", "title", "url")}
        record.update(abstract="First paragraph.\nSecond paragraph.", fulltext_available=True, fulltext_read=True,
                      fulltext_file="fulltext/fixture.xml", claim_supported=True)
        self.write(self.source, record)
        packet = check_claim(self.source, self.claim)
        self.assertEqual(packet["access"], "abstract_only")
        self.assertIsNone(packet["verdict"])
        self.assertEqual(packet["passages"], [
            {"location": "abstract.p1", "text": "First paragraph."},
            {"location": "abstract.p2", "text": "Second paragraph."},
        ])
        record["abstract"] = ""
        self.write(self.source, record)
        self.assertEqual(check_claim(self.source, self.claim)["access"], "metadata")

    def test_cli_emits_json_and_fails_closed(self):
        args = ["--source", str(self.source), "--claim", self.claim]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(args), 0)
        self.assertEqual(json.loads(output.getvalue()), self.packet)
        self.write(self.review, {"verdict": "supported"})
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            main(args + ["--review", str(self.review)])
        self.assertEqual(error.exception.code, 2)



@pytest.mark.parametrize("path,identity,notice", [
    ("records.json", {}, {"source_id": "tag"}),
    ("publication_alerts.json", {}, {"source_id": "vendor", "aliases": ["tag"]}),
    ("publication_alerts.json", {"pmid": "707"}, {"source_id": "vendor", "pmid": 707}),
    ("records.json", {"doi_or_pmid": "PMID: 707"}, {"source_id": "vendor", "pmid": "707"}),
    ("records.json", {"doi_or_pmid": "https://pubmed.ncbi.nlm.nih.gov/707/"}, {"source_id": "PMID707"}),
    ("publication_alerts.json", {"doi_or_pmid": "707"}, {"source_id": "vendor", "aliases": ["PMID707"]}),
    ("publication_alerts.json", {"doi": "10.1234/map"}, {"source_id": "DOI:10.1234/MAP"}),
    ("records.json", {"aliases": ["DOI:10.1234/MAP"]}, {"source_id": "vendor", "doi": "10.1234/map"}),
    ("combined_records.json", {"doi": "10.1234/map"}, {"source_id": "vendor", "doi": "https://doi.org/10.1234/MAP"}),
    ("publication_alerts.json", {"pmid": "707"}, {"source_id": "vendor", "doi_or_pmid": "707"}),
    ("records.json", {"doi_or_pmid": "doi:10.1234/Map"}, {"source_id": "vendor", "doi": "10.1234/map"}),
    ("review_matrix.csv", {"pmid": "707"}, {"source_id": "vendor", "pmid": "707"}),
])
def test_new_local_alert_vetoes_old_support(tmp_path, monkeypatch, path, identity, notice):
    import csv
    from epistat import autopilot, core

    monkeypatch.setattr(core, "ROOT", tmp_path)
    folder = tmp_path / "studies" / "maps" / "literature"
    folder.mkdir(parents=True)
    source, review = folder / "map.json", folder / "verdict.json"
    claim = "The gate opens west."
    record = dict(source_id="tag", title="Fixture", url="local", access="full_text",
                  passages=[dict(location="key", text=claim)], metadata_verified=True,
                  fulltext_read=True, fulltext_fetched=True, doi_or_pmid="synthetic")
    core.json_write(source, {**record, **identity})
    doc = check_claim(source, claim)["review_template"]
    doc.update(context="independent", reviewer="test_fixture", verdict="supported", time="winter",
               population="gates", reason="fixture", citations=[dict(location="key", quote=claim)])
    core.json_write(review, doc)
    initial = source.read_bytes(), review.read_bytes()
    item = dict(source_path=source, review_path=review, claim=claim)
    alert = "RetractionIn 17"
    core.json_write(tmp_path/"studies/elsewhere/literature/records.json",
                    [dict(source_id="tag", publication_alerts=[alert])])
    assert autopilot._verify_inline_claims([item])["status"] == "supported"
    if path.endswith(".csv"):
        row = dict(notice, publication_alerts=alert)
        with (folder / path).open("w", newline="", encoding="utf8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(row))
            writer.writeheader()
            writer.writerow(row)
    else:
        core.json_write(folder / path, [dict(notice, publication_alerts=[alert])])
    assert check_claim(source, claim)["publication_alerts"] == [alert]
    with pytest.raises(ValueError, match="publication alerts"):
        autopilot._verify_inline_claims([item])
    with contextlib.redirect_stderr(io.StringIO()), pytest.raises(SystemExit, match="2"):
        main(["--source",str(source),"--claim",claim,"--review",str(review)])
    assert initial == (source.read_bytes(), review.read_bytes())
    core.json_write(review, dict(doc, verdict="insufficient", citations=[]))
    assert check_claim(source, claim, review)["verdict"] == "insufficient"


def test_legacy_excerpt_keeps_its_notice_and_can_be_contradicted(tmp_path, monkeypatch):
    from epistat import core

    monkeypatch.setattr(core, "ROOT", tmp_path)
    verdict = tmp_path / "verdict.json"
    text = "The gate opens west."
    for folder in (tmp_path, tmp_path / "studies" / "maps"):
        source = folder / "paper.json"
        core.json_write(source, dict(source_id="tag", title="Fixture", url="local", abstract=text,
                                     doi_or_pmid="旧标签", publication_alerts=["RetractionIn 7"]))
        original = source.read_bytes()
        packet = check_claim(source, text)
        assert packet["publication_alerts"] == ["RetractionIn 7"]
        for decision in ("insufficient", "contradicted", "supported"):
            form = dict(packet["review_template"], population="gates", time="test", reason="fixture",
                        verdict=decision, citations=[dict(location="abstract.p1", quote=text)])
            core.json_write(verdict, form)
            if decision == "supported":
                with pytest.raises(ValueError, match="publication alerts"):
                    check_claim(source, text, verdict)
            else:
                assert check_claim(source, text, verdict)["verdict"] == decision
        assert source.read_bytes() == original


def test_claim_checks_the_only_number_before_matching_a_notice(tmp_path, monkeypatch):
    from epistat import core

    monkeypatch.setattr(core, "ROOT", tmp_path)
    work = tmp_path / "studies" / "maps"
    source = work / "excerpt.json"
    base = dict(source_id="gate", title="Test", url="local", abstract="West.")
    lit = work / "literature"
    core.json_write(lit / "publication_alerts.json", [dict(source_id="old", pmid=707, publication_alerts=["Correction"])])
    for field in ("pmid", "doi_or_pmid"):
        core.json_write(source, dict(base, **{field: "707.0"}))
        with pytest.raises(ValueError, match="bibliographic"):
            check_claim(source, "West.")
        core.json_write(source, dict(base, doi_or_pmid="old label"))
        path = lit / "combined_records.json"
        for number in ("707.0", "707", "808"):
            core.json_write(path, [dict(source_id="map", aliases=["gate"], **{field: number})])
            if number == "707.0":
                with pytest.raises(ValueError, match="bibliographic"):
                    check_claim(source, "West.")
            else:
                assert bool(check_claim(source, "West.")["publication_alerts"]) == (number == "707")
        path.unlink()
    assert check_claim(source, "West.")["publication_alerts"] == []
    unscoped = tmp_path / "elsewhere.json"
    core.json_write(unscoped, dict(base, doi_or_pmid="707.0"))
    with pytest.raises(ValueError, match="bibliographic"):
        check_claim(unscoped, "West.")


def test_all_claim_identifiers_survive_sparse_rows_and_reviews(tmp_path):
    from epistat import contracts, core, workflow

    seed = dict(source_id="catalog", doi_or_pmid="707")
    supplement = dict(source_id="catalog", doi_or_pmid="10.1234/map")
    lit = tmp_path / "literature"
    core.json_write(lit / "combined_records.json", [supplement])
    core.json_write(lit / "records.json", [dict(source_id="catalog", pmid="808")])
    with pytest.raises(ValueError, match="Conflicting PMID"):
        workflow.source_registry(tmp_path, [seed])
    core.json_write(lit / "records.json", [])
    (lit / "review_matrix.csv").write_text(
        "source_id,doi,pmid\nA,10.1234/map,707\nB,10.1234/map,808\n", encoding="utf8")
    with pytest.raises(ValueError, match="Conflicting PMID"):
        workflow.source_registry(tmp_path)
    index = {}
    contracts.bind_source(index, seed)
    assert contracts.bind_source(index, {"source_id": "707"}) == "707"
    saved = index.copy()
    with pytest.raises(ValueError, match="Conflicting PMID"):
        contracts.bind_source(index, dict(source_id="candidate", aliases=["catalog"], pmid="808"))
    assert index == saved


def test_resume_with_external_snapshot_uses_its_work_directory(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from epistat import autopilot, core
    from epistat.branch_explorer import BranchSpec

    monkeypatch.setattr(core, "ROOT", tmp_path)
    study = tmp_path / "studies" / "maps"
    work = study / "analysis"
    src, review = tmp_path / "public.json", tmp_path / "verdict.json"
    core.json_write(src, dict(source_id="tag", title="map", url="local", abstract="west"))
    doc = check_claim(src, "gate")["review_template"]
    core.json_write(review, dict(doc, verdict="supported", citations=[dict(location="abstract.p1", quote="west")],
                                 population="maps", time="now", reason="test"))
    item = dict(claim="gate", source_path=str(src), review_path=str(review))
    stages = list(autopilot.STAGES[:4])
    outputs = {s: {} for s in stages}
    outputs[stages[2]] = autopilot._verify_inline_claims([item])
    outputs[stages[3]] = {"stopped_reason": "rejected"}
    saved = dict(schema_version=1, completed_stages=stages, stage_outputs=outputs,
                 status="abandoned_at_review", study_id=study.name)
    for name in ("checkpoint.json", "autopilot_manifest.json"):
        core.json_write(work/name, saved)
    runner = SimpleNamespace(config=SimpleNamespace(allow_network=False))
    branch = BranchSpec("map", "primary", "mock", "unused", scale="difference")
    cfg = autopilot.AutopilotConfig(study.name, "mock", {}, study/"map.csv", [branch], claims_to_verify=[item])
    cfg.data_csv.write_text("gate\nwest\n", encoding="utf8")

    # The output directory conveys ownership but must not itself become a read-only input.
    pending = study / "new"
    with autopilot.isolation.research_command(tmp_path, generic=True):
        autopilot._verify_inline_claims([item], scope=pending)
        pending.mkdir()

    def resume():
        return autopilot.run_autopilot(cfg, work, author_runner=runner, reviewer_runner=runner, resume=True)

    assert resume() == saved
    core.json_write(study/"literature/publication_alerts.json", [dict(source_id="tag", publication_alerts=["Correction"])])
    assert check_claim(src, "gate", review)["verdict"] == "supported"
    with pytest.raises(ValueError, match="publication alerts"):
        resume()
    cfg.claims_to_verify.clear()
    with pytest.raises(ValueError, match="Claim inputs"):
        resume()
    assert core.json_read(work/"checkpoint.json") == saved


if __name__ == "__main__":
    unittest.main()
