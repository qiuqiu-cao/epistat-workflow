"""Reasoning checks: evidence direction, failed transfer and exact small risk-set examples."""
from fractions import Fraction
from itertools import product
import json
import subprocess
import sys

import pytest

from epistat import core, inquiry


def test_preflight_reads_predictions_only(tmp_path, prediction_plan):
    study = tmp_path / "demo"
    (study/"protocol").mkdir(parents=True)
    plan = prediction_plan
    plan["predictions"]["similar"] = dict(plan["predictions"]["both"])
    core.json_write(study/"protocol/discovery.json", plan)
    answer = inquiry.design(study)
    assert answer["status"] == "planning_only" and answer["next_step"] == "propose_opposite_predictions"
    assert answer["design"]["indistinguishable"] == [["both", "similar"]]
    pairs = answer["single_point_dependencies"]
    assert len(pairs) == 4
    assert {"only_case": "origin", "if_inconsistent": ["holdout_only"],
            "if_consistent": ["both", "similar"]} in pairs
    assert not (study / "workflow").exists()


@pytest.mark.parametrize(("expect", "met"), [("stable", True), ("different", False)])
def test_pressure_at_exact_margin(expect, met):
    row = dict(observed_left=.3, observed_right=.2, expect=expect, tolerance=.1, consistent=met)
    result = inquiry._gap(row)
    assert result["at_boundary"]
    with pytest.raises(ValueError):
        inquiry._gap(row | {"consistent": not met})


def test_conditioning_does_not_delete_original_conflicts():
    plan = {"predictions": {
        "consistent": {"origin": False, "other": True}, "fails_twice": {"origin": True, "other": False},
        "only_first": {"origin": True, "other": True}}}
    signals = {name: dict(snapshot=name, result={}, signal_index=0, signal=dict(
        observed_left=x, observed_right=0, expect="stable", tolerance=.1, consistent=(x <= .1)))
        for name, x in (("origin", .11), ("other", .01))}
    result = inquiry.pressure_test(plan, signals)
    assert result["remaining"] == ["consistent"]
    assert result["revisit_first"] == ["origin"]
    assert result["observations"][0]["compatible_if_reversed"] == ["only_first"]
    assert result["conflicts"]["fails_twice"] == ["origin", "other"]
    assert result["observations"][0]["gap_minus_tolerance"] == "0.01"


def test_omission_of_shared_sources_keeps_nonshared_conflicts():
    evidence = {case: {"code_sha256": code*64} for case, code in zip("abcd", "abBa", strict=True)}
    labels = {c: {"source": "Record" if c == "c" else " record "} for c in "abcd"}
    # A and B share a declaration, B and C a script. D has no observed signal.
    hypotheses = {str(mask): {c for c, failed in zip("abc", mask, strict=True) if failed}
                  for mask in product((False, True), repeat=3)}
    test = dict(observations=[dict(case=c) for c in "abc"],
                conflicts={h: sorted(failed) for h, failed in hypotheses.items()})
    result = inquiry._shared_sources(test, evidence, labels)
    assert result["independence"] == "UNVERIFIED" and not result["missing"]
    assert [g["cases"] for g in result["groups"]] == [["a", "b"], ["b", "c"]]
    for g, kind in zip(result["groups"], ["declared_source", "code"], strict=True):
        assert g["shared"] == [kind]
        keep = set("abc") - set(g["cases"])
        restored = {h for h, fail in hypotheses.items() if fail and not fail & keep}
        assert set(g["newly_compatible"]) == restored
        assert set(g["missed_by_single_omission"]) == {
            h for h in restored if all(hypotheses[h] - {c} for c in "abc")}
    assert "a"*64 not in json.dumps(result) and "record " not in json.dumps(result)


def test_shared_source_unknowns_do_not_agree_and_identical_groups_merge():
    test = dict(observations=[dict(case=c) for c in "ab"], conflicts={"current": [], "both": ["a", "b"]})
    empty = inquiry._shared_sources(test, {"a": {}, "b": {"code_sha256": "?"*64}}, {"a": {"source": " "}})
    assert not empty["groups"] and len(empty["missing"]) == 4
    same = dict(code_sha256="f"*64)
    labels = {"a": {"source": "X"}, "b": {"source": " X "}}
    groups = inquiry._shared_sources(test, {"a": same, "b": same}, labels)["groups"]
    assert groups == [dict(cases=["a", "b"], shared=["declared_source", "code"], newly_compatible=["both"],
                           missed_by_single_omission=["both"],
                           recheck=["verify_source_records", "independent_recalculation"])]


def test_shared_sources_only_appear_after_evidence_checks(reviewed_pair):
    study, waiting = reviewed_pair
    assert "shared_source_checks" not in inquiry.design(study)
    blocked = inquiry.investigate(waiting)
    assert blocked["status"] == "resolve_evidence" and "shared_source_checks" not in blocked
    current = inquiry.investigate(study)
    assert "PRIVATE_NOTE" not in str(current)
    groups = current["shared_source_checks"]["groups"]
    assert len(groups)==1 and groups[0]["shared"]==["code"]
    assert groups[0]["missed_by_single_omission"]==["origin_only"]
    assert current["remaining"]==["holdout_only"] and current["formal_review_effect"]=="none"


def _lesson(name):
    return dict(status="exploratory_only", study=name, lesson_status="local_candidate", plan_sha256="hash",
                separation={"scripts_locked": True}, lesson={"method":"timing","exclude":"limits",
                "trigger":"first exit","origin":"a","holdout":"b"},
                test_scope=[dict(case=c,scope="public",estimand="risk",code_sha256="x",data_sha256=name+c,
                                 field_meanings={"hi":"upper bound, risk","lo":"lower bound, risk"})
                            for c in ("a","b")],
                observations=[dict(case=c,signal=dict(left="hi",right="lo",expect="stable",tolerance=.001,
                                                      meaning="upper minus lower"))
                              for c in ("a","b")])


def test_no_automatic_transfer(tmp_path):
    with pytest.raises(ValueError, match="own transfer"):
        inquiry.investigate(tmp_path, tmp_path)
    source, target = _lesson("s"), _lesson("t")
    out = inquiry._learning(source, target)
    assert not out["transfer"] and out["status"] == "candidate_for_new_test"
    out = inquiry._learning(source | {"lesson_status":"not_supported"}, source)
    assert out["status"] == "warning_only" and "shared_input" in out["cautions"]
    pending = dict(status="resolve_evidence",plan_sha256="x",blockers=[],
                   actions=[dict(case="a", action="review", data="private")])
    blocked = inquiry._learning(pending,target)
    assert blocked["status"] == "blocked_source"
    assert blocked["pending"] == [dict(case="a",action="review")] and "private" not in json.dumps(blocked)


@pytest.mark.parametrize("field", ["left", "right", "expect", "tolerance", "absent", "trigger", "exclude"])
def test_missing_or_incompatible_criteria(field):
    source, target = _lesson("s"), _lesson("t")
    target["observations"].reverse()
    if field in ("trigger","exclude"):
        target["lesson"].pop(field)
    elif field == "absent":
        target["observations"].pop()
    else:
        target["observations"][0]["signal"][field] = {"tolerance":.002,"expect":"different"}.get(field, "other")
    result = inquiry._learning(source, target)
    assert result["status"] == "warning_only" and result["cautions"] and not result["transfer"]


def test_rearranged_tables_and_overlaps_are_not_fresh_evidence(tmp_path):
    from epistat import transfer_audit

    def table(name, rows):
        path = tmp_path / name
        path.write_text(rows)
        return ({"id_namespace":"same"}, *transfer_audit.table(path,"id"))

    a = table("a.csv","id,x\n1,4\n2,5\n")
    b = table("b.csv","x,id\n5,2.0\n4,01\n")
    c = table("c.csv","x,id\n0,2\n")
    assert inquiry._overlap([a],[b]) == ["overlapping_keys","same_normalized_table"]
    flags = inquiry._overlap([a],[c])
    assert flags == ["overlapping_keys"]
    assert inquiry._learning(_lesson("s"),_lesson("t"),overlap=flags)["status"] == "warning_only"


def test_replay_retains_failed_prediction_and_conditional_limit(reviewed_pair):
    packet = inquiry.investigate(*reviewed_pair)
    assert packet["remaining"] == ["holdout_only"] and packet["next_step"] == "isolate_assumptions"
    assert packet["learning"]["status"] == "blocked_source"
    assert packet["lesson_status"] == "not_supported" and packet["novelty"] == "UNVERIFIED"
    assert packet["observations"][0]["compatible_if_reversed"] == ["both"]


def _by_individual(seq):
    # Six exits, one subject still at risk. Exact fractions, no grouped formulas.
    survival = Fraction(1)
    incidence = Fraction(0)
    for j, code in enumerate(seq):
        if code == 1:
            incidence += survival/(7-j)
        if code:
            survival *= Fraction(6-j,7-j)
    return incidence


@pytest.mark.integration
def test_order_components_against_exact_permutations(tmp_path):
    program = tmp_path / "check.R"
    program.write_text("""
source(commandArgs(trailingOnly=TRUE)[1])
rows <- as.matrix(expand.grid(rep(list(0:3),3)))
rows <- rows[rowSums(rows)==3,,drop=FALSE]
out <- list()
for(i in seq_len(nrow(rows))) for(j in seq_len(nrow(rows))) {
  x <- rows[c(i,j),]
  p <- components(x,7)
  out[[length(out)+1]] <- list(x=x,limits=unname(bounds(x,7)),delta=p$total)
}
bad <- function(x,n) inherits(try(components(x,n),silent=TRUE),"try-error")
stopifnot(bad(rbind(c(1,2,3)),6),bad(rbind(c(-1,1,0)),4),bad(rbind(c(1.2,1,0)),5))
cat(jsonlite::toJSON(out,auto_unbox=TRUE,digits=NA))
""", encoding="utf8")
    raw = subprocess.run([core.rscript_path(),"--vanilla",program,core.ROOT/"src/epistat/r/order_width.R"],
                         env=core.r_environment(), capture_output=True, check=True, timeout=60)
    groups = {}
    for seq in product((0,1,2),repeat=6):
        key = tuple(tuple(block.count(code) for code in (1,2,0)) for block in (seq[:3],seq[3:]))
        groups.setdefault(key,[]).append(_by_individual(seq))
    found = json.loads(raw.stdout)
    assert len(found) == len(groups) == 100
    for row in found:
        counts = tuple(map(tuple,row["x"]))
        values = groups.pop(counts)
        lo, hi = min(values), max(values)
        mid = _by_individual([code for block, order in zip(counts, [(2,0,1),(1,0,2)], strict=True)
                              for code in order for _ in range(block[(1,2,0).index(code)])])
        assert row["limits"] == pytest.approx([float(lo),float(hi)],abs=1e-12)
        assert row["delta"] == pytest.approx([float(mid-lo),float(hi-mid)],abs=1e-12)
    assert not groups


@pytest.mark.integration
def test_exercise_reproduces():
    task = core.ROOT/"workflow/tasks/research-inquiry"
    replay = subprocess.run([sys.executable,"-B","-X","utf8",core.ROOT/"scripts/check_order_width.py"],
                            capture_output=True, check=True, timeout=180)
    reproduced = json.loads(replay.stdout)
    assert reproduced["historical_only"] is True and reproduced["current_handoff"] is False
    assert reproduced["output"] == core.json_read(task/"exercise.json")["output"]
    search = core.json_read(task/"search.json")
    assert core.digest(task/"followup.json") == search["followup_sha256"]
    assert core.digest(task/"exercise.json") == core.json_read(task/"followup.json")["trigger_sha256"]
    assert core.digest(core.ROOT/search["script"]) == search["script_sha256"]
    fresh = subprocess.run([core.rscript_path(),"--vanilla",core.ROOT/search["script"]],
                           capture_output=True,env=core.r_environment(),check=True,timeout=180)
    assert json.loads(fresh.stdout) == search["output"]
    assert sum(r["total"] for r in search["output"]["results"]) == 523686
    assert all(r["passing"] == 0 for r in search["output"]["results"])

@pytest.mark.parametrize("fault", ["unit", "meaning", "unknown", "source"])
def test_signal_semantics_and_common_source_are_not_fresh_transfer(fault):
    source, target = _lesson("s"), _lesson("t")
    flags = []
    if fault == "unit":
        target["test_scope"][1]["field_meanings"]["hi"] = "upper bound, percentage points"
    elif fault == "meaning":
        target["observations"][1]["signal"]["meaning"] = "other endpoint"
    elif fault == "unknown":
        target["test_scope"][1].pop("field_meanings")
    else:
        flags = inquiry._overlap([({"source": "X"}, 1, set())], [({"source": " X "}, 2, set())])
    report = inquiry._learning(source, target, overlap=flags)
    assert report["status"] == "warning_only" and not report["transfer"]
