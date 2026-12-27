"""Offline behavior tests for public PubMed accounting and immutable outputs."""
import hashlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

# Supports isolated candidate validation before coordinator promotion.
_candidate = Path(__file__).with_name("pubmed_batch.py")
if _candidate.exists():
    _spec = importlib.util.spec_from_file_location("epistat.pubmed_batch", _candidate)
    batch = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(batch)
else:
    from epistat import pubmed_batch as batch


def search(count, ids, retstart=0, **extra):
    return json.dumps({"esearchresult": {"count": str(count), "idlist": ids,
                                       "retstart": str(retstart), **extra}}).encode()


def xml(ids):
    articles = [f"""<PubmedArticle><MedlineCitation><PMID>{pmid}</PMID><Article>
    <ArticleTitle>Study {pmid}</ArticleTitle><Journal><Title>Methods</Title>
    <JournalIssue><PubDate><Year>2026</Year></PubDate></JournalIssue></Journal></Article>
    </MedlineCitation><PubmedData><ArticleIdList><ArticleId IdType="pmc">PMC{pmid}</ArticleId>
    </ArticleIdList></PubmedData></PubmedArticle>""" for pmid in ids]
    return ("<PubmedArticleSet>" + "".join(articles) + "</PubmedArticleSet>").encode()


class Response:
    def __init__(self, body, status=200, url="https://eutils.ncbi.nlm.nih.gov/actual-response"):
        self.content, self.status_code, self.url = body, status, url
        self.headers = {"Content-Type": "application/test-fixture"}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


class Transport:
    def __init__(self, actions):
        self.actions = list(actions)
        self.calls, self.headers = [], {}
        self.closed = False

    def get(self, url, *, params, timeout, allow_redirects):
        self.calls.append({"url": url, "params": dict(params), "timeout": timeout, "allow_redirects": allow_redirects})
        assert self.actions, "Unexpected extra request"
        action = self.actions.pop(0)
        if isinstance(action, Exception):
            raise action
        if callable(action):
            action = action(params)
        return action if isinstance(action, Response) else Response(action)

    def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def fake_time(monkeypatch):
    clock = {"now": 0.0, "sleeps": []}

    def sleep(delay):
        clock["sleeps"].append(delay)
        clock["now"] += delay

    monkeypatch.setattr(batch, "time", SimpleNamespace(monotonic=lambda: clock["now"], sleep=sleep))
    return clock


def run(tmp_path, actions, **kwargs):
    transport = Transport(actions)
    output = tmp_path / "new-search"
    summary = batch.retrieve_pubmed("complex survey AND missing data", output,
                                    transport=transport, **kwargs)
    assert not transport.actions, "Fixture responses were not consumed"
    return summary, output, transport


def test_multiple_pages_and_fetch_batches_are_complete_and_auditable(tmp_path, fake_time, monkeypatch):
    monkeypatch.setenv("NCBI_API_KEY", "must-not-be-read")
    monkeypatch.setenv("NCBI_EMAIL", "must-not-be-read@example.com")
    summary, output, transport = run(tmp_path,
        [search(5, ["11", "12"]), search(5, ["13", "14"], 2), search(5, ["15"], 4),
         xml(["11", "12"]), xml(["13", "14"]), xml(["15"])], page_size=2, fetch_size=2)
    assert summary["status"] == "complete"
    assert summary["query_coverage_complete"] is True
    assert summary["total_hits"] == summary["bounded_target"] == summary["returned_records"] == 5
    assert [call["params"]["retstart"] for call in transport.calls[:3]] == [0, 2, 4]
    assert transport.calls[2]["params"]["retmax"] == 1
    assert all("api_key" not in call["params"] and "email" not in call["params"] for call in transport.calls)
    assert all(call["allow_redirects"] is False for call in transport.calls)
    assert len(fake_time["sleeps"]) == 5
    assert all(delay >= 1 / 3 for delay in fake_time["sleeps"])
    records = json.loads((output / "records.json").read_text(encoding="utf-8"))
    assert [record["pmid"] for record in records] == ["11", "12", "13", "14", "15"]
    assert all(record["fulltext_read"] is False and record["claim_supported"] is False
               and record["novelty_status"] == "UNVERIFIED" for record in records)
    assert all(record["fulltext_download_status"] == "not_attempted" for record in records)
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    for artifact in manifest["artifacts"]:
        payload = (output / artifact["path"]).read_bytes()
        assert artifact["sha256"] == hashlib.sha256(payload).hexdigest()
    requests_log = json.loads((output / "requests.json").read_text(encoding="utf-8"))
    assert all(log["response_url"] == "https://eutils.ncbi.nlm.nih.gov/actual-response" for log in requests_log)
    assert all(log["requested_at"] and log["api_source"] and log["raw_response"] for log in requests_log)


def test_zero_hits_is_complete_and_never_fetches(tmp_path):
    summary, _, transport = run(tmp_path, [search(0, [])])
    assert summary["status"] == "complete"
    assert summary["total_hits"] == summary["returned_records"] == 0
    assert summary["query_coverage_complete"] is True
    assert len(transport.calls) == 1


def test_user_limit_is_explicit_and_separate_from_query_coverage(tmp_path):
    summary, _, _ = run(tmp_path, [search(12000, ["1", "2"]), search(12000, ["3"], 2), xml(["1", "2", "3"])],
                         page_size=2, max_records=3)
    assert summary["status"] == "complete_with_user_limit"
    assert summary["requested_scope_complete"] is True
    assert summary["query_coverage_complete"] is False
    assert summary["total_exceeds_pubmed_window"] is True
    assert summary["truncated"] is True
    assert summary["truncation_reasons"] == ["user_max_records"]
    assert summary["total_hits"] == 12000


def test_pubmed_window_never_claims_requested_scope_complete(tmp_path):
    # Exercise the real 10000 window, not a reduced substitute constant.
    ids = [str(number) for number in range(1, 10001)]
    actions = [search(10001, ids)] + [lambda params: xml(params["id"].split(",")) for _ in range(50)]
    summary, _, transport = run(tmp_path, actions, page_size=10000, max_records=20000)
    assert summary["returned_records"] == 10000
    assert summary["status"] == "incomplete"
    assert summary["requested_scope_complete"] is False
    assert summary["query_coverage_complete"] is False
    assert "pubmed_10000_window" in summary["truncation_reasons"]
    assert len([call for call in transport.calls if "retstart" in call["params"]]) == 1


def test_drift_and_duplicate_pmids_expose_missing_search_slots(tmp_path):
    summary, _, _ = run(tmp_path,
        [search(4, ["1", "2"]), search(5, ["2", "4"], 2), xml(["1", "2", "4"])], page_size=2)
    assert summary["status"] == "incomplete"
    assert summary["search_returned_id_occurrences"] == 4
    assert summary["search_unique_ids"] == summary["returned_records"] == 3
    assert summary["missing_search_count"] == 1
    assert summary["duplicate_search_ids"] == ["2"]
    assert {issue["kind"] for issue in summary["issues"]} >= {"search_count_drift", "duplicate_search_pmid", "search_scope_missing_ids"}


def test_short_search_page_is_incomplete_and_later_page_is_retained(tmp_path):
    summary, _, transport = run(tmp_path,
        [search(4, ["1"]), search(4, ["3", "4"], 2), xml(["1", "3", "4"])], page_size=2)
    assert summary["status"] == "incomplete"
    assert transport.calls[1]["params"]["retstart"] == 2
    assert summary["missing_search_count"] == 1
    assert summary["returned_records"] == 3


def test_search_failure_retains_previous_ids_and_fetches_them(tmp_path):
    summary, output, _ = run(tmp_path,
        [search(4, ["1", "2"]), requests.Timeout("test timeout"), xml(["1", "2"])], page_size=2)
    assert summary["status"] == "incomplete"
    assert summary["total_hits"] == 4
    assert summary["returned_records"] == 2
    assert summary["missing_search_count"] == 2
    assert (output / "0001_esearch.json").exists()
    log = json.loads((output / "requests.json").read_text(encoding="utf-8"))
    assert log[1]["status"] == "transport_failed"
    assert log[1]["response_url"] is None


@pytest.mark.parametrize("body", [b"{not JSON}", b'{"esearchresult":[]}',
    b'{"esearchresult":{"count":"bad","idlist":[]}}',
    b'{"esearchresult":{"count":"0"}}',
    search(0, [], errorlist={"fieldsnotfound": ["madeupfield"]})])
def test_invalid_or_error_search_is_unknown_not_a_zero_hit_success(tmp_path, body):
    summary, output, _ = run(tmp_path, [body])
    assert summary["status"] == "incomplete"
    assert summary["total_hits"] is None
    assert summary["query_coverage_complete"] is False
    assert (output / "0001_esearch.json").read_bytes() == body


def test_initial_http_failure_keeps_original_response_and_unknown_total(tmp_path):
    body = b'{"error":"Too many requests"}'
    summary, output, _ = run(tmp_path, [Response(body, 429)])
    assert summary["total_hits"] is None
    assert summary["status"] == "incomplete"
    assert (output / "0001_esearch.json").read_bytes() == body
    log = json.loads((output / "requests.json").read_text(encoding="utf-8"))[0]
    assert log["http_status"] == 429
    assert log["status"] == "http_failed"
    assert log["sha256"] == hashlib.sha256(body).hexdigest()


def test_redirect_is_not_followed_or_mistaken_for_success(tmp_path):
    summary, output, transport = run(tmp_path, [Response(b"redirect body", 302)])
    assert summary["status"] == "incomplete"
    assert summary["total_hits"] is None
    assert len(transport.calls) == 1
    assert (output / "0001_esearch.json").read_bytes() == b"redirect body"


def test_missing_xml_pmid_is_incomplete_with_valid_records_retained(tmp_path):
    summary, output, _ = run(tmp_path, [search(3, ["1", "2", "3"]), xml(["1", "3"])])
    assert summary["status"] == "incomplete"
    assert summary["missing_fetch_ids"] == ["2"]
    assert summary["returned_records"] == 2
    assert summary["fetch_batches"][0]["status"] == "incomplete"
    assert (output / "0002_efetch.xml").read_bytes() == xml(["1", "3"])


def test_fetch_failure_continues_remaining_batches_and_counts_failed_ids(tmp_path):
    summary, _, _ = run(tmp_path,
        [search(4, ["1", "2", "3", "4"]), requests.ConnectionError("test offline"), xml(["3", "4"])], fetch_size=2)
    assert summary["status"] == "incomplete"
    assert summary["failed_fetch_ids"] == ["1", "2"]
    assert summary["returned_records"] == 2
    assert [item["status"] for item in summary["fetch_batches"]] == ["incomplete", "complete"]


@pytest.mark.parametrize("body", [b"not XML", b"<ERROR>query error</ERROR>"])
def test_malformed_fetch_originals_survive(tmp_path, body):
    summary, output, _ = run(tmp_path, [search(1, ["1"]), body])
    assert summary["status"] == "incomplete"
    assert summary["failed_fetch_ids"] == ["1"]
    assert (output / "0002_efetch.xml").read_bytes() == body


def test_book_article_missing_pmid_and_unexpected_duplicate_ids_are_visible(tmp_path):
    body = xml(["1", "1", "999"]).replace(b"</PubmedArticleSet>",
        b"<PubmedBookArticle><BookDocument><PMID>2</PMID></BookDocument></PubmedBookArticle>"
        b"<PubmedArticle><MedlineCitation><Article><Journal><JournalIssue><PubDate>"
        b"<Year>2026</Year></PubDate></JournalIssue></Journal></Article></MedlineCitation>"
        b"</PubmedArticle></PubmedArticleSet>")
    summary, _, _ = run(tmp_path, [search(3, ["1", "2", "3"]), body])
    assert summary["status"] == "incomplete"
    assert summary["missing_fetch_ids"] == ["2", "3"]
    assert summary["returned_records"] == 1
    assert {issue["kind"] for issue in summary["issues"]} >= {
        "unsupported_pubmed_book", "article_parse_failed", "unexpected_fetch_pmid", "duplicate_fetch_pmid"}


def test_metadata_without_title_is_marked_incomplete(tmp_path):
    body = xml(["1"]).replace(b"<ArticleTitle>Study 1</ArticleTitle>", b"")
    summary, output, _ = run(tmp_path, [search(1, ["1"]), body])
    assert summary["status"] == "incomplete"
    record = json.loads((output / "records.json").read_text(encoding="utf-8"))[0]
    assert record["metadata_status"] == "incomplete"
    assert record["metadata_verified"] is False


@pytest.mark.parametrize("kwargs", [{"query": " "}, {"page_size": 0}, {"page_size": 10001},
    {"page_size": 1.5}, {"max_records": 0}, {"max_records": True}, {"fetch_size": 201},
    {"timeout": float("nan")}, {"timeout": 0}, {"sort": "unsupported"}])
def test_invalid_inputs_make_no_requests_or_output_directory(tmp_path, kwargs):
    transport = Transport([])
    output = tmp_path / "never-created"
    query = kwargs.pop("query", "public search")
    with pytest.raises(ValueError):
        batch.retrieve_pubmed(query, output, transport=transport, **kwargs)
    assert not output.exists()
    assert not transport.calls


def test_existing_outputs_are_refused_without_any_changes(tmp_path):
    output = tmp_path / "already-exists"
    output.mkdir()
    sentinel = output / "raw.xml"
    sentinel.write_bytes(b"immutable original")
    transport = Transport([])
    with pytest.raises(FileExistsError):
        batch.retrieve_pubmed("public search", output, transport=transport)
    assert sentinel.read_bytes() == b"immutable original"
    assert sorted(path.name for path in output.iterdir()) == ["raw.xml"]
    assert not transport.calls


@pytest.mark.parametrize("actions,expected_exit", [
    ([search(0, [])], 0),
    ([search(2, ["1"]), xml(["1"])], 0),
    ([Response(b"server failed", 503)], 1),
    ([search(1, ["1"]), xml([])], 1),
])
def test_cli_exit_reflects_incomplete_and_legal_user_scope(tmp_path, monkeypatch, capsys, actions, expected_exit):
    transport = Transport(actions)
    monkeypatch.setattr(batch.requests, "Session", lambda: transport)
    result = batch.main(["--query", "public search", "--output", str(tmp_path / "cli"),
                         "--page-size", "15", "--max-records", "1"])
    assert result == expected_exit
    printed = json.loads(capsys.readouterr().out)
    assert printed["requested_scope_complete"] is (expected_exit == 0)
    assert transport.closed is True


def test_invalid_cli_pagination_exits_two_before_fetch(tmp_path, monkeypatch):
    transport = Transport([])
    monkeypatch.setattr(batch.requests, "Session", lambda: transport)
    with pytest.raises(SystemExit) as error:
        batch.main(["--query", "public search", "--output", str(tmp_path / "cli"), "--page-size", "0"])
    assert error.value.code == 2
    assert not transport.calls
    assert not (tmp_path / "cli").exists()
