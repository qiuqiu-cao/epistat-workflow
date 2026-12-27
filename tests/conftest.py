"""Private temporary studies for regression tests. No live manuscript, ledger or source data."""
from __future__ import annotations

import hashlib
import pytest

from epistat import challenge, convergence, core, discovery


@pytest.fixture
def prediction_plan():
    return dict(
        question="Do complete counts agree?", decision="Check both groups", closest="Synthetic example",
        anchors=[dict(source=s, location="fixture", facet="scope", observation=o)
                 for s, o in (("key-A", "complete"), ("key-B", "all"))],
        replication="anchor", budget=4, selection="minimax",
        candidates={"origin": {"cost": 1, "signal": 0}, "holdout": {"cost": 2, "signal": 0}},
        predictions={name: dict(origin=a, holdout=b) for name, a, b in [
            ("both", True, True), ("origin_only", True, False), ("holdout_only", False, True),
            ("neither", False, False)]},
        lesson=dict(origin="origin", holdout="holdout", trigger="complete tables",
                    method="compare two counts", exclude="other studies"),
        validation={name: dict(source="synthetic-" + name, cohort=name, id_namespace="fixture",
                               id_column="key", code="analysis/" + ("count" if name == "anchor" else "pair") + ".R")
                    for name in ("anchor", "origin", "holdout")})


@pytest.fixture
def reviewed_pair(tmp_path, prediction_plan, monkeypatch):
    """Two fake studies with fixed opposite signals and one pending independent review."""
    study, waiting = tmp_path / "worked", tmp_path / "waiting"
    assert not study.exists() and not waiting.exists()
    (study / "analysis").mkdir(parents=True)
    for root in (study, waiting):
        core.json_write(root / "protocol/discovery.json", prediction_plan)
    (study / "analysis/count.R").write_text("fixture count")
    (study / "analysis/pair.R").write_text("fixture both")
    codes = {name: row["code"] for name, row in prediction_plan["validation"].items()}
    for ix, (name, count) in enumerate([("anchor", 3), ("origin", 4), ("holdout", 7)]):
        rows = [f"{ix*10+i},{int(name != 'origin' or i > 0)}" for i in range(count)]
        (study / f"{name}.csv").write_text("key,present\n" + "\n".join(rows) + "\n")
        plan = dict(scope="synthetic", family="general", question="Are all rows observed?", estimand="counts",
                    dictionary="row key, present", baseline="all", claim="complete", alternative="missing",
                    decision="check", gap="scope", if_refuted="narrow", fields={"n": "人数"})
        if name == "anchor":
            plan["targets"] = [dict(field="n", value=3, tolerance=0, source="fixture", location="table",
                                    private_note="PRIVATE_NOTE")]
        else:
            plan["fields"]["present"] = "observed count"
            plan["tests"] = [dict(left="n", right="present", expect="stable", tolerance=0, meaning="complete",
                                  private_note="PRIVATE_NOTE")]
        core.json_write(study / f"protocol/{name}.json", plan)
        challenge.prepare(study, name, f"protocol/{name}.json", f"{name}.csv")

    def local_count(code, csv, design_family):
        assert csv.resolve().is_relative_to(study)
        rows = csv.read_text().splitlines()[1:]
        out = {"n": len(rows)}
        if code == "fixture both":
            out["present"] = sum(int(row.split(",")[1]) for row in rows)
        return dict(status="ok", code_sha256=hashlib.sha256(code.encode()).hexdigest(),
                    data_sha256=core.digest(csv), raw_data_unmodified=True, output=out,
                    health_audit=dict(passed=True, errors=[], warnings=[]))

    monkeypatch.setattr(convergence.r_sandbox, "run_r_in_sandbox", local_count)
    monkeypatch.setattr(core, "code_fingerprint", lambda: "fixture-engine")
    discovery.drive(study, prepare=True)
    assert discovery.drive(study, scripts=codes)["status"] == "bounded"
    for name in codes:
        row = core.json_read(study / f"workflow/dry/{name}/current.json")
        # Only this temporary fixture receives a simulated review.
        review = dict(context="independent", reviewer="synthetic-fixture", decision="accept",
                      snapshot=row["snapshot"], verified={"limit." + k: "fixture" for k in row["limitations"]},
                      checks={k: dict(passed=True, evidence="isolated fixture") for k in row["criteria"]})
        assert convergence.advance(study, name, review=review)["action"] == "checked"
    return study, waiting
