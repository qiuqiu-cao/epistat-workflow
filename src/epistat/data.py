from __future__ import annotations
from datetime import datetime
import io
from pathlib import Path
import pandas as pd
import pyreadstat
import requests
from .contracts import RawDownloadReceipt
from .core import digest, json_read, json_write, now

NHANES_BASE = "https://wwwn.cdc.gov/Nchs/Data/Nhanes/Public/2015/DataFiles/"

def decode_xpt(content):
    if not content.startswith(b"HEADER RECORD"):
        raise ValueError("Expected SAS XPORT data; server returned HTML or another format")
    try:
        # ReadStat preserves IBM-float zeros. Current pandas' XPORT conversion
        # can turn 0 into 2**-260, which incorrectly passes positive-weight tests.
        frame, metadata = pyreadstat.read_xport(io.BytesIO(content))
        return frame
    except Exception as exc:
        raise ValueError(f"Invalid SAS XPORT data: {exc}") from exc

def merge_tables(demo, bpx, bmx):
    for table in [demo, bpx, bmx]:
        if table.SEQN.isna().any() or table.SEQN.duplicated().any():
            raise ValueError("SEQN must be unique and non-missing in every NHANES file")
    data = demo[["SEQN", "RIDSTATR", "RIDAGEYR", "RIAGENDR", "WTMEC2YR", "SDMVPSU", "SDMVSTRA"]].merge(
        bpx[["SEQN", "BPXSY1", "BPXSY2", "BPXSY3"]], on="SEQN", how="left", validate="one_to_one").merge(
        bmx[["SEQN", "BMXBMI"]], on="SEQN", how="left", validate="one_to_one")
    readings = data[["BPXSY1", "BPXSY2", "BPXSY3"]].where(lambda x: x > 0)
    out = pd.DataFrame({"id": data.SEQN.astype(int), "x": data.BMXBMI, "y": readings.mean(axis=1),
                        "z": data.RIDAGEYR, "sex": data.RIAGENDR - 1, "weight": data.WTMEC2YR,
                        "stratum": data.SDMVSTRA, "psu": data.SDMVPSU})
    return out.loc[(data.RIDSTATR == 2) & (out.weight > 0)].copy()

TABLES = ("DEMO_I", "BPX_I", "BMX_I")


def verified_table(target, record):
    """Check the local receipt and parse the actual bytes. No claim of provider authentication."""
    name = target.stem
    try:
        if name not in TABLES or not isinstance(record, dict) or target.is_symlink():
            raise ValueError("Unexpected raw input")
        receipt = RawDownloadReceipt(record["url"], record["downloaded_at"], record["sha256"], record["format"],
                                     f"data/raw/{target.name}", record["bytes"], record["documentation"],
                                     read_only_enforced=record.get("read_only_enforced", False),
                                     is_simulated_fallback=record.get("is_simulated_fallback", False))
        stamp = datetime.fromisoformat(receipt.downloaded_at)
        if (stamp.tzinfo is None or stamp > datetime.now(stamp.tzinfo)
                or receipt.source_url != NHANES_BASE + name + ".xpt"
                or receipt.data_dictionary_path != NHANES_BASE + name + ".htm"
                or receipt.file_format != "SAS XPORT" or type(receipt.bytes_size) is not int
                or receipt.bytes_size != target.stat().st_size or digest(target) != receipt.sha256):
            raise ValueError("Unexpected receipt")
        table = decode_xpt(target.read_bytes())
        if type(record["rows"]) is not int or record["rows"] != len(table) or not len(table):
            raise ValueError("Unexpected row count")
        return table
    except (ValueError, TypeError, KeyError, OSError, OverflowError) as exc:
        raise ValueError(f"Raw file lacks matching provenance or changed: {name}. Preserve and verify.") from exc


def prepare_nhanes(study, config):
    if config["nhanes"]["cycle"] != "2015-2016":
        raise ValueError("v1 NHANES adapter supports 2015-2016 only")
    age = config["nhanes"]["adult_min_age"]
    if type(age) is not int or not 0 <= age <= 80:
        raise ValueError("Age must be an integer within the released age range")
    raw = study / "data/raw"
    manifest_file = raw / "download_manifest.json"
    manifest = json_read(manifest_file) if manifest_file.exists() else {"files": {}}
    if manifest.get("is_simulated_fallback", False) is not False:
        raise ValueError("Invalid raw manifest: simulated fallback")
    records = manifest["files"]
    if not isinstance(records, dict) or records.keys() - set(TABLES):
        raise ValueError("Unexpected NHANES receipt list")
    tables = {}
    for name in TABLES:
        target = raw / f"{name}.xpt"
        if target.exists() or name in records:
            tables[name] = verified_table(target, records.get(name))
    for name in TABLES:
        target = raw / f"{name}.xpt"
        if name not in tables:
            url = NHANES_BASE + name + ".xpt"
            response = requests.get(url, timeout=60)
            response.raise_for_status()
            content = response.content
            table = decode_xpt(content)
            temporary = target.with_suffix(".part")
            temporary.write_bytes(content)
            temporary.replace(target)
            sha = digest(target)
            receipt = RawDownloadReceipt(
                source_url=url,
                downloaded_at=now(),
                sha256=sha,
                file_format="SAS XPORT",
                local_path=target.relative_to(study).as_posix(),
                bytes_size=len(content),
                data_dictionary_path=NHANES_BASE + name + ".htm",
            )
            manifest["files"][name] = {"url": receipt.source_url, "documentation": receipt.data_dictionary_path,
                                       "downloaded_at": receipt.downloaded_at, "sha256": receipt.sha256,
                                       "bytes": receipt.bytes_size, "rows": len(table), "format": receipt.file_format}
            json_write(manifest_file, manifest)
            tables[name] = table
    data = merge_tables(tables["DEMO_I"], tables["BPX_I"], tables["BMX_I"])
    data["eligible"] = (data.z >= age) & data.y.notna()
    processed = study / "data/processed/nhanes_2015_2016.csv"
    data.to_csv(processed, index=False, encoding="utf-8")
    adults = data[data.z >= age]
    audit = {"created_at": now(), "cycle": "2015-2016", "reader": "pyreadstat/ReadStat",
             "zero_mec_weights_raw": int((tables["DEMO_I"].WTMEC2YR == 0).sum()), "examined_positive_weight": len(data),
             "adult_examined": len(adults), "bmi_missing_adults": int(adults.x.isna().sum()),
             "sbp_missing_adults": int(adults.y.isna().sum()), "adult_observed_bmi_sbp": int(adults[["x", "y"]].notna().all(axis=1).sum()),
             "analysis_domain_n": int(data.eligible.sum()), "psu_count_full_design": len(data[["stratum", "psu"]].drop_duplicates()),
             "strata_count_full_design": int(data.stratum.nunique()), "processed_sha256": digest(processed),
             "adult_min_age": age,
             "target": f"Participants aged >={age} with observed SBP; missing BMI handled by the compared workflows. Not a causal estimand.",
             "sbp_definition": "Mean of positive available BPXSY1/2/3 (mmHg); a transparent demonstration rule, not a clinical diagnosis.",
             "weight": "WTMEC2YR", "domain_variance": "Construct full RIDSTATR=2, positive-MEC-weight design, then subset adult observed-SBP domain."}
    json_write(study / "data/processed/nhanes_audit.json", audit)
    (study / "data/processed/data_dictionary.csv").write_text(
        f"field,source,meaning,unit\nid,SEQN,Respondent identifier,ID\nx,BMXBMI,Body mass index,kg/m2\ny,BPXSY1 BPXSY2 BPXSY3,Mean available positive systolic BP,mmHg\nz,RIDAGEYR,Age topcoded at 80,years\nsex,RIAGENDR minus 1,0 male 1 female,category\nweight,WTMEC2YR,Two-year MEC examination weight,weight\nstratum,SDMVSTRA,Masked stratum,category\npsu,SDMVPSU,Masked PSU within stratum,category\neligible,derived,Age >={age} with observed SBP,boolean\n", encoding="utf-8")
    return processed, audit
