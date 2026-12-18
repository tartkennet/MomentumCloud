"""First-original SEC 10-K selector for ROIC research. Standard library only.

Run with a complete set of SEC master index files for quarters intersecting
[signal day - 540 days, signal day), and a local official submissions.zip.
No quotes, credentials, ranking, orders or output file writes. By default
only coverage counts are printed. Explicit --receipts emits public SEC IDs;
never enable it in public CI when the input CIK set is private.
"""
import argparse
import collections
import datetime as dt
import hashlib
import gzip
import io
import json
from pathlib import Path
import re
import zipfile
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
FIELDS = ("accessionNumber", "filingDate", "reportDate", "acceptanceDateTime", "form", "primaryDocument")
ACC = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
DOC = re.compile(r"[A-Za-z0-9_.-]+\.(?:htm|html|txt)", re.I)
MAX_AGE = 540

class Unconfirmed(ValueError):
    """Missing or inconsistent evidence, distinct from an ineligible issuer."""

def date(value):
    out = dt.date.fromisoformat(value)
    if value != out.isoformat():
        raise ValueError("NONCANONICAL_DATE")
    return out

def quarter_window(signal):
    day = signal - dt.timedelta(days=MAX_AGE)
    result = []
    end = signal - dt.timedelta(days=1)
    year, quarter = day.year, (day.month + 2) // 3
    last = (end.year, (end.month + 2) // 3)
    while (year, quarter) <= last:
        result.append((year, quarter))
        year, quarter = (year + 1, 1) if quarter == 4 else (year, quarter + 1)
    return result

def master_records(raw, year, quarter, ciks, signal):
    result = []
    source = raw.decode("latin-1").splitlines()
    if "CIK|Company Name|Form Type|Date Filed|Filename" not in source:
        raise Unconfirmed("INDEX_HEADER")
    expected = f"/QTR{quarter}/"
    # The SEC file's own advertised canonical URL, where present, must match.
    for entry in source:
        if entry.startswith("Description:") and "QTR" in entry and expected not in entry:
            raise Unconfirmed("INDEX_SOURCE_QUARTER")
        vals = entry.split("|")
        if len(vals) != 5 or not vals[0].isdigit():
            continue
        cik, _, form, filed, path = vals
        day = date(filed)
        if (day.year, (day.month + 2) // 3) != (year, quarter):
            raise Unconfirmed("INDEX_ROW_QUARTER")
        if form != "10-K" or int(cik) not in ciks or not 1 <= (signal - day).days <= MAX_AGE:
            continue
        match = re.fullmatch(r"edgar/data/([0-9]+)/([0-9-]+)\.txt", path)
        if not match or int(match[1]) != int(cik) or not ACC.fullmatch(match[2]):
            raise Unconfirmed("INDEX_IDENTITY")
        result.append((int(cik), match[2], filed))
    return result

def rows_from(columns):
    if any(not isinstance(columns.get(key), list) for key in FIELDS):
        raise Unconfirmed("SUBMISSION_COLUMNS")
    lengths = {len(columns[key]) for key in FIELDS}
    if len(lengths) != 1:
        raise Unconfirmed("MISALIGNED_SUBMISSION_COLUMNS")
    yield from zip(*(columns[key] for key in FIELDS))

def select_first_original(root, indexed, signal, read_history=lambda name: None):
    """Choose original accepted first for newest fiscal period, validating all index evidence."""
    if not indexed:
        return None
    if len(dict(indexed)) != len(indexed):
        raise Unconfirmed("DUPLICATE_INDEX_ACCESSION")
    try:
        filings = root["filings"]
        found = {}
        expected = dict(indexed)
        oldest, latest = min(map(date, expected.values())), max(map(date, expected.values()))
        sources = [filings["recent"]]
        for historical in filings["files"]:
            if date(historical["filingTo"]) < oldest or date(historical["filingFrom"]) > latest:
                continue
            name = historical["name"]
            if not re.fullmatch(r"CIK[0-9]{10}-submissions-[0-9]+\.json", name):
                raise Unconfirmed("HISTORICAL_MEMBER_IDENTITY")
            if int(name[3:13]) != int(root["cik"]):
                raise Unconfirmed("HISTORICAL_MEMBER_CIK")
            if (source := read_history(name)) is None:
                raise Unconfirmed("HISTORICAL_MEMBER_MISSING")
            sources.append(source)
        first = {}
        for source in sources:
            for accession, filed, period, stamp, form, doc in rows_from(source):
                if form != "10-K" or not 1 <= (signal - date(filed)).days <= MAX_AGE:
                    if accession in expected:
                        raise Unconfirmed("WRONG_FORM_OR_FILING_DATE")
                    continue
                if accession not in expected:
                    raise Unconfirmed("SUBMISSION_ABSENT_FROM_QUARTER_INDEX")
                if filed != expected[accession] or not ACC.fullmatch(accession) or not DOC.fullmatch(doc):
                    raise Unconfirmed("ACCESSION_DATE_OR_PRIMARY_DOCUMENT_MISMATCH")
                accepted = dt.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                if accepted.utcoffset() is None:
                    raise Unconfirmed("NO_ACCEPTANCE_TIMEZONE")
                report, accept_day = date(period), accepted.astimezone(NY).date()
                if not report <= accept_day <= date(filed) < signal:
                    raise Unconfirmed("INVALID_REPORT_OR_ACCEPTANCE_DATE")
                if accession in found:
                    raise Unconfirmed("DUPLICATE_SUBMISSION_ACCESSION")
                found[accession] = True
                if (signal - report).days > MAX_AGE:
                    continue
                receipt = {"cik": f'{int(root["cik"]):010d}', "accession": accession, "form": form,
                           "period_end": period, "filed_day": filed,
                           "accepted_at": accepted.astimezone(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                           "official_document": f"https://www.sec.gov/Archives/edgar/data/{int(root['cik'])}/{accession.replace('-', '')}/{doc}"}
                if report not in first or accepted < first[report][0]:
                    first[report] = (accepted, receipt)
                elif first[report][0] == accepted:
                    raise Unconfirmed("AMBIGUOUS_FIRST_ORIGINAL")
        if set(found) != set(expected):
            raise Unconfirmed("MISSING_INDEXED_ORIGINAL")
        return first[max(first)][1] if first else None
    except (KeyError, AttributeError, TypeError) as err:
        raise Unconfirmed("SUBMISSION_DOCUMENT_SHAPE") from err

def self_test():
    sig = date("2026-12-18")
    a,b,c,d = [f"0000000001-26-00000{i}" for i in range(1,5)]
    def mk(items):
        return {key: list(z) for key, z in zip(FIELDS, zip(*items))}
    def make_row(acc,filed,report,form="10-K"):
        return (acc,filed,report,filed+"T20:01:00Z",form,"annual.htm")
    older = make_row(a,"2026-01-15","2025-11-30")
    first = make_row(b,"2026-12-10","2026-10-31")
    later = make_row(c,"2026-12-17","2026-10-31")
    amendment = make_row(d,"2026-12-17","2026-10-31","10-K/A")
    newer = make_row("0000000001-26-000005","2026-12-18","2026-11-30")
    indexes = [(r[0],r[1]) for r in (older, first, later)]
    root = {"cik":1,"filings":{"recent":mk([newer,amendment,later,first,older]),"files":[]}}
    assert select_first_original(root,indexes,sig)["accession"] == b
    assert quarter_window(sig) == [(2025,2),(2025,3),(2025,4),(2026,1),(2026,2),(2026,3),(2026,4)]
    def reject(expected, root, index, history=lambda name: None):
        try:
            select_first_original(root,index,sig,history)
        except Unconfirmed as exc:
            assert str(exc) == expected, str(exc)
        else:
            raise AssertionError(expected)
    reject("SUBMISSION_ABSENT_FROM_QUARTER_INDEX",root,indexes[1:])
    reject("WRONG_FORM_OR_FILING_DATE",root,indexes+[(d,amendment[1])])
    reject("DUPLICATE_INDEX_ACCESSION",root,indexes+[indexes[0]])
    reject("MISSING_INDEXED_ORIGINAL",root,indexes+[("0000000001-26-000006","2026-12-12")])
    history = {"name":"CIK0000000001-submissions-001.json","filingFrom":"2026-01-01","filingTo":"2026-02-01"}
    root["filings"] = {"recent":mk([later,first]),"files":[history]}
    reject("HISTORICAL_MEMBER_MISSING",root,indexes)
    assert select_first_original(root,indexes,sig,lambda _:mk([older]))["accession"]==b
    root["filings"] = {"recent":mk([later[:3]+("2026-12-17T20:01:00",)+later[4:],first,older]),"files":[]}
    reject("NO_ACCEPTANCE_TIMEZONE",root,indexes)
    stale=make_row(a,"2026-01-15","2025-01-01")
    root["filings"] = {"recent":mk([stale]),"files":[]}
    assert select_first_original(root,[(a,stale[1])],sig) is None
    print("9 selector tests passed", flush=True)

def main(args):
    signal = date(args.signal)
    ciks = set()
    for line in Path(args.ciks).read_text().splitlines():
        if line.strip():
            if not re.fullmatch(r"[0-9]{1,10}",line.strip()) or int(line)<=0:
                raise ValueError("INVALID_CIK")
            ciks.add(int(line))
    indexed = collections.defaultdict(list)
    index_digests = {}
    for year, quarter in quarter_window(signal):
        path = Path(args.master_dir) / f"{year}-QTR{quarter}-master.idx"
        if not path.is_file():
            path = path.with_suffix(".gz")
        if path.stat().st_size > 160_000_000:
            raise Unconfirmed("BOUNDED_MASTER_FILE_SIZE")
        payload = path.read_bytes()
        if path.suffix == ".gz":
            with gzip.GzipFile(fileobj=io.BytesIO(payload)) as source:
                raw = source.read(160_000_001)
            if len(raw) > 160_000_000:
                raise Unconfirmed("BOUNDED_DECOMPRESSED_MASTER_SIZE")
        else:
            raw = payload
        index_digests[path.name] = hashlib.sha256(payload).hexdigest()
        for cik, accession, filed in master_records(raw,year,quarter,ciks,signal):
            indexed[cik].append((accession,filed))
    counts = collections.Counter()
    recs = []
    with zipfile.ZipFile(args.submissions_zip) as archive:
        members = collections.Counter(archive.namelist())
        def read(name):
            if members[name] > 1:
                raise Unconfirmed("DUPLICATE_SUBMISSION_ZIP_MEMBER")
            try:
                entry = archive.getinfo(name)
            except KeyError:
                return None
            if entry.file_size > 32_000_000:
                raise Unconfirmed("BOUNDED_MEMBER_SIZE")
            return json.loads(archive.read(entry))
        for cik in sorted(ciks):
            try:
                if not indexed[cik]:
                    counts["NO_INDEXED_ORIGINAL_IN_WINDOW"] += 1
                    continue
                filename = f"CIK{cik:010d}.json"
                root = read(filename)
                if root is None or int(root["cik"]) != cik:
                    raise Unconfirmed("SUBMISSION_CIK_NOT_VERIFIED")
                rec = select_first_original(root,indexed[cik],signal,read)
                counts["ORIGINAL_SELECTED" if rec else "NO_FISCALLY_FRESH_ORIGINAL"] += 1
                if rec and args.receipts:
                    recs.append(rec)
            except (Unconfirmed, ValueError, TypeError, KeyError) as exc:
                counts[str(exc) if isinstance(exc,Unconfirmed) else "INVALID_DOCUMENT"] += 1
    print(json.dumps({"signal_fixture":signal.isoformat(),"ciks_count":len(ciks),"coverage":dict(counts),
                      "master_index_sha256":index_digests,
                      **({"public_sec_receipts":recs} if args.receipts else {})},sort_keys=True))

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--signal")
    p.add_argument("--master-dir")
    p.add_argument("--submissions-zip")
    p.add_argument("--ciks")
    p.add_argument("--receipts",action="store_true")
    p.add_argument("--self-test",action="store_true")
    a=p.parse_args()
    if a.self_test:self_test()
    elif not all((a.signal,a.master_dir,a.submissions_zip,a.ciks)):p.error("missing required inputs")
    else:main(a)
