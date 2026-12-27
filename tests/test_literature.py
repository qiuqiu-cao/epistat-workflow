import pytest
from epistat.literature import parse_pubmed


def test_reference_list_ids_do_not_overwrite_article_doi_or_pmc():
    xml = b"""<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>12345</PMID>
    <Article><ArticleTitle>A <i>survey</i> paper</ArticleTitle><Journal><Title>Methods</Title>
    <JournalIssue><PubDate><MedlineDate>2025 Jul-Aug</MedlineDate></PubDate></JournalIssue></Journal>
    <AuthorList><Author><LastName>Smith</LastName><ForeName>Jo</ForeName></Author></AuthorList>
    <Abstract><AbstractText Label='Methods'>A documented experiment.</AbstractText></Abstract></Article>
    </MedlineCitation><PubmedData><ArticleIdList><ArticleId IdType='doi'>10.1000/own</ArticleId>
    <ArticleId IdType='pmc'>PMC12345</ArticleId></ArticleIdList><ReferenceList><Reference>
    <ArticleIdList><ArticleId IdType='doi'>10.9999/contaminated</ArticleId>
    <ArticleId IdType='pmc'>PMC99999</ArticleId></ArticleIdList></Reference></ReferenceList></PubmedData>
    </PubmedArticle></PubmedArticleSet>"""
    record = parse_pubmed(xml)[0]
    assert record["doi"] == "10.1000/own"
    assert record["pmcid"] == "PMC12345"
    assert record["year"] == 2025
    assert record["title"] == "A survey paper"
    assert record["metadata_verified"] is True
    assert record["fulltext_available"] is True
    assert record["fulltext_read"] is False
    assert record["claim_supported"] is False


def test_custom_queries_replace_hardcoded_survey_missingness_defaults(tmp_path, monkeypatch):
    import json
    from epistat import literature

    seen_terms = []

    class _Resp:
        status_code, headers, url = 200, {}, "https://example.org/fixture"
        def __init__(self, payload):
            self._payload = payload
            self.content = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")

        def raise_for_status(self):
            pass

        def json(self):
            return self._payload

    class _Session:
        def close(self):
            pass

        def get(self, url, params=None, timeout=None, allow_redirects=False):
            assert not allow_redirects
            if "esearch" in url:
                seen_terms.append(params["term"])
                return _Resp({"esearchresult": {"count": "1", "idlist": ["99999999"]}})
            if "efetch" in url:
                assert params["id"] == "99999999"
                xml = b"""<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>99999999</PMID>
                <Article><ArticleTitle>Custom query result</ArticleTitle><Journal><Title>J</Title>
                <JournalIssue><PubDate><Year>2026</Year></PubDate></JournalIssue></Journal>
                <AuthorList><Author><LastName>Li</LastName><ForeName>M</ForeName></Author></AuthorList>
                <Abstract><AbstractText>Custom abstract.</AbstractText></Abstract></Article></MedlineCitation>
                <PubmedData><ArticleIdList/></PubmedData></PubmedArticle></PubmedArticleSet>"""
                return _Resp(xml)
            raise AssertionError(f"Unexpected URL {url}")

    monkeypatch.setattr(literature, "session", lambda: _Session())
    monkeypatch.setattr(literature.time, "sleep", lambda _: None)
    study = tmp_path / "custom_study"
    study.mkdir()
    result = literature.search_literature(study, as_of="2026-11-22", limit=5, queries=["pediatric blood pressure calibration"])
    assert result["records"] == 1
    assert seen_terms == ['(pediatric blood pressure calibration) AND ("1800/01/01"[Date - Publication] : "2026/11/22"[Date - Publication])']
    log = json.loads((study / "literature/search_log.json").read_text(encoding="utf-8"))
    assert log["seed_pmids"] == []
    assert [q["query"] for q in log["queries"]] == seen_terms


def test_total_search_outage_preserves_existing_literature_files(tmp_path, monkeypatch):
    from epistat import literature

    class _FailSession:
        def close(self):
            pass

        def get(self, url, params=None, timeout=None, allow_redirects=False):
            raise literature.requests.ConnectionError("simulated network outage")

    monkeypatch.setattr(literature, "session", lambda: _FailSession())
    monkeypatch.setattr(literature.time, "sleep", lambda _: None)
    study = tmp_path / "outage_study"
    lit = study / "literature"
    lit.mkdir(parents=True)
    preserved = lit / "records.json"
    preserved.write_text('[{"source_id": "KEEP"}]', encoding="utf-8")
    with pytest.raises(RuntimeError, match="All PubMed search queries failed"):
        literature.search_literature(study, as_of="2026-11-22", queries=["test query"])
    assert preserved.read_text(encoding="utf-8") == '[{"source_id": "KEEP"}]'
    # A missing query now stops before any network request or change to prior files.
    monkeypatch.setattr(literature, "session", lambda: pytest.fail("implicit network traffic"))
    with pytest.raises(ValueError, match="explicit"):
        literature.search_literature(study, as_of="2026-11-22")
    assert preserved.read_text(encoding="utf-8") == '[{"source_id": "KEEP"}]'


def test_parse_pubmed_handles_malformed_article_and_invalid_calendar_day():
    xml = b"""<PubmedArticleSet>
      <PubmedArticle><MedlineCitation><PMID>1</PMID></MedlineCitation></PubmedArticle>
      <PubmedArticle><MedlineCitation><PMID>2</PMID>
        <Article><ArticleTitle>Feb 30 test</ArticleTitle><Journal><Title>J</Title>
          <JournalIssue><PubDate><Year>2026</Year><Month>Feb</Month><Day>30</Day></PubDate></JournalIssue>
        </Journal><AuthorList/></Article>
      </MedlineCitation><PubmedData><ArticleIdList/></PubmedData></PubmedArticle>
    </PubmedArticleSet>"""
    recs = parse_pubmed(xml)
    assert len(recs) == 1
    assert recs[0]["published_date"] == "2026-02"
    assert recs[0]["date_precision"] == "month"


