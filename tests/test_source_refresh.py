"""Study-local retrieval, complete identities, and fail-closed refresh. No network."""
import csv
import hashlib
import json
from pathlib import Path
import runpy
import sys

import pytest
from requests import Response

from epistat import cli, contracts, core, evidence, exports, idea_radar, literature, pubmed_batch, workflow


def article(pmid=44, relation=""):
    related = (f'<CommentsCorrectionsList><CommentsCorrections RefType="{relation}">'
               '<PMID>99</PMID></CommentsCorrections></CommentsCorrectionsList>') if relation else ""
    return f"""<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>{pmid}</PMID><Article>
    <ArticleTitle>Neutral fixture</ArticleTitle></Article>{related}</MedlineCitation>
    <PubmedData><ArticleIdList><ArticleId IdType="pubmed">{pmid}</ArticleId>
    <ArticleId IdType="pmc">PMC44</ArticleId><ArticleId IdType="doi">10.1234/test</ArticleId>
    </ArticleIdList></PubmedData></PubmedArticle></PubmedArticleSet>""".encode()


def body(pmid=44):
    return f"""<article><front><article-meta><article-id pub-id-type="pmid">{pmid}</article-id>
    <article-id pub-id-type="pmcaid">44</article-id></article-meta></front>
    <body><p>Own article words.</p></body></article>""".encode()


class Source:
    def __init__(self, *responses):
        self.responses = list(responses)

    def get(self, url, *, allow_redirects, **kwargs):
        assert not allow_redirects
        raw = self.responses.pop(0)
        result = Response()
        result._content = raw if isinstance(raw, bytes) else json.dumps(raw).encode()
        result.status_code, result.url = 200, url
        return result

    def close(self):
        assert not self.responses


@pytest.fixture
def search(tmp_path, monkeypatch):
    def run(*responses):
        s = Source({"esearchresult":{"count":"1", "idlist":["44"]}}, *responses)
        monkeypatch.setattr(literature, "session", lambda: s)
        monkeypatch.setattr(literature.time, "sleep", lambda _: None)
        return literature.search_literature(tmp_path, queries=["tool validation"], fulltext=True)
    return run


def metadata():
    return {"message":{"title":["Neutral fixture"], "DOI":"10.1234/test"}}


def test_update_never_promotes_or_overwrites_original(tmp_path, search):
    search(article(),metadata(),body())
    lit = tmp_path/"literature"
    xml = lit/"fulltext/PMC44.xml"
    row = core.json_read(lit/"records.json")[0]
    assert row["fulltext_sha256"]==core.digest(xml)
    assert row["metadata_verified"] and not row["fulltext_read"] and not row["claim_supported"]
    matrix = lit/"review_matrix.csv"
    with matrix.open(encoding="utf-8-sig",newline="") as stream:
        result = next(csv.DictReader(stream))
    result.update(fulltext_read="True",claim_supported="True",evidence_location="paragraph 1",notes="custom")
    with matrix.open("w",encoding="utf-8-sig",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(result))
        writer.writeheader()
        writer.writerow(result)
    assert workflow.literature_inventory(tmp_path)[0]["sources_with_reviewed_local_claim"] == 1
    receipt = search(article(relation="RetractionIn"),metadata())
    assert receipt["publication_alerts"]["PMID44"]==["RetractionIn 99"]
    inventory, sources = workflow.literature_inventory(tmp_path)
    assert inventory["sources_with_reviewed_local_claim"]==0
    assert sources["PMID44"]["fulltext_read"] and sources["PMID44"]["notes"]=="custom"
    assert evidence.build_index(tmp_path)["status"]=="ready"
    hit = evidence.search_index(tmp_path,"article words")["hits"][0]
    assert hit["publication_alerts"] and not hit["claim_supported"] and not hit["source_claim_supported"]
    assert xml.read_bytes()==body()
    xml.write_bytes(body().replace(b"Own", b"Changed"))
    with pytest.raises(ValueError,match="changed"):
        workflow.literature_inventory(tmp_path)
    with pytest.raises(ValueError,match="changed"):
        evidence.verify_fulltext({"pmid":"44"},xml.read_bytes(),"test.xml",review=result)
    with pytest.raises(ValueError,match="changed"):
        search(article(), metadata())
    assert evidence.build_index(tmp_path)["status"]=="failed"


def test_mismatch_and_incomplete_metadata_response(tmp_path, search):
    result=search(article(), {"message":{"DOI":"10.1234/else","title":["Neutral fixture"]}}, body(pmid=22))
    assert {f["operation"] for f in result["search_failures"]}=={"crossref","fulltext"}
    assert not (tmp_path/"literature/fulltext/PMC44.xml").exists()
    old=tmp_path/"literature/records.json"
    digest=core.digest(old)
    with pytest.raises(RuntimeError,match="preserved"):
        search(article(45))
    assert core.digest(old)==digest
    failures=[core.json_read(p) for p in (tmp_path/"literature/retrieval").glob("*/outcome.json")]
    assert len(failures)==2 and sum(not x["refreshed"] for x in failures)==1


def test_identifier_conflicts_alerts_and_cross_study_writes(tmp_path, monkeypatch):
    monkeypatch.setattr(core,"ROOT",tmp_path)
    monkeypatch.setattr(core,"STUDIES",tmp_path/"studies")
    monkeypatch.setattr(cli,"ROOT",tmp_path)
    monkeypatch.setattr(sys,"argv",["epistat","new-study","neutral"])
    cli.main()
    study=tmp_path/"studies/neutral"
    assert core.json_read(study/"config/study_meta.json")["study_kind"]=="general"
    assert not (study/"config/study.yaml").exists()
    for dest in (tmp_path/"src/new", study/"data/raw/cache", tmp_path/"library/papers"):
        with pytest.raises(PermissionError):
            pubmed_batch.retrieve_pubmed("x",dest,transport=Source())
        assert not dest.exists()
    other=tmp_path/"studies/another"
    other.mkdir()
    with pytest.raises(SystemExit):
        monkeypatch.setattr(sys,"argv",["epistat","converge","neutral","--review",str(other/"review.json")])
        cli.main()
    assert not (study/"workflow/dry").exists()
    with pytest.raises(ValueError):
        literature.parse_pubmed(article().replace(b'pubmed">44',b'pubmed">88'))
    row = literature.parse_pubmed(article(relation="ExpressionOfConcernIn"))[0]
    assert contracts.merge_source(row, {"publication_alerts":[]})["publication_alerts"]
    with pytest.raises(ValueError):
        evidence.verify_fulltext(row,body().replace(b"</article-meta>",
            b'<article-id pub-id-type="pmc">77</article-id></article-meta>'), "a.xml")
    with pytest.raises(ValueError):
        evidence.verify_fulltext({"pmid":"34"},body().replace(b'pmid">44',b'unrelated">44'),"a.xml")


def test_sync_preserves_claims_and_conflicting_source_fails_before_writes(tmp_path):
    combine=runpy.run_path(str(Path(__file__).parents[1]/"scripts/sync_evidence.py"))["combine"]
    pub=tmp_path/"literature/records.json"
    record=literature.parse_pubmed(article())[0]
    core.json_write(pub,[record])
    claims=pub.parent/"claim_support.csv"
    claims.write_bytes(b"source_id,claim,supported,location,scope\nPMID44,notes,false,p2,test\n")
    before=claims.read_bytes()
    combine(tmp_path)
    assert before==claims.read_bytes()
    old=core.digest(pub.parent/"combined_records.json")
    core.json_write(tmp_path/"protocol/evidence_sources.json",[dict(record,pmid="87")])
    with pytest.raises(ValueError):
        combine(tmp_path)
    assert core.digest(pub.parent/"combined_records.json")==old
    extra=tmp_path/"protocol/evidence_sources.json"
    alias=dict(record,source_id="manual",aliases=["local"],publication_alerts=["Correction"],
               claim_supported=True,fulltext_read=True,fulltext_fetched=True,source_location="Table 1")
    core.json_write(extra,[alias])
    combine(tmp_path)
    inventory, merged=workflow.literature_inventory(tmp_path)
    assert inventory["records"]==1 and inventory["fulltext_read"]==0
    assert merged["PMID44"]["publication_alerts"]==["Correction"]
    old=core.digest(pub.parent/"combined_records.json")
    core.json_write(extra,[alias,dict(record,source_id="local",pmid="87",pmcid="",doi="")])
    with pytest.raises(ValueError):
        combine(tmp_path)
    assert core.digest(pub.parent/"combined_records.json")==old and before==claims.read_bytes()


def test_missing_registered_article_and_ambiguous_review_are_not_counted(tmp_path,search):
    search(article(),metadata(),body())
    folder=tmp_path/"literature"
    (folder/"fulltext/PMC44.xml").unlink()
    with pytest.raises(ValueError,match="Missing"):
        workflow.literature_inventory(tmp_path)
    (folder/"review_matrix.csv").write_text("source_id,fulltext_read,fulltext_read\nPMID44,False,True\n")
    with pytest.raises(ValueError,match="Ambiguous"):
        workflow.literature_inventory(tmp_path)


def test_wrong_efetch_not_promoted_by_radar():
    class Request:
        def get(self,name,*args):
            payload = (b'{"esearchresult":{"count":"1","idlist":["44"]}}' if name.endswith("esearch") else article(88))
            return dict(raw_response=name,sha256=hashlib.sha256(payload).hexdigest()),payload,None
    records, info=idea_radar._scan_pubmed(Request(),"fixture",1)
    assert not records and info["status"]=="partial" and "44" in info["gaps"][-1]
    oa=idea_radar._parse_openalex_work({"is_retracted":True,"title":"test"},"openalex",{})
    assert oa["publication_alerts"]


@pytest.mark.parametrize("raw", ['{"a":0,"a":1}', '{"a":{"b":0,"b":1}}', '[1e990]', '[NaN]'])
def test_conflicting_or_nonfinite_evidence_never_reaches_review(raw):
    with pytest.raises(ValueError):
        core.strict_json(raw)


def matrix_claim(lit,alert="",bound=True):
    f=lit/"review_matrix.csv"
    with f.open(encoding="utf-8-sig",newline="") as fp:
        row=next(csv.DictReader(fp))
    row.update(fulltext_read="True",claim_supported="True",evidence_location="p1",publication_alerts=alert)
    if not bound:
        row["fulltext_sha256"]=""
    with f.open("w",encoding="utf-8-sig",newline="") as fp:
        wr=csv.DictWriter(fp,fieldnames=list(row))
        wr.writeheader()
        wr.writerow(row)


def test_only_actual_bound_version_can_be_counted(tmp_path,search):
    search(article(),metadata(),body())
    lit=tmp_path/"literature"
    matrix_claim(lit)
    second=lit/"fulltext/other.xml"
    second.write_bytes(body().replace(b"Own",b"Other"))
    result=evidence.build_index(tmp_path)
    if result["status"]=="ready":
        hit=evidence.search_index(tmp_path,"other")["hits"][0]
        assert not hit["fulltext_read"] and not hit["claim_supported"] and not hit["source_claim_supported"]
    else:
        assert result["status"]=="failed" and result["error_count"]>0
    second.unlink()
    matrix_claim(lit,bound=False)
    assert workflow.literature_inventory(tmp_path)[0]["fulltext_read"]==0
    assert evidence.build_index(tmp_path)["status"]=="ready"
    hit=evidence.search_index(tmp_path,"article words")["hits"][0]
    assert not hit["fulltext_read"] and not hit["source_claim_supported"]


def test_publication_warning_survives_intervening_empty_refresh(tmp_path,search,monkeypatch):
    search(article(),metadata(),body())
    folder=tmp_path/"literature"
    matrix_claim(folder)
    search(article(relation="RetractionIn"),metadata())
    empty=Source({"esearchresult":{"count":"0","idlist":[]}})
    monkeypatch.setattr(literature,"session",lambda:empty)
    assert literature.search_literature(tmp_path,queries=["new scope"])["records"]==0
    search(article(),metadata())
    info,rows=workflow.literature_inventory(tmp_path)
    assert info["publication_alerts"]=={"PMID44":["RetractionIn 99"]}
    assert not rows["PMID44"]["claim_supported"]


def test_manual_warning_survives_review_index_and_resync(tmp_path,search):
    search(article(),metadata(),body())
    matrix_claim(tmp_path/"literature",alert="Published Erratum")
    info,_=workflow.literature_inventory(tmp_path)
    assert info["publication_alerts"]=={"PMID44":["Published Erratum"]}
    assert evidence.build_index(tmp_path)["status"]=="ready"
    hit=evidence.search_index(tmp_path,"article words")["hits"][0]
    assert hit["publication_alerts"] and not hit["source_claim_supported"]
    assert search(article(),metadata())["publication_alerts"]["PMID44"]==["Published Erratum"]


def test_failed_title_change_does_not_hide_identified_retraction(tmp_path,search):
    search(article(),metadata(),body())
    folder=tmp_path/"literature"
    matrix_claim(folder)
    before={p:core.digest(folder/p) for p in ("records.json","review_matrix.csv","fulltext/PMC44.xml")}
    assert evidence.build_index(tmp_path)["status"]=="ready"
    with pytest.raises(ValueError,match="Changed title"):
        search(article(relation="RetractionIn").replace(b"Neutral",b"Retracted"),metadata())
    assert all(core.digest(folder/p)==v for p,v in before.items())
    assert workflow.literature_inventory(tmp_path)[0]["sources_with_reviewed_local_claim"]==0
    assert evidence.index_status(tmp_path)["status"]!="ready"
    assert evidence.build_index(tmp_path)["status"]=="ready"
    hit=evidence.search_index(tmp_path,"article words")["hits"][0]
    assert hit["publication_alerts"]==["RetractionIn 99"] and not hit["source_claim_supported"]
    assert search(article(),metadata())["publication_alerts"]["PMID44"]==["RetractionIn 99"]


def stale_alias(study):
    old=study/"literature/combined_records.json"
    row=dict(source_id="manual",pmid="44",title="Fixture",fulltext_fetched=True,fulltext_read=True,
             claim_supported=True,source_location="p1",aliases=["local"],fulltext_sha256=hashlib.sha256(body()).hexdigest())
    core.json_write(old,[row])
    core.json_write(old.parent/"records.json",[dict(source_id="PMID44",pmid="44",title="Fixture",
                      publication_alerts=["RetractionIn 55"])])
    return old


def test_earlier_export_cannot_ignore_later_warning(tmp_path):
    old=stale_alias(tmp_path)
    request=dict(schema_version=1,study_id=tmp_path.name,title="Example",evidence_class="DEMONSTRATION",
                 inputs=[dict(path="literature/combined_records.json",sha256=core.digest(old))],citations=["manual"],
                 citation_evidence={"manual":dict(path="literature/combined_records.json",location="p1")},
                 document={"sections":[{"heading":"Sources","paragraphs":["Note {{cite:manual}}."]}]})
    mapping=exports.preview_manuscript(tmp_path,request)["citation_mapping"][0]
    assert mapping["publication_alerts"] and not mapping["claim_supported"]
    request["review"]=dict(status="accepted",context="independent",reviewer="test_fixture",
                           content_sha256=exports.content_sha256(request))
    with pytest.raises(ValueError,match="publication alert"):
        exports.validate_manifest(tmp_path,request,output_format="docx")


def test_alias_lookup_respects_canonical_alerts_without_inheriting_reading(tmp_path):
    stale_alias(tmp_path)
    file=tmp_path/"manuscript/claim_evidence.csv"
    file.parent.mkdir()
    file.write_text("claim_id,claim,source_id\nc,Linkage check,PMID44;local\n")
    inventory,rows=workflow.literature_inventory(tmp_path)
    assert inventory["records"]==1 and inventory["sources_with_reviewed_local_claim"]==0
    claims,issues=workflow.audit_claims(tmp_path,rows,[])
    assert not issues and claims[0]["registered_source_ids"]==["PMID44","local"]
    (tmp_path/"literature/claim_support.csv").write_text(
        "source_id,claim,supported,location\nPMID44,Flagtest,True,p1\nlocal,Nextfixture,True,p1\n")
    assert evidence.build_index(tmp_path)["status"]=="ready"
    for alias,word in (("PMID44","Flagtest"),("local","Nextfixture")):
        hit=evidence.search_index(tmp_path,word,source_id=alias)["hits"][0]
        assert hit["publication_alerts"] and not hit["source_claim_supported"] and not hit["claim_supported"]


def test_alias_cannot_lend_its_digest_to_an_unbound_reading(tmp_path,search):
    old=stale_alias(tmp_path)
    row=core.json_read(old)[0]
    row.pop("fulltext_sha256")
    core.json_write(old,[row])
    core.json_write(old.parent/"records.json",[])
    search(article(),metadata(),body())
    info,_=workflow.literature_inventory(tmp_path)
    assert evidence.build_index(tmp_path)["status"]=="ready"
    hit=evidence.search_index(tmp_path,"article words")["hits"][0]
    assert (info["fulltext_read"],info["sources_with_reviewed_local_claim"],
            hit["fulltext_read"],hit["source_claim_supported"])==(0,0,False,False)
    # Even without a review matrix an identity or a sparse supplement cannot supply reading evidence.
    for source in ("manual","PMID44"):
        merged=contracts.merge_source(row,dict(source_id=source,pmid="44",fulltext_sha256=core.digest(old)))
        assert not contracts.source_state(merged,fetched=True).fulltext_read


@pytest.mark.parametrize("key", [dict(doi_or_pmid="44"), dict(source_id="PMID44"), dict(doi_or_pmid="10.1234/test")])
def test_legacy_article_identity_is_usable_without_repeating_it_as_a_separate_field(tmp_path, key):
    xml=tmp_path/"literature/fulltext/example.xml"
    xml.parent.mkdir(parents=True)
    xml.write_bytes(body().replace(b"</article-meta>",b'<article-id pub-id-type="doi">10.1234/test</article-id></article-meta>'))
    rec={"source_id":"local",**key,"fulltext_file":"fulltext/example.xml","fulltext_sha256":core.digest(xml)}
    for pmid in ("55","44"):
        core.json_write(tmp_path/"literature/publication_alerts.json",
                        [dict(source_id="notice",pmid=pmid,publication_alerts=["Correction"])])
        records,_=workflow.source_registry(tmp_path,initial=[rec])
        assert bool(records[rec["source_id"]].get("publication_alerts"))==(pmid=="44")
    with pytest.raises(ValueError,match="Conflicting|conflicts"):
        workflow.source_registry(tmp_path,initial=[dict(rec,pmid="55")])


def test_export_alias_resolution_matches_registry_without_merging_placeholders(tmp_path):
    path=tmp_path/"book.json"
    rows=[dict(source_id="a",title="Clock",doi_or_pmid="44"),
          dict(source_id="b",title="Clock",pmid="44",fulltext_read=True),
          dict(source_id="c",title="Clock",pmid="NA"),dict(source_id="d",title="Clock",pmid="NA")]
    core.json_write(path,rows)
    request=dict(schema_version=1,study_id=tmp_path.name,title="Book",evidence_class="DEMONSTRATION",bibliography="book.json",
                 inputs=[dict(path=path.name,sha256=core.digest(path))],citations=["b"],
                 document={"sections":[{"heading":"Sources","paragraphs":["Note {{cite:b}}."]}]})
    result=exports.preview_manuscript(tmp_path,request)
    assert [r["source_id"] for r in result["full_records"]]==["a","c","d"]
    assert not result["cited_records"][0]["fulltext_read"]


@pytest.mark.parametrize("source",["original","alias","unrelated"])
def test_bound_xml_and_custom_bibliography_aliases_can_veto_export_support(tmp_path,source):
    path=tmp_path/"literature/incoming/article.xml"
    path.parent.mkdir(parents=True)
    path.write_bytes(body())
    book=tmp_path/"literature/book.json"
    first=dict(source_id="manual",pmcid="PMC44",title="Clock",metadata_verified=True,fulltext_read=True,
               claim_supported=True,source_location="p1",fulltext_sha256=core.digest(path))
    core.json_write(book,[first,dict(source_id="other",pmcid="PMC44",title="Clock",doi="10.1234/dial")])
    notice={"original":dict(pmid="44"),"alias":dict(doi="10.1234/dial"),"unrelated":dict(pmid="55")}[source]
    core.json_write(book.parent/"publication_alerts.json",[dict(source_id="warning",**notice,publication_alerts=["Correction"])])
    request=dict(schema_version=1,study_id=tmp_path.name,title="Example",evidence_class="DEMONSTRATION",bibliography="literature/book.json",
                 inputs=[dict(path=f.relative_to(tmp_path).as_posix(),sha256=core.digest(f)) for f in (book,path)],
                 citations=["manual"],citation_evidence={"manual":dict(path="literature/incoming/article.xml",location="p1")},
                 document={"sections":[{"heading":"Sources","paragraphs":["Note {{cite:manual}}."]}]})
    preview=exports.preview_manuscript(tmp_path,request)["cited_records"][0]
    assert preview["fulltext_read"] and preview["claim_supported"]==(source=="unrelated")
    assert bool(preview["publication_alerts"])==(source!="unrelated")
    assert not preview.get("doi")


@pytest.mark.parametrize("paragraph",[True,False])
def test_review_can_connect_an_article_header_to_a_notice_without_lending_support(tmp_path,paragraph):
    book=stale_alias(tmp_path)
    lit=book.parent
    core.json_write(lit/"records.json",[])
    xml=lit/"fulltext/own.xml"
    xml.parent.mkdir()
    # Link PMCID only through the review and the second header.
    xml.write_bytes(body().replace(b'<article-id pub-id-type="pmcaid">44</article-id>',b""))
    core.json_write(book,[dict(core.json_read(book)[0],fulltext_file="fulltext/own.xml",fulltext_sha256=core.digest(xml))])
    (lit/"review_matrix.csv").write_text("source_id,pmid,doi\nmanual,44,10.1234/dial\n",encoding="utf8")
    text="<p>Another text</p>" if paragraph else "<table-wrap><p>Cell</p></table-wrap>"
    (xml.parent/"other.XML").write_text('<article><front><article-meta><article-id pub-id-type="doi">10.1234/dial</article-id>'
                 '<article-id pub-id-type="pmcid">PMC44</article-id></article-meta></front><body>'+text+'</body></article>',encoding="utf8")
    core.json_write(lit/"publication_alerts.json",[dict(source_id="notice",pmcid="PMC44",publication_alerts=["Correction"])])
    info=workflow.literature_inventory(tmp_path)[0]
    assert info["sources_with_reviewed_local_claim"]==0 and info["publication_alerts"]=={"manual":["Correction"]}
    result=evidence.build_index(tmp_path)
    if paragraph:
        assert result["status"]=="ready"
        hits=evidence.search_index(tmp_path,"article words")["hits"]
        assert hits
        for hit in hits:
            assert hit["publication_alerts"]==["Correction"] and not hit["source_claim_supported"]
    else:
        assert result["status"]=="failed"


@pytest.mark.parametrize("citation",["other","second","PMID44"])
def test_citing_a_secondary_alias_still_checks_its_own_review(tmp_path,citation):
    book=stale_alias(tmp_path)
    core.json_write(book.parent/"records.json",[])
    xml=book.parent/"fulltext/own.xml"
    xml.parent.mkdir()
    xml.write_bytes(body())
    core.json_write(book,[*core.json_read(book),dict(title="Fixture",source_id="other",aliases=["second","PMID44"],pmid="44")])
    request=dict(schema_version=1,study_id=tmp_path.name,title="Fixture",evidence_class="DEMONSTRATION",citations=[citation],
                 inputs=[dict(path=f.relative_to(tmp_path).as_posix(),sha256=core.digest(f)) for f in (book,xml)],
                 document={"sections":[{"heading":"Sources","paragraphs":["Note {{cite:"+citation+"}}."]}]},
                 citation_evidence={citation:dict(path="literature/fulltext/own.xml",location="p1",verification_status="claim_supported")})
    answer=exports.preview_manuscript(tmp_path,request)["cited_records"][0]
    assert not answer["fulltext_read"] and not answer["claim_supported"]


@pytest.mark.parametrize("initial",[{},dict(doi="10.1234/test")])
@pytest.mark.parametrize("supplement",[dict(pmid="44"),dict(aliases=["PMID44"])])
def test_later_identifier_cannot_lend_a_review_to_unmatched_source(tmp_path,supplement,initial):
    xml=tmp_path/"literature/fulltext/example.xml"
    xml.parent.mkdir(parents=True)
    xml.write_bytes(body())
    old=dict(source_id="clock",title="Clock",fulltext_read=True,claim_supported=True,source_location="p1",**initial,
             fulltext_file="fulltext/example.xml",fulltext_sha256=core.digest(xml))
    core.json_write(tmp_path/"literature/combined_records.json",[old])
    core.json_write(tmp_path/"literature/records.json",[dict(source_id="clock",title="Later",**supplement)])
    info=workflow.literature_inventory(tmp_path)[0]
    assert info["fulltext_downloaded"]==1 and info["fulltext_read"]==info["sources_with_reviewed_local_claim"]==0
    assert evidence.build_index(tmp_path)["status"]=="ready"
    hit=evidence.search_index(tmp_path,"Later")["hits"][0]
    assert not hit["fulltext_read"] and not hit["source_claim_supported"]


@pytest.mark.parametrize("mode",["first","last","live","borrowed","unrelated","bad_xml","other_conflict","other_location","agree","alias_location"])
def test_support_needs_a_frozen_identity_and_no_disagreement_about_the_same_text(tmp_path,mode):
    text=tmp_path/"literature/fulltext/own.xml"
    text.parent.mkdir(parents=True)
    text.write_bytes(body())
    primary=dict(source_id="manual",title="Clock",pmid="44",fulltext_file="fulltext/own.xml",
                 fulltext_sha256=core.digest(text),fulltext_read=True,claim_supported=True,source_location="p1")
    secondary=dict(primary,source_id="alias",claim_supported=mode=="agree")
    if mode=="alias_location":
        secondary["source_location"]="Ｐ １"
    if mode=="other_location":
        secondary["source_location"]="p2"
    book=tmp_path/"literature/records.json"
    rows=[primary]
    if mode in ("first","last","agree","other_location","alias_location"):
        rows=[secondary,primary] if mode=="last" else [primary,secondary]
    if mode in ("live","borrowed"):
        book=tmp_path/"book.json"
        if mode=="borrowed":
            primary.pop("pmid")
            secondary=dict(source_id="manual",aliases=["PMID44"],title="Updated record")
        core.json_write(tmp_path/"literature/records.json",[secondary])
    if mode=="bad_xml":
        text.with_name("extra.xml").write_bytes(b"<other/>")
    if mode=="other_conflict":
        for pmid in (55,66):
            text.with_name(f"extra{pmid}.xml").write_bytes(body(pmid).replace(b">44<",b">88<"))
    core.json_write(book,rows)
    request=dict(schema_version=1,study_id=tmp_path.name,title="Fixture",evidence_class="DEMONSTRATION",
                 bibliography=book.relative_to(tmp_path).as_posix(),citations=["manual"],
                 inputs=[dict(path=f.relative_to(tmp_path).as_posix(),sha256=core.digest(f)) for f in (book,text)],
                 document={"sections":[{"heading":"Sources","paragraphs":["Note {{cite:manual}}."]}]},
                 citation_evidence={"manual":dict(path="literature/fulltext/own.xml",location="p1",verification_status="claim_supported")})
    good=mode in ("unrelated","bad_xml","other_conflict","other_location","agree")
    assert exports.preview_manuscript(tmp_path,request)["cited_records"][0]["claim_supported"] is good
    request["review"]=dict(status="accepted",context="independent",reviewer="test_fixture",
                           content_sha256=exports.content_sha256(request))
    if good:
        assert exports.validate_manifest(tmp_path,request,"docx")["cited_records"][0]["claim_supported"]
    else:
        with pytest.raises(ValueError,match="citation support"):
            exports.validate_manifest(tmp_path,request,"docx")
    if mode in ("first","last","other_location","agree","alias_location"):
        assert workflow.literature_inventory(tmp_path)[0]["sources_with_reviewed_local_claim"]==int(good)
        assert evidence.build_index(tmp_path)["status"]=="ready"
        assert evidence.search_index(tmp_path,"Clock")["hits"][0]["source_claim_supported"] is good
    if mode in ("bad_xml","other_conflict"):
        assert evidence.build_index(tmp_path)["status"]=="failed"


@pytest.mark.parametrize("problem",["revoked","different_text","other_article","new_location","metadata_only","absent","none"])
def test_export_checks_exact_review_and_input(tmp_path,problem):
    old=stale_alias(tmp_path)
    lit=old.parent
    core.json_write(lit/"records.json",[])
    text=lit/"fulltext/PMC44.xml"
    text.parent.mkdir()
    raw=body(55) if problem=="other_article" else body()
    if problem=="different_text":
        raw=raw.replace(b"Own",b"Other")
    text.write_bytes(raw)
    row=core.json_read(old)[0]
    if problem=="other_article":
        row["fulltext_sha256"]=core.digest(text)
        core.json_write(old,[row])
    if problem in ("revoked","new_location"):
        (lit/"review_matrix.csv").write_text("source_id,pmid,fulltext_sha256,fulltext_read,claim_supported,evidence_location\n"
                +"manual,44,"+row["fulltext_sha256"]+(",False,False,p1\n" if problem=="revoked" else ",True,True,p2\n"))
    if problem=="revoked":
        assert workflow.literature_inventory(tmp_path)[0]["sources_with_reviewed_local_claim"]==0
    request=dict(schema_version=1,study_id=tmp_path.name,title="Example",evidence_class="DEMONSTRATION",
                 inputs=[dict(path=f.relative_to(tmp_path).as_posix(),sha256=core.digest(f)) for f in (old,text)],
                 citations=["manual"],citation_evidence={"manual":dict(
                    path="literature/combined_records.json" if problem=="metadata_only" else "literature/fulltext/PMC44.xml",
                    location="p1")},document={"sections":[{"heading":"Sources","paragraphs":["Note {{cite:manual}}."]}]})
    if problem=="absent":
        del request["citation_evidence"]
    mapping=exports.preview_manuscript(tmp_path,request)["citation_mapping"][0]
    assert mapping["claim_supported"] is (problem=="none")
    request["review"]=dict(status="accepted",context="independent",reviewer="test_fixture",
                           content_sha256=exports.content_sha256(request))
    if problem=="none":
        assert exports.validate_manifest(tmp_path,request,output_format="docx")["citation_mapping"][0]["claim_supported"]
        assert mapping["source_evidence"]["verification_status"]=="claim_supported"
        request.pop("review")
        request["citation_evidence"]["manual"]["verification_status"]="metadata_only"
        locator=exports.preview_manuscript(tmp_path,request)["citation_mapping"][0]["source_evidence"]
        assert locator["verification_status"]=="claim_supported" and locator["declared_verification_status"]=="metadata_only"
    elif problem=="absent":
        result=exports.validate_manifest(tmp_path,request,output_format="docx")
        for row in (result["citation_mapping"][0],result["cited_records"][0],result["full_records"][0]):
            assert not row["fulltext_read"] and not row["claim_supported"]
        assert result["citation_mapping"][0]["source_evidence"]["verification_status"]=="metadata_only"
    else:
        with pytest.raises(ValueError,match="citation|reading|support"):
            exports.validate_manifest(tmp_path,request,output_format="docx")


@pytest.mark.parametrize("notice",["doi","pmcid","unrelated"])
def test_retrieved_identifiers_survive_empty_refresh_only_to_check_conflicts_and_alerts(tmp_path,search,monkeypatch,notice):
    lit=tmp_path/"literature"
    lit.mkdir()
    xml=body().replace(b'<article-id pub-id-type="pmcaid">44</article-id>',b"")
    row=dict(source_id="PMID44",pmid="44",title="Neutral fixture",fulltext_sha256=hashlib.sha256(xml).hexdigest(),
             fulltext_read=True,claim_supported=True,evidence_location="p1")
    matrix=lit/"review_matrix.csv"
    with matrix.open("w",encoding="utf-8-sig",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
    search(article(),metadata(),xml)
    empty=Source({"esearchresult":{"count":"0","idlist":[]}})
    monkeypatch.setattr(literature,"session",lambda:empty)
    assert literature.search_literature(tmp_path,queries=["unrelated"])["records"]==0
    assert not literature._prior_reviews(matrix)[0]["PMID44"]["doi"]
    assert workflow.literature_inventory(tmp_path)[0]["records"]==0
    assert evidence.build_index(tmp_path)["status"]=="ready"
    target={"doi":dict(doi="10.1234/test"),"pmcid":dict(pmcid="PMC44"),"unrelated":dict(doi="10.1234/different")}[notice]
    core.json_write(lit/"publication_alerts.json",[dict(source_id="vendor",publication_alerts=["Correction"],**target)])
    assert evidence.index_status(tmp_path)["status"]=="stale"
    (lit/"claim_support.csv").write_text("source_id,claim,supported\nPMID44,Clockwork,True\n")
    for recover in (False,True):
        if recover:
            search(article(),metadata())
        records,_=workflow.source_registry(tmp_path,initial=[row])
        expected=["Correction"] if notice!="unrelated" else []
        assert records["PMID44"].get("publication_alerts",[])==expected
        assert evidence.build_index(tmp_path)["status"]=="ready"
        for term in ("Clockwork","Own article"):
            assert evidence.search_index(tmp_path,term)["hits"][0]["publication_alerts"]==expected
        if not recover:
            before={p:core.digest(p) for p in (matrix,lit/"records.json")}
            changed=article().replace(b"10.1234/test",b"10.1234/new")
            with pytest.raises(ValueError,match="Conflicting DOI"):
                search(changed,{"message":{"title":["Neutral fixture"],"DOI":"10.1234/new"}})
            assert all(core.digest(p)==h for p,h in before.items())


@pytest.mark.parametrize("bound",[False,True])
def test_refresh_does_not_retrofit_identifiers_onto_a_reading(tmp_path,search,bound):
    xml=(b'<article><front><article-meta><article-id pub-id-type="doi">10.1234/test</article-id>'
         b'</article-meta></front><body><p>Clockmaker</p></body></article>')
    search(article(),metadata(),xml)
    matrix=tmp_path/"literature/review_matrix.csv"
    previous,columns=literature._prior_reviews(matrix)
    row=previous["PMID44"]
    row.update(fulltext_read="True",claim_supported="True",evidence_location="p1")
    if not bound:
        row.pop("doi")
        columns.remove("doi")
    with matrix.open("w",encoding="utf-8-sig",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=columns)
        writer.writeheader()
        writer.writerow(row)
    for stage in range(3):
        if stage:
            search(article(),metadata())
        assert literature._prior_reviews(matrix)[0]["PMID44"].get("doi","")==row.get("doi","")
        assert core.json_read(matrix.parent/"records.json")[0]["doi"]=="10.1234/test"
        assert workflow.literature_inventory(tmp_path)[0]["sources_with_reviewed_local_claim"]==int(bound)
        assert evidence.build_index(tmp_path)["status"]=="ready"
        assert evidence.search_index(tmp_path,"Clockmaker")["hits"][0]["source_claim_supported"] is bound


@pytest.mark.parametrize("reader",[True,False])
def test_claim_hits_show_related_warnings_without_current_metadata(tmp_path,reader):
    lit=tmp_path/"literature"
    (lit/"fulltext").mkdir(parents=True)
    (lit/"fulltext/main.xml").write_bytes(body())
    if reader:
        (lit/"review_matrix.csv").write_text("source_id,pmid\ndial,44\n",encoding="utf8")
    core.json_write(lit/"publication_alerts.json",[dict(source_id="vendor",pmcid="PMC44",publication_alerts=["Correction"])])
    for name,word in [("manuscript/claim_evidence.csv","Manual"),("literature/claim_support.csv","Old")]:
        path=tmp_path/name
        path.parent.mkdir(exist_ok=True)
        path.write_text("source_id,claim,verification_status\n"+
                        "".join(f"{key},{word}{i},claim_supported\n" for i,key in enumerate(
                            ("PMID44","PMID:44","PMID55;PMID44","PMID55","44"))),encoding="utf8")
    assert evidence.build_index(tmp_path)["status"]=="ready"
    for term in ("Manual","Old"):
        for i in range(5):
            hit=evidence.search_index(tmp_path,term+str(i))["hits"][0]
            assert hit["publication_alerts"]==(["Correction"] if i<3 else [])
            assert hit["claim_status"]=="claim_supported" and not hit["source_claim_supported"] and not hit["claim_supported"]


def test_empty_refresh_keeps_legacy_alert_and_alias_without_a_positive_review(tmp_path,monkeypatch):
    lit=tmp_path/"literature"
    core.json_write(lit/"records.json",[
        dict(source_id="dial",aliases=["clock"],pmid="44",metadata_verified=True,
             title="Dial",claim_supported=True,publication_alerts=["Correction"]),
        dict(source_id="hand",aliases=["pointer"],publication_alerts=["Erratum"])])
    empty=Source({"esearchresult":{"count":"0","idlist":[]}})
    monkeypatch.setattr(literature,"session",lambda:empty)
    assert literature.search_literature(tmp_path,queries=["different subject"])["records"]==0
    seeds=[dict(source_id=k) for k in ("clock","pointer","bell")]
    records,_=workflow.source_registry(tmp_path,initial=seeds)
    assert [records[k].get("publication_alerts",[]) for k in ("clock","pointer","bell")]==[["Correction"],["Erratum"],[]]
    assert core.json_read(lit/"retrieved_ids.json")==[
        dict(source_id="dial",aliases=["clock"],pmid="44"),dict(source_id="hand",aliases=["pointer"])]
    assert not any(r.get("claim_supported") or r.get("metadata_verified") for r in records.values())


def test_unrelated_unknown_xml_encoding_is_local_to_the_index_error(tmp_path):
    stale_alias(tmp_path)
    path=tmp_path/"literature/fulltext/broken.xml"
    path.parent.mkdir()
    path.write_bytes(b'<?xml version="1.0" encoding="UTF-8-BOM"?><other/>')
    assert workflow.literature_inventory(tmp_path)[0]["records"]==1
    result=evidence.build_index(tmp_path)
    assert result["status"]=="failed" and any(i["path"].endswith("/broken.xml") for i in result["errors"])


def test_empty_current_results_keep_alerts_on_unregistered_xml_and_claims(tmp_path,search,monkeypatch):
    search(article(),metadata(),body())
    lit=tmp_path/"literature"
    matrix_claim(lit)
    search(article(relation="RetractionIn"),metadata())
    empty=Source({"esearchresult":{"count":"0","idlist":[]}})
    monkeypatch.setattr(literature,"session",lambda:empty)
    assert literature.search_literature(tmp_path,queries=["different subject"])["records"]==0
    matrix=lit/"review_matrix.csv"
    with matrix.open(encoding="utf-8-sig",newline="") as stream:
        review=next(csv.DictReader(stream))
    review.update(publication_alerts="",fulltext_fetched="True")
    with matrix.open("w",encoding="utf-8-sig",newline="") as stream:
        wr=csv.DictWriter(stream,fieldnames=list(review))
        wr.writeheader()
        wr.writerow(review)
    (lit/"claim_support.csv").write_text("source_id,claim,supported,location\nPMID44,Orphanclaim,True,p1\n")
    assert evidence.build_index(tmp_path)["status"]=="ready"
    hits=[evidence.search_index(tmp_path,q)["hits"][0] for q in ("Own article","Orphanclaim")]
    assert [h["publication_alerts"] for h in hits]==[["RetractionIn 99"]]*2
    assert not any(h["source_claim_supported"] or h["claim_supported"] for h in hits)
    assert workflow.literature_inventory(tmp_path)[0]["records"]==0
