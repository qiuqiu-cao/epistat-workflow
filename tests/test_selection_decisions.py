"""Purely constructed branch checks. None of these cases are empirical evidence."""
from copy import deepcopy
from fractions import Fraction
from itertools import product
import json
import sys

import pytest

from epistat import cli, core
from test_empirical_path import candidate, decide


@pytest.mark.parametrize("change", [
    {"doi": "https://doi.org/10.1234/Example.1"},
    {"pmid": "000314159"},
    {"url": "https://EXAMPLE.org/source#results"},
    {"title": "Ａ First    Source!"},
])
def test_new_pdf_bytes_or_identifier_alias_does_not_resolve_dispute(change):
    c, cycle, r = candidate()
    cycle["evidence"][0].update(doi="10.1234/example.1", pmid="314159",
                                url="https://example.org/source", title="A first source")
    prior = deepcopy(cycle)
    prior["candidates"][0]["decision"] = "hold"
    r["judgments"]["one"].update(reopen_condition="new cohort evidence", reopen_basis="new population",
                                  reopen_evidence_id="second")
    c["evidence_ids"].append("second")
    cycle["evidence"].append(dict(id="second", lane="peer_reviewed", metadata_status="VERIFIED",
                                  reading_scope="fulltext", sha256="e"*64, source_location="methods", **change))
    assert decide(cycle, r, prior)["actions"]["one"] == "hold"


def test_novelty_cannot_ignore_a_high_overlap_source():
    c, cycle, r = candidate()
    cycle["evidence"].append(dict(cycle["evidence"][0], id="other", reading_scope="abstract", sha256="b"*64))
    c["prior_art_collisions"].append(dict(evidence_id="other", collision_severity="high"))
    assert decide(cycle, r)["actions"]["one"] == "check_primary_sources"
    cycle["evidence"][1]["reading_scope"] = "scoped_fulltext"
    c["evidence_ids"].append("other")
    assert decide(cycle, r)["eligible"] == ["one"]


def test_terminal_exploration_and_live_objections():
    c, cycle, r = candidate()
    c["decision"] = "reject"
    assert decide(cycle, r)["next_step"] == "report_no_selection"
    cycle["exploration"].update(can_change_choice=True, next_evidence="different mechanism",
                                change_if_found="reconsider relevance")
    assert decide(cycle, r)["next_step"] == "check_decisive_evidence"
    cycle["exploration"].update(can_change_choice=False, used=1, limit=2)
    assert decide(cycle, r)["next_step"] == "report_no_selection"
    c["decision"] = "shortlist"
    r["judgments"]["one"]["unresolved"] = ["same sample"]
    assert decide(cycle, r)["next_step"] == "report_no_selection"
    assert decide(cycle, r)["actions"]["one"] == "hold"


def test_live_frontier_must_not_publish_an_eligible_choice():
    c, cycle, r = candidate()
    cycle["exploration"].update(can_change_choice=True, next_evidence="different mechanism",
                                change_if_found="reconsider relevance")
    assert decide(cycle, r)["eligible"] == []
    cycle["exploration"].update(can_change_choice=False, used=3, limit=1)
    assert decide(cycle, r)["eligible"] == []


def test_distinct_predictions_and_actions_survive_typography():
    c, cycle, r = candidate()
    v = c["contribution"]
    v.update(prediction="Risk rises.", counterprediction=" ＲＩＳＫ   rises！")
    assert decide(cycle, r)["actions"]["one"] == "clarify_decision"
    v.update(prediction="Risk < 0.1", counterprediction="Risk > 0.1")
    assert decide(cycle, r)["eligible"] == ["one"]
    v.update(if_supported="Review.", if_near_zero="REVIEW!", if_uncertain="Review", if_opposite="review")
    assert decide(cycle, r)["actions"]["one"] == "clarify_decision"


def group(name, values):
    events, other, unknown = values
    return dict(name=name, total=sum(values), events=events, other=other, unknown=unknown)


def example():
    return dict(left=group("A", (1, 1, 1)), right=group("B", (1, 2, 1)), unit="counts", disjoint=True,
                source="synthetic boundary check", outcome="binary response", threshold="0",
                threshold_basis="sign only")


def test_bounds_all_small_tables_and_one_group_resolutions():
    from epistat.identification import probe
    rows = [row for row in product(range(4), repeat=3) if 0 < sum(row) <= 3]
    for a, b, t in product(rows, rows, ("-0.5", "0", "0.25", "1", "-1")):
        spec = dict(example(), left=group("A", a), right=group("B", b), threshold=t)
        result = probe(spec)
        table = {(x, y): Fraction(a[0]+x, sum(a)) - Fraction(b[0]+y, sum(b))
                 for x in range(a[2]+1) for y in range(b[2]+1)}
        assert Fraction(result["minimum"]["exact"]) == min(table.values())
        assert Fraction(result["maximum"]["exact"]) == max(table.values())
        tests = {k: v > Fraction(t) for k, v in table.items()}
        assert result["decision"] == ("above" if all(tests.values()) else
                                      "at_most" if not any(tests.values()) else "unresolved")
        checks = result["single_group_checks"]
        if result["decision"] != "unresolved":
            assert checks == []
            continue
        assert len(checks) == 2
        for i, row in enumerate(checks):
            for j in range(row["unknown_mass"]+1):
                possible = {v for k, v in tests.items() if k[i] == j}
                for kind, expected in (("above", {True}), ("at_most", {False})):
                    increasing = (i == 0) == (kind == "above")
                    bound = row[kind + ("_if_at_least" if increasing else "_if_at_most")]
                    implied = bound is not None and (j >= bound if increasing else j <= bound)
                    assert implied == (possible == expected)


@pytest.mark.parametrize("bad", [{"disjoint": False}, {"threshold": 0.1}, {"unit": "percent"},
                                 {"threshold": "2"}, {"source": "TBD"}, {"extra": "bad"}])
def test_missing_outcome_contract(bad):
    from epistat.identification import probe
    with pytest.raises(ValueError):
        probe(dict(example(), **bad))


def test_bounds_cli_reads_only_stdin(monkeypatch, capsys):
    from io import StringIO
    from epistat.identification import probe
    monkeypatch.setattr(sys, "argv", ["epistat", "bounds"])
    spec = example()
    monkeypatch.setattr(sys, "stdin", StringIO(json.dumps(spec)))
    cli.main()
    assert json.loads(capsys.readouterr().out) == probe(spec)
    assert probe(spec)["scientific_approval"] == "none"
    assert core.ROOT.is_dir()
    for bad in [dict(total=4), dict(events=True), dict(events=-1, total=1), dict(name=" b ")]:
        with pytest.raises(ValueError):
            probe(dict(spec, left=dict(spec["left"], **bad)))
    with pytest.raises(ValueError):
        probe(dict(spec, right=group("B", (0,0,0))))
    monkeypatch.setattr(sys, "stdin", StringIO('{"left":1,"left":2}'))
    with pytest.raises(SystemExit):
        cli.main()


def test_transitive_record_match_cannot_release_held_question():
    c, cycle, r = candidate()
    prior = deepcopy(cycle)
    prior["candidates"][0]["decision"] = "hold"
    r["judgments"]["one"].update(reopen_condition="independent cohort", reopen_basis="different source",
                                  reopen_evidence_id="pdf")
    doc = cycle["evidence"][0]
    cycle["evidence"].append(dict(doc, id="link", pmid="5432"))
    cycle["evidence"].append(dict(doc, id="pdf", sha256="c"*64, doi="", url="https://pubmed.ncbi.nlm.nih.gov/5432/"))
    c["evidence_ids"].extend(["link", "pdf"])
    assert decide(cycle, r, prior)["actions"]["one"] == "hold"
    cycle["evidence"][-1].update(url="https://example.org/different", doi="10.1234/independent")
    assert decide(cycle, r, prior)["eligible"] == ["one"]


@pytest.mark.parametrize("values", [
    dict(budget_exhausted="false"), dict(used=1), dict(limit=2), dict(limit=1, used=True),
    dict(used=-1, limit=2), dict(used=3, limit=3, budget_exhausted=False)])
def test_incoherent_frontier_requires_reconciliation(values):
    _, cycle, r = candidate()
    cycle["exploration"].update(values)
    assert decide(cycle, r)["next_step"] == "report_unresolved_budget"
    assert not decide(cycle, r)["eligible"]


def _reopen(old, new, links=()):
    c, cycle, r = candidate()
    cycle["evidence"][0].update(old)
    prior = deepcopy(cycle)
    prior["candidates"][0]["decision"] = "hold"
    r["judgments"]["one"].update(reopen_condition="new independent measurement", reopen_basis="cohort verified",
                                  reopen_evidence_id="new")
    doc = dict(cycle["evidence"][0], id="new", sha256="b"*64, doi="10.1234/different")
    if old.get("reading_snapshot", False) is None:
        doc.pop("reading_snapshot", None)
    doc.update(new)
    c["evidence_ids"].append("new")
    cycle["evidence"].extend([doc, *links])
    return decide(cycle, r, prior)["actions"]["one"]


@pytest.mark.parametrize("old, new", [
    ({"sha256":"A"*64}, {"sha256":"a"*64}),
    ({}, {"doi":"https://doi.org/10.1234/fixture-old?utm_source=citation"}),
    ({"pmid":"32145"}, {"pmid":"PMID: 32145"}),
    ({"pmid":"32145"}, {"pmid":"", "url":"https://www.ncbi.nlm.nih.gov/pubmed/32145/"}),
    ({"reading_snapshot":{"sha256":"f"*64}}, {"reading_snapshot":{"sha256":"F"*64}}),
    ({"nct_id":"NCT00001234"}, {"nct_id":"nct00001234"}),
    ({"url":"https://clinicaltrials.gov/ct2/show/NCT01234567"},
     {"url":"https://clinicaltrials.gov/study/NCT01234567"}),
])
def test_original_record_alias(old, new):
    assert _reopen(old, new) == "hold"


def test_same_search_response_different_registered_originals():
    old = dict(origin="idea_radar", reading_snapshot=dict(sha256="3"*64))
    new = dict(origin="idea_radar", sha256="a"*64, reading_snapshot=dict(sha256="4"*64))
    assert _reopen(old, new) == "eligible_for_comparison"


def test_hash_to_pmid_bridge():
    assert _reopen({}, {"pmid":"428"}, [dict(id="bridge", pmid="428", sha256="a"*64)]) == "hold"


@pytest.mark.parametrize("new", [{}, {"used":3,"limit":4}, {"used":0,"limit":2}])
def test_budget_cannot_restart_between_initial_and_final(new):
    _, cycle, r = candidate()
    prior = deepcopy(cycle)
    prior["exploration"].update(used=1,limit=2)
    cycle["exploration"].update(new)
    assert decide(cycle,r,prior)["next_step"] == "report_unresolved_budget"
    assert not decide(cycle,r,prior)["eligible"]


def test_valid_advancement_does_not_block_a_decision():
    _, cycle, r = candidate()
    prior = deepcopy(cycle)
    prior["exploration"].update(used=1, limit=2)
    cycle["exploration"].update(used=2, limit=2, budget_exhausted=True)
    assert decide(cycle,r,prior)["eligible"] == ["one"]


@pytest.mark.parametrize("old,new,action", [
    ({"reading_snapshot":None}, {"sha256":"a"*64}, "hold"),
    ({}, {"reading_snapshot":None}, "eligible_for_comparison"),
    ({}, {"reading_snapshot":None,"origin":"idea_radar"}, "hold"),
    ({"doi":""}, {}, "hold"),
    ({"reading_snapshot":None,"doi":"10.1234/test"}, {"doi":"10.1234/test"}, "hold"),
])
def test_manual_optional_snapshot_and_sparse_baseline(old, new, action):
    assert _reopen(old, new) == action


def test_initial_exhaustion_claim_consistent_with_frozen_counts():
    _, cycle, r = candidate()
    cycle["exploration"].update(used=1,limit=2,budget_exhausted=False)
    prior = deepcopy(cycle)
    prior["exploration"]["budget_exhausted"] = True
    assert decide(cycle, r, prior)["next_step"] == "report_unresolved_budget"
    prior["exploration"]["budget_exhausted"] = False
    assert decide(cycle, r, prior)["next_step"] == "compare"


@pytest.mark.parametrize("lane", ["internal_prior_studies", "internal_study"])
@pytest.mark.parametrize("link", ["project_context.md", "idea_cycles/q/cycle_final.json#C1"])
def test_named_internal_overlap_does_not_count_as_external_evidence(lane, link):
    c, cycle, r = candidate()
    c["evidence_ids"].append("history")
    history = dict(id="history", title="internal earlier question", origin="idea_radar",
                   url="local-project:studies/example/protocol/"+link, lane=lane, sha256="c"*64)
    cycle["evidence"].append(history)
    prior = deepcopy(cycle)
    prior["candidates"][0]["decision"] = "hold"
    c["evidence_ids"].append("new")
    fresh = dict(cycle["evidence"][0], id="new", doi="10.1234/independent", sha256="d"*64)
    cycle["evidence"].append(fresh)
    r["judgments"]["one"].update(reopen_condition="external verification", reopen_basis="independent data",
                                  reopen_evidence_id="new")
    assert decide(cycle, r, prior)["eligible"] == ["one"]
    fresh["lane"] = lane
    assert not decide(cycle, r, prior)["eligible"]
    fresh["lane"] = "peer_reviewed"
    r["judgments"]["one"]["reopen_evidence_id"] = "history"
    assert not decide(cycle, r, prior)["eligible"]
    r["judgments"]["one"]["reopen_evidence_id"] = "new"
    prior["evidence"][1]["url"] = "local-project:studies/../protocol/project_context.md"
    assert not decide(cycle, r, prior)["eligible"]
