#!/usr/bin/env python3
"""Evidence graph + literature-based discovery for the FMF pyrin engine.

  python3 graph.py corpus     # fetch the FMF/pyrin literature: abstracts, authors, MeSH, citations
  python3 graph.py claims     # entities, atomic claims (subject-relation-object), polarity, systems
  python3 graph.py lineage    # who built on whom: claim-level lineage from citations and dates
  python3 graph.py discover   # bridges (Swanson ABC), single-lab claims, model gaps, contradictions, islands
  python3 graph.py page       # render out/graph/index.html
  python3 graph.py all        # everything above (+ fulltext, snapshot)
  python3 graph.py refresh    # weekly: new papers, full texts, discoveries, export unverified units
  python3 graph.py rebuild    # after verifying: import verdicts, recompute, snapshot diff, page

Reads engine.py's outputs (data/claims.csv, data/notes_sources.csv, data/candidates_pubmed.csv) and,
if present, curation/findings.json. Writes only data/graph/ and out/graph/. Standard library only.
Everything automatic here is a lead generator: relations and polarity are pattern-matched from abstracts.
"""
import csv, hashlib, json, math, os, re, sys, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from datetime import date

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
G = os.path.join(DATA, "graph")
OUT = os.path.join(ROOT, "out", "graph")
ENT = json.load(open(os.path.join(ROOT, "config", "entities.json")))
EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
UA = {"User-Agent": "fmf-pyrin-engine-graph/1.0 (personal literature review)"}
os.makedirs(G, exist_ok=True)


# ---------------------------------------------------------------- io helpers

def http(url, data=None, tries=5):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers=UA)
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(3 * (i + 1))


def ncbi(path, post=False, **params):
    if os.environ.get("NCBI_API_KEY"):
        params["api_key"] = os.environ["NCBI_API_KEY"]
    time.sleep(0.12 if "api_key" in params else 0.38)
    body = urllib.parse.urlencode(params, doseq=True)
    if post:
        return http(EUTILS + path, data=body.encode())
    return http(EUTILS + path + "?" + body)


def esearch_ids(term, retmax=10000):
    ids, start, count = [], 0, 0
    while True:
        r = jl(ncbi("esearch.fcgi", db="pubmed", term=term, retmode="json", retmax=min(retmax, 9999), retstart=start))["esearchresult"]
        ids += r.get("idlist", [])
        count = count if start else int(r.get("count", 0))
        start += 9999
        if start >= min(count, retmax):
            return ids, count


def ecount(term):
    r = jl(ncbi("esearch.fcgi", db="pubmed", term=term, retmode="json", retmax=0))["esearchresult"]
    return int(r.get("count", 0))


def jl(raw):
    return json.loads(raw, strict=False)


def load(name, default=None):
    p = os.path.join(G, name)
    return json.load(open(p)) if os.path.exists(p) else default


def save(name, obj):
    with open(os.path.join(G, name), "w") as f:
        json.dump(obj, f, ensure_ascii=False)


def read_csv(path):
    return list(csv.DictReader(open(path, newline=""))) if os.path.exists(path) else []


# ---------------------------------------------------------------- corpus

def parse_pubmed_xml(raw):
    recs = {}
    root = ET.fromstring(raw)
    for art in root.findall("PubmedArticle"):
        mc = art.find("MedlineCitation")
        pmid = mc.findtext("PMID")
        a = mc.find("Article")
        title = "".join(a.find("ArticleTitle").itertext()) if a.find("ArticleTitle") is not None else ""
        abst = []
        for t in a.findall("Abstract/AbstractText"):
            lab = t.get("Label")
            txt = "".join(t.itertext()).strip()
            abst.append((lab + ": " if lab else "") + txt)
        yr = a.findtext("Journal/JournalIssue/PubDate/Year") or (a.findtext("Journal/JournalIssue/PubDate/MedlineDate") or "")[:4]
        if not yr:
            yr = art.findtext("PubmedData/History/PubMedPubDate[@PubStatus='pubmed']/Year") or ""
        authors = []
        for au in a.findall("AuthorList/Author"):
            ln, ini = au.findtext("LastName"), au.findtext("Initials")
            if ln:
                authors.append(f"{ln} {ini or ''}".strip())
            elif au.findtext("CollectiveName"):
                authors.append(au.findtext("CollectiveName"))
        doi = next((e.text for e in art.findall("PubmedData/ArticleIdList/ArticleId") if e.get("IdType") == "doi"), "") or ""
        recs[pmid] = {
            "pmid": pmid, "year": int(yr) if yr.isdigit() else None, "title": title.strip(),
            "abstract": " ".join(abst), "journal": a.findtext("Journal/ISOAbbreviation") or a.findtext("Journal/Title") or "",
            "authors": authors, "doi": doi.lower(),
            "pubtypes": [p.text for p in a.findall("PublicationTypeList/PublicationType")],
            "mesh": [m.findtext("DescriptorName") for m in mc.findall("MeshHeadingList/MeshHeading")],
            "chemicals": [c.findtext("NameOfSubstance") for c in mc.findall("ChemicalList/Chemical")],
            "refs": [r.text for r in art.findall("PubmedData/ReferenceList/Reference/ArticleIdList/ArticleId[@IdType='pubmed']") if r.text],
        }
    return recs


def efetch(pmids, have=None, cache=None):
    have = have if have is not None else {}
    todo = [p for p in pmids if p not in have]
    for i in range(0, len(todo), 100):
        try:
            raw = ncbi("efetch.fcgi", post=True, db="pubmed", id=",".join(todo[i:i + 100]), retmode="xml")
            have.update(parse_pubmed_xml(raw))
        except Exception as e:  # skip a bad batch; the next run retries it (records are cached)
            print(f"\n  efetch batch {i} failed: {e!r}")
        if cache and i % 1000 == 0:  # only the corpus fetch checkpoints to disk
            save(cache, have)
        print(f"  efetch {min(i + 100, len(todo))}/{len(todo)}", end="\r", flush=True)
    print()
    return have


def elink_citedin(pmids):
    """PubMed 'cited in' links (PMC-derived). Returns {pmid: [citing pmids]}."""
    out = {}
    for i in range(0, len(pmids), 40):
        chunk = pmids[i:i + 40]
        try:
            r = jl(ncbi("elink.fcgi", post=True, dbfrom="pubmed", db="pubmed", linkname="pubmed_pubmed_citedin",
                        id=chunk, retmode="json"))
        except Exception as e:  # leave this chunk unlinked; a later run retries it
            print(f"\n  elink chunk {i} failed: {e!r}")
            continue
        for p in chunk:
            out.setdefault(p, [])
        for ls in r.get("linksets", []):
            src = str(ls["ids"][0])
            for ldb in ls.get("linksetdbs", []):
                out[src] = [str(x) for x in ldb.get("links", [])]
        print(f"  elink {min(i + 40, len(pmids))}/{len(pmids)}", end="\r", flush=True)
    print()
    return out


def corpus():
    """Corpus = every PubMed record for the A-literature (pyrin / MEFV / FMF) + every PMID the notes cite
    + every engine search hit. Citation edges come from PubMed reference lists and 'cited in' links."""
    ids, count = [], ecount(ENT["A_query"])
    for lo, hi in ((1800, 2005), (2006, 2014), (2015, 2020), (2021, 3000)):  # esearch pages stop at 9,999
        part, n = esearch_ids(f"({ENT['A_query']}) AND {lo}:{hi}[dp]")
        ids += part
    notes = [r["pmid"] for r in read_csv(os.path.join(DATA, "notes_sources.csv")) if r["pmid"]]
    hits = [r["pmid"] for r in read_csv(os.path.join(DATA, "candidates_pubmed.csv"))]
    allids = sorted(set(ids) | set(notes) | set(hits), key=int)
    print(f"corpus: A-literature {count} records; +notes/hits -> {len(allids)}")
    recs = load("records.json", {})
    recs = efetch(allids, recs, cache="records.json")
    cited = load("citedin.json", {})
    todo = [p for p in allids if p not in cited]
    if todo:
        got = elink_citedin(todo)
        cited.update(got)  # chunks that failed stay missing and are retried next run
    save("records.json", recs)
    save("citedin.json", cited)
    # in-corpus citation edges: (citing -> cited)
    inset = set(recs)
    edges = set()
    for p, r in recs.items():
        for ref in r["refs"]:
            if ref in inset:
                edges.add((p, ref))
    for p, cs in cited.items():
        for c in cs:
            if c in inset:
                edges.add((c, p))
    save("citations.json", sorted(edges))
    print(f"corpus: {len(recs)} records with {sum(bool(r['abstract']) for r in recs.values())} abstracts; "
          f"{len(edges)} in-corpus citation edges")


# ---------------------------------------------------------------- claims

ENTS = [(e["id"], e, re.compile(e["rx"], re.I)) for e in ENT["entities"]]
SYS = [(s["id"], re.compile(s["rx"], re.I)) for s in ENT["systems"]]
MECH_NODES = {"N1", "N2", "N3", "N4", "N6"}  # where "more pyrin-specific than colchicine" can live
EBY = {e["id"]: e for e in ENT["entities"]}
REL = [("phosphorylates", r"phosphorylat"),
       ("requires", r"requir|depend|necessary|essential|needed|indispensable"),
       ("inhibits", r"inhibit|block|suppress|prevent|abrogat|attenuat|reduc|decreas|impair|abolish|antagoni|diminish|dampen|lower|inactivat|restrain"),
       ("activates", r"activat|induc|trigger|promot|increas|enhanc|drive|stimulat|elevat|upregulat|caus|potentiat"),
       ("binds", r"bind|interact|associat\w* with|recruit|complex with|colocali")]
REL = [(n, re.compile(r"\b\w*(?:" + rx + r")\w*", re.I)) for n, rx in REL]
NEG = re.compile(r"\b(not|no|neither|nor|fail\w*|without|independent(?:ly)?|dispensable|unaffected|unchanged|cannot|unable|lack\w*|absence)\b", re.I)
HEDGE = re.compile(r"\b(may|might|could|suggest\w*|propos\w*|hypothes\w*|possibl\w*|potential\w*|likely|speculat\w*)\b", re.I)
OPPOSITE = {"activates": "inhibits", "inhibits": "activates"}
# "X inhibitor reduces Y" / "X-deficient mice lack Y": a loss-of-function modifier right after the subject flips the sense
LOF = re.compile(r"^[\s\-/]*(?:inflammasome\s+|protein\s+|gene\s+)?(?:inhibit\w*|blockade|block\w*|antagonis\w*|deficien\w*|knock-?outs?|knockdown|silenc\w*|-/-|null|delet\w*|loss|ablat\w*|depletion)\b", re.I)
REVERSE = re.compile(r"^[\s\-/]*(?:dependent|dependence)\b", re.I)  # "X-dependent Y" = Y requires X
PYRIN_DOC = {"pyrin", "MEFV", "FMF", "PAAND", "M694V", "M680I", "V726A", "E148Q", "S242R"}


def sentences(text):
    return [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z(\[])", text) if len(s) > 20]


def find_ents(s):
    hits = []
    for eid, e, rx in ENTS:
        m = rx.search(s)
        if m:
            hits.append((m.start(), m.end(), eid))
    hits.sort()
    # drop overlaps (keep the earlier/longer match)
    out, last = [], -1
    for a, b, eid in hits:
        if a >= last:
            out.append((a, b, eid))
            last = b
    return out


def group_of(rec):
    return (rec["authors"][-1] if rec["authors"] else "?").split()[0]  # last author surname = the lab


def parse_sentence(s):
    """Return (subj, rel, obj, negated) tuples asserted by one sentence."""
    out = []
    ents = find_ents(s)
    for i in range(len(ents)):
        for j in range(i + 1, min(i + 3, len(ents))):
            a, b = ents[i], ents[j]
            if a[2] == b[2]:
                continue
            between = s[a[1]:b[0]]
            if len(between) > 140:
                continue
            subj, obj, off = a[2], b[2], 0
            lof = LOF.match(between)
            if REVERSE.match(between):
                name, m, subj, obj = "requires", REVERSE.match(between), b[2], a[2]
            else:
                rest = between[lof.end():] if lof else between
                off = lof.end() if lof else 0
                rel = next(((n, m) for n, rx in REL for m in [rx.search(rest)] if m), None)
                if not rel:
                    continue
                name, m = rel
                if lof and name in OPPOSITE:
                    name = OPPOSITE[name]
                if re.match(r"\s+(?:\w+\s+)?by\b", rest[m.end():]):  # passive: "X is inhibited by Y"
                    subj, obj = obj, subj
            if EBY[obj]["cat"] == "drug" and EBY[subj]["cat"] != "drug" and name != "binds":
                continue  # "IL-1 blockade in colchicine-resistant ..." style mis-parses
            out.append((subj, name, obj, bool(NEG.search(between[:off + m.end()]))))
    return out


def ev_id(key, pmid, s):
    return hashlib.sha1(f"{key}|{pmid}|{s}".encode()).hexdigest()[:12]


def claims():
    recs = load("records.json")
    ft = load("fulltext.json", {})
    agg = {}
    doc_ents, doc_sys = {}, {}
    for pmid, r in recs.items():
        text = (r["title"] + ". " + r["abstract"]).strip()
        doc_ents[pmid] = sorted({eid for _, _, eid in find_ents(text)} | {eid for eid, e, rx in ENTS if rx.search(text)})
        doc_sys[pmid] = [sid for sid, rx in SYS if rx.search(text)]
        if not PYRIN_DOC & set(doc_ents[pmid]):
            continue  # NLRP3 papers match "pyrin" only via "pyrin domain"; keep them for citations, not claims
        sents = sentences(text)
        units = [(s, "abstract", si >= len(sents) - 2 or s.upper().startswith("CONCLUSION")) for si, s in enumerate(sents)]
        units += [(u["s"], "full text · " + u["sec"], False) for u in ft.get(pmid, {}).get("sents", [])]
        for s, src, concl in units:
            for subj, name, obj, neg in parse_sentence(s):
                key = f"{subj}|{name}|{obj}"
                c = agg.setdefault(key, {"key": key, "subj": subj, "rel": name, "obj": obj, "support": [], "negate": []})
                ev = {"id": ev_id(key, pmid, s[:420]), "pmid": pmid, "year": r["year"], "group": group_of(r),
                      "hedged": bool(HEDGE.search(s)), "concl": concl, "src": src, "s": s[:420], "sys": doc_sys[pmid]}
                (c["negate"] if neg else c["support"]).append(ev)
    agg = apply_verification(agg)
    # dedupe one record per pmid per side
    for c in agg.values():
        for side in ("support", "negate"):
            seen, keep = set(), []
            for ev in sorted(c[side], key=lambda e: (not e["concl"], e["src"] != "abstract", e["hedged"])):
                if ev["pmid"] not in seen:
                    seen.add(ev["pmid"])
                    keep.append(ev)
            c[side] = sorted(keep, key=lambda e: (e["year"] or 0, e["pmid"]))
        c["n"] = len(c["support"]) + len(c["negate"])
        c["groups"] = sorted({e["group"] for e in c["support"]})
        c["nv"] = sum(1 for e in c["support"] + c["negate"] if e.get("v"))
        c["nconf"] = sum(1 for e in c["support"] + c["negate"] if e.get("dr") == "confirmed")
        c["nodes"] = sorted({EBY[x]["node"] for x in (c["subj"], c["obj"]) if EBY[x]["node"]})
        c["mech"] = bool(set(c["nodes"]) & MECH_NODES) and "FMF" not in (c["subj"], c["obj"])
        ys = [e["year"] for e in c["support"] + c["negate"] if e["year"]]
        c["first"], c["last"] = (min(ys), max(ys)) if ys else (None, None)
        c["systems"] = sorted({s for e in c["support"] for s in e["sys"]})

    # link the notes' claims and the curated findings to entity pairs
    notes = read_csv(os.path.join(DATA, "claims.csv"))
    npm = {r["key"]: r["pmid"] for r in read_csv(os.path.join(DATA, "notes_sources.csv"))}
    notes_pmids = {p for p in npm.values() if p}
    notes_pairs = defaultdict(list)
    for nc in notes:
        es = sorted({eid for _, _, eid in find_ents(nc["claim"])})
        for x in es:
            for y in es:
                if x < y:
                    notes_pairs[(x, y)].append(nc["id"])
    for c in agg.values():
        pair = tuple(sorted((c["subj"], c["obj"])))
        c["notes_claims"] = notes_pairs.get(pair, [])[:8]
        c["notes_cites"] = sum(e["pmid"] in notes_pmids for e in c["support"] + c["negate"])
    curated = []
    fp = os.path.join(ROOT, "curation", "findings.json")
    if os.path.exists(fp):
        try:
            cur = json.load(open(fp))
            curated = cur.get("findings", cur) if isinstance(cur, dict) else cur
        except Exception:
            curated = []
    save("claims.json", sorted(agg.values(), key=lambda c: -c["n"]))
    save("docs.json", {"ents": doc_ents, "sys": doc_sys})
    save("notes_link.json", {"notes": [{"id": n["id"], "claim": n["claim"], "keys": n["source_keys"], "nodes": n["nodes"],
                                        "ev": n["evidence_types"], "dates": n["source_dates"]} for n in notes],
                             "notes_pmids": sorted(notes_pmids), "curated": curated if isinstance(curated, list) else []})
    mech = [c for c in agg.values() if c["mech"]]
    print(f"claims: {len(agg)} subject-relation-object claims ({len(mech)} on mechanism nodes N1-N4/N6) "
          f"from {len(recs)} records; {len(notes)} notes claims linked; {len(curated) if isinstance(curated, list) else 0} curated findings")


# ---------------------------------------------------------------- full text

SKIP_SEC = re.compile(r"method|material|experimental procedure|statistic|reagent|supplement|acknowledg|funding|author|conflict|abbreviation|data availab|reference|ethic", re.I)
CITE_NOISE = re.compile(r"\s*[\[(](?:\d+(?:[-–,]\s*\d+)*|refs?\.?[^)\]]*)[\])]")


def parse_pmc(raw):
    """PMC efetch XML -> {pmcid: [{sec, s}]} for sentences with >= 2 pathway entities, methods excluded."""
    out = {}
    root = ET.fromstring(raw)
    for art in root.iter("article"):
        pmcid = next((e.text for e in art.iter("article-id") if e.get("pub-id-type") in ("pmc", "pmcid")), None)
        body = art.find("body")
        if pmcid is None or body is None:
            continue
        keep = []

        def walk(node, title):
            for ch in node:
                if ch.tag == "sec":
                    t = (ch.findtext("title") or "").strip()
                    if SKIP_SEC.search(t):
                        continue
                    walk(ch, t or title)
                elif ch.tag == "p":
                    txt = CITE_NOISE.sub("", " ".join("".join(ch.itertext()).split()))
                    for s in sentences(txt):
                        if len(find_ents(s)) >= 2:
                            keep.append({"sec": (title or "body")[:60], "s": s[:600]})
        walk(body, "")
        out[pmcid.replace("PMC", "")] = keep
    return out


def fulltext():
    """Full texts (PMC open access + author manuscripts) for the pyrin papers that touch mechanism nodes."""
    recs = load("records.json")
    docs = load("docs.json")
    ft = load("fulltext.json", {})
    target = sorted(p for p, es in docs["ents"].items()
                    if PYRIN_DOC & set(es) and any(EBY[e]["node"] in MECH_NODES for e in es))
    todo = [p for p in target if p not in ft]
    # PMID -> PMCID
    conv = {}
    for i in range(0, len(todo), 180):
        r = jl(http("https://www.ncbi.nlm.nih.gov/pmc/utils/idconv/v1.0/?" + urllib.parse.urlencode(
            {"ids": ",".join(todo[i:i + 180]), "format": "json", "tool": "fmf-pyrin-engine", "email": "none@example.org"})))
        for rec in r.get("records", []):
            if rec.get("pmcid"):
                conv[str(rec["pmid"])] = rec["pmcid"].replace("PMC", "")
        time.sleep(0.4)
    for p in todo:
        if p not in conv:
            ft[p] = {"pmcid": None, "sents": []}
    have = [p for p in todo if p in conv]
    back = {v: k for k, v in conv.items()}
    for i in range(0, len(have), 15):
        ids = [conv[p] for p in have[i:i + 15]]
        try:
            got = parse_pmc(ncbi("efetch.fcgi", post=True, db="pmc", id=",".join(ids), retmode="xml"))
        except Exception as e:
            print(f"\n  pmc batch {i} failed: {e!r}")
            continue
        for pmcid in ids:
            ft[back[pmcid]] = {"pmcid": "PMC" + pmcid, "sents": got.get(pmcid, []), "ok": pmcid in got and bool(got[pmcid])}
        if i % 150 == 0:
            save("fulltext.json", ft)
        print(f"  pmc {min(i + 15, len(have))}/{len(have)}", end="\r", flush=True)
    print()
    save("fulltext.json", ft)
    n_ok = sum(1 for p in target if ft.get(p, {}).get("ok"))
    print(f"fulltext: {len(target)} pyrin mechanism papers; {sum(1 for p in target if ft.get(p, {}).get('pmcid'))} in PMC; "
          f"{n_ok} full texts parsed; {sum(len(ft[p]['sents']) for p in target if p in ft)} entity-pair sentences")



# ---------------------------------------------------------------- verification

VDIR = os.path.join(G, "verify")
VERDICTS = {"correct", "wrong_direction", "wrong_relation", "negated", "not_asserted", "misidentified_entity"}


def apply_verification(agg):
    """Re-file evidence according to verdicts in data/graph/verified.json.
    correct -> kept, marked v; wrong_direction / wrong_relation -> moved to the corrected claim; negated -> moved to negate;
    not_asserted / misidentified_entity -> dropped. 'extra' relations a verifier found are added as verified evidence."""
    V = load("verified.json", {})
    if not V:
        return agg
    # Blind second reads of accepted verdicts (data/graph/audit/double_read.json). Evidence no second reader
    # accepted keeps its sentence but loses verified status, so detectors, which use verified evidence only, skip it.
    DR = load("audit/double_read.json", {}).get("units", {})
    out = {}

    def put(key, side, ev):
        subj, rel, obj = key.split("|")
        if subj not in EBY or obj not in EBY or rel not in dict(REL):
            return
        c = out.setdefault(key, {"key": key, "subj": subj, "rel": rel, "obj": obj, "support": [], "negate": []})
        c[side].append(ev)

    for key, c in agg.items():
        for side in ("support", "negate"):
            for ev in c[side]:
                v = V.get(ev["id"])
                if not v:
                    put(key, side, ev)
                    continue
                verdict = v.get("verdict")
                ev = {**ev, "v": verdict, "vsys": v.get("system", "")}
                if verdict == "correct":
                    tier = DR.get(ev["id"], {}).get("tier")
                    if tier:
                        ev["dr"] = tier
                    if tier in ("rejected_by_both", "one_read_rejects"):
                        ev["v"] = ""
                    put(key, side, ev)
                elif verdict == "negated":
                    put(key, "negate" if side == "support" else "support", ev)
                elif verdict in ("wrong_direction", "wrong_relation") and v.get("corrected"):
                    put(v["corrected"], "negate" if v.get("corrected_negated") else "support", ev)
                for x in v.get("extra", []) or []:
                    put(x, "support", {**ev, "id": ev_id(x, ev["pmid"], ev["s"]), "v": "extracted"})
    return out


def vexport(per_batch=140):
    """Write unverified evidence units to data/graph/verify/batch_NN.json, highest-priority claims first."""
    cl = load("claims.json")
    dis = load("discoveries.json", {})
    V = load("verified.json", {})
    lead_keys = set()
    for c in dis.get("single_lab", []) + dis.get("model_gaps", []):
        for e in c["support"] + c["negate"]:
            lead_keys.add(e.get("id"))
    for x in dis.get("contradictions", []):
        for c in (x["a"], x["b"]):
            for e in (c or {}).get("support", []) + (c or {}).get("negate", []):
                lead_keys.add(e.get("id"))
    units = []
    for c in cl:
        if not c["mech"]:
            continue
        evs = [(e, "support") for e in c["support"]] + [(e, "negate") for e in c["negate"]]
        evs.sort(key=lambda t: (t[0]["id"] not in lead_keys, t[0]["src"] != "abstract"))
        cap = 6 if any(e["id"] in lead_keys for e, _ in evs) else (4 if c["n"] >= 2 else 1)
        for e, side in evs[:cap]:
            if e["id"] in V:
                continue
            pri = 0 if e["id"] in lead_keys else (1 if c["n"] >= 2 else 2)
            units.append({"id": e["id"], "pri": pri, "claim": f"{c['subj']} {c['rel']} {c['obj']}", "key": c["key"],
                          "parsed_as": "negated" if side == "negate" else "asserted", "pmid": e["pmid"], "where": e["src"], "sentence": e["s"]})
    units.sort(key=lambda u: u["pri"])
    os.makedirs(VDIR, exist_ok=True)
    for f in os.listdir(VDIR):
        if f.startswith("batch_"):
            os.remove(os.path.join(VDIR, f))
    n = 0
    for i in range(0, len(units), per_batch):
        n += 1
        json.dump(units[i:i + per_batch], open(os.path.join(VDIR, f"batch_{n:02d}.json"), "w"), ensure_ascii=False, indent=0)
    print(f"vexport: {len(units)} unverified units in {n} batches (priority 0: {sum(u['pri'] == 0 for u in units)}, "
          f"1: {sum(u['pri'] == 1 for u in units)}, 2: {sum(u['pri'] == 2 for u in units)}); {len(V)} already verified")


def vimport():
    """Merge verifier outputs data/graph/verify/out_*.json into verified.json (validated)."""
    V = load("verified.json", {})
    ids = set()
    for f in os.listdir(VDIR):
        if f.startswith("batch_"):
            ids |= {u["id"] for u in json.load(open(os.path.join(VDIR, f)))}
    added = bad = 0
    for f in sorted(os.listdir(VDIR)):
        if not f.startswith("out_"):
            continue
        try:
            rows = json.load(open(os.path.join(VDIR, f)))
        except Exception as e:
            print(f"  {f}: unreadable ({e})")
            continue
        for r in rows:
            if r.get("verdict") not in VERDICTS or not r.get("id"):
                bad += 1
                continue
            if r.get("corrected") and len(r["corrected"].split("|")) != 3:
                r["corrected"] = None
            r["extra"] = [x for x in (r.get("extra") or []) if len(x.split("|")) == 3]
            r["date"] = date.today().isoformat()
            V[r["id"]] = {k: r.get(k) for k in ("verdict", "corrected", "corrected_negated", "system", "extra", "note", "date")}
            added += 1
    save("verified.json", V)
    print(f"vimport: {added} verdicts merged ({bad} rejected); {len(V)} total verified units")



# ---------------------------------------------------------------- lineage

def main_path(nodes, edges, years):
    """Search Path Count main-path analysis (Hummon & Doreian 1989) on a citation DAG.
    edges: (cited -> citing), oldest first. Returns the key-route path and edge SPC weights."""
    out, inn = defaultdict(list), defaultdict(list)
    for u, v in edges:
        out[u].append(v)
        inn[v].append(u)
    order = sorted(nodes, key=lambda p: (years.get(p) or 0, int(p)))
    nminus = {}
    for p in order:  # paths from any source to p
        nminus[p] = sum(nminus[u] for u in inn[p]) or 1
    nplus = {}
    for p in reversed(order):  # paths from p to any sink
        nplus[p] = sum(nplus[v] for v in out[p]) or 1
    spc = {(u, v): nminus[u] * nplus[v] for u, v in edges}
    if not spc:
        return [], {}
    u, v = max(spc, key=spc.get)
    path = [u, v]
    while out[path[-1]]:  # extend forward
        path.append(max(out[path[-1]], key=lambda w: spc[(path[-1], w)]))
    while inn[path[0]]:  # extend backward
        path.insert(0, max(inn[path[0]], key=lambda w: spc[(w, path[0])]))
    total = max(spc.values())
    return path, {f"{a}>{b}": round(s / total, 4) for (a, b), s in spc.items()}


def lineage():
    recs = load("records.json")
    cites = load("citations.json", [])
    docs = load("docs.json")
    cl = load("claims.json")
    years = {p: r["year"] for p, r in recs.items()}
    # orient citations oldest -> newest, drop impossible/cyclic edges
    dag = set()
    for citing, cited in cites:
        yc, yd = years.get(citing) or 0, years.get(cited) or 0
        if (yd, int(cited)) < (yc, int(citing)):
            dag.add((cited, citing))
    indeg = Counter(v for v, _ in dag)  # times cited in-corpus
    lit = {
        "mechanism": {p for p, es in docs["ents"].items() if "pyrin" in es and any(EBY[e]["node"] in MECH_NODES and e != "pyrin" for e in es)},
        "treatment": {p for p, es in docs["ents"].items() if "FMF" in es and any(EBY[e]["cat"] == "drug" for e in es)},
        "genetics": {p for p, es in docs["ents"].items() if "FMF" in es and any(EBY[e]["cat"] == "variant" for e in es)},
    }
    paths = {}
    for name, sub in lit.items():
        e = [(u, v) for u, v in dag if u in sub and v in sub]
        nodes = {x for ed in e for x in ed}
        path, w = main_path(nodes, e, years)
        top = sorted(w.items(), key=lambda kv: -kv[1])[:120]
        paths[name] = {"path": path, "n_docs": len(sub), "n_edges": len(e),
                       "papers": [{"pmid": p, "year": years.get(p), "title": recs[p]["title"], "group": group_of(recs[p]),
                                   "cited": indeg.get(p, 0), "ents": docs["ents"].get(p, [])} for p in path],
                       "key_edges": top}
    # claim lineage: claim Y builds on claim X if a paper asserting Y cites a paper asserting X (shared entity, X earlier)
    by_pmid = defaultdict(set)
    strong = [c for c in cl if c["mech"] and len(c["support"]) >= 2]
    for c in strong:
        for e in c["support"]:
            by_pmid[e["pmid"]].add(c["key"])
    ck = {c["key"]: c for c in strong}
    builds = Counter()
    for u, v in dag:  # v (newer) cites u (older)
        for y in by_pmid.get(v, ()):
            for x in by_pmid.get(u, ()):
                if x != y and set(x.split("|")[::2]) & set(y.split("|")[::2]) and (ck[x]["first"] or 0) <= (ck[y]["first"] or 0):
                    builds[(x, y)] += 1
    claim_edges = [{"from": x, "to": y, "w": w} for (x, y), w in builds.most_common(400)]
    # entity emergence: first year each entity co-occurs with pyrin/FMF, and its recent growth
    emerg = []
    for eid in EBY:
        ys = [years[p] for p, es in docs["ents"].items() if eid in es and ("pyrin" in es or "FMF" in es or "MEFV" in es) and years.get(p)]
        if len(ys) < 3:
            continue
        hist = Counter(ys)
        recent = sum(v for y, v in hist.items() if y >= 2023)
        prior = sum(v for y, v in hist.items() if 2017 <= y <= 2022)
        emerg.append({"id": eid, "node": EBY[eid]["node"], "cat": EBY[eid]["cat"], "first": min(ys), "n": len(ys),
                      "first_pmid": min((p for p, es in docs["ents"].items() if eid in es and ("pyrin" in es or "FMF" in es or "MEFV" in es) and years.get(p) == min(ys)), key=int),
                      "hist": sorted(hist.items()), "growth": round((recent / 3.8) / max(prior / 6, 0.5), 2)})
    save("lineage.json", {"paths": paths, "claim_edges": claim_edges, "emergence": sorted(emerg, key=lambda e: e["first"]),
                          "indeg": {p: n for p, n in indeg.items() if n >= 3}})
    print(f"lineage: {len(dag)} oriented citation edges; main paths: " +
          ", ".join(f"{k} {len(v['path'])} papers/{v['n_docs']} docs" for k, v in paths.items()) +
          f"; {len(claim_edges)} claim-to-claim lineage edges")


# ---------------------------------------------------------------- discover

ALIASES = {"N-(1,2,3,5,6,7-hexahydro-S-indacen-4-ylcarbamoyl)-4-(2-hydroxy-2-propanyl)-2-furansulfonamide": "MCC950 (NLRP3 inhibitor)",
           "N-acetyl-tyrosyl-valyl-alanyl-aspartyl chloromethyl ketone": "Ac-YVAD-cmk (caspase-1 inhibitor, research tool)",
           "benzyloxycarbonylvalyl-alanyl-aspartyl fluoromethyl ketone": "Z-VAD-fmk (pan-caspase inhibitor, research tool)",
           "1-(5-Isoquinolinesulfonyl)-2-Methylpiperazine": "H-7 (broad kinase inhibitor, research tool)",
           "N-(2-(4-bromocinnamylamino)ethyl)-5-isoquinolinesulfonamide": "H-89 (PKA inhibitor, research tool)"}


def bridges():
    """Swanson ABC: A = pyrin/FMF literature, B = a pathway mechanism, C = chemicals studied with B outside A.
    A lead is a C strongly tied to B that has (almost) never been written about together with A."""
    A, AS = ENT["A_query"], ENT["A_strict"]
    stop = set(ENT["chem_stoplist"]) | {e["id"] for e in ENT["entities"]}
    cache = load("bridge_cache.json", {"chem": {}, "count": {}, "top": {}})
    leads = []
    for e in ENT["entities"]:
        if "bridge" not in e:
            continue
        B = e["bridge"]
        if B not in cache["chem"]:
            ids, nB = esearch_ids(f"({B}) NOT {A}", retmax=600)
            recs = efetch(ids, {})
            cache["chem"][B] = {"nB": nB, "chems": Counter(c for r in recs.values() for c in set(r["chemicals"]))}
            save("bridge_cache.json", cache)
        nB = cache["chem"][B]["nB"]
        chems = [(c, n) for c, n in Counter(cache["chem"][B]["chems"]).most_common(80)
                 if c not in stop and n >= 3 and not re.search(r"protein|receptor|kinases?\b|peptide|antibod|RNA|DNA|interleukin|enzyme|factor|ases?\b|myosin|actin|integrin|actomyosin|tubulin|histone|chain|subunit|complex|channel", c, re.I)][:22]
        for c, freq in chems:
            cq = f"\"{c}\"[nm] OR \"{c}\"[mh] OR \"{c}\"[tiab]"
            for k, q in (("AS", f"({AS}) AND ({cq})"), ("BC", f"({B}) AND ({cq})"), ("C", cq)):
                ck = k + "::" + B + "::" + c
                if ck not in cache["count"]:
                    cache["count"][ck] = ecount(q)
            nAC, nBC, nC = (cache["count"][f"{k}::{B}::{c}"] for k in ("AS", "BC", "C"))
            if nAC <= 3 and nBC >= 3:
                tk = "S::" + B + "::" + c
                if tk not in cache["top"]:
                    ids, _ = esearch_ids(f"({B}) AND ({cq})", retmax=3)
                    cache["top"][tk] = ids[:3]
                    if nAC:
                        a_ids, _ = esearch_ids(f"({AS}) AND ({cq})", retmax=3)
                        cache["top"][tk + "::A"] = a_ids
                spec = nBC / max(nC, 1)
                leads.append({"B": e["id"], "node": e["node"], "C": c, "nAC": nAC, "nBC": nBC, "nC": nC, "nB": nB,
                              "score": round(math.log1p(nBC) * (spec ** 0.5) / (1 + nAC), 4),
                              "bc_pmids": cache["top"][tk], "ac_pmids": cache["top"].get(tk + "::A", [])})
        save("bridge_cache.json", cache)
        print(f"  bridges: {e['id']} done ({len(chems)} chemicals checked)")
    # titles for the evidence PMIDs
    need = sorted({p for l in leads for p in l["bc_pmids"] + l["ac_pmids"]})
    t = efetch(need, {})
    notes_txt = " ".join(open(os.path.join(DATA, "notes", f), encoding="utf-8", errors="ignore").read()
                         for f in os.listdir(os.path.join(DATA, "notes")) if f.endswith((".js", ".html"))).lower()
    for l in leads:
        name = ALIASES.get(l["C"], l["C"])
        l["label"] = name
        word = re.split(r"[\s,(]", name.lower())[0]
        l["in_notes"] = len(word) >= 5 and re.search(r"\b" + re.escape(word) + r"\b", notes_txt) is not None
        l["bc_papers"] = [{"pmid": p, "year": t[p]["year"], "title": t[p]["title"]} for p in l["bc_pmids"] if p in t]
        l["ac_papers"] = [{"pmid": p, "year": t[p]["year"], "title": t[p]["title"]} for p in l["ac_pmids"] if p in t]
    return sorted(leads, key=lambda l: -l["score"])


def discover():
    recs = load("records.json")
    cl = load("claims.json")
    lin = load("lineage.json")
    cites = load("citations.json", [])
    docs = load("docs.json")
    indeg = Counter(cited for _, cited in cites)
    mech = [c for c in cl if c["mech"]]

    # pair-level view: robust to relation-parsing errors. A pair counts if it touches the pyrin-specific
    # upstream (N1-N3, pyrin itself) and neither side is a disease or phenotype.
    review = {p for p, r in recs.items() if {"Review", "Systematic Review", "Meta-Analysis"} & set(r["pubtypes"])}
    upstream = {e for e, x in EBY.items() if x["node"] in {"N1", "N2", "N3"}} | {"pyrin"}
    skipcat = {"disease", "phenotype"}
    pairs = {}
    verified_mode = bool(load("verified.json", {}))
    if verified_mode:  # once verdicts exist, detectors only trust verifier-confirmed evidence
        cl = [{**c, "support": [e for e in c["support"] if e.get("v")], "negate": [e for e in c["negate"] if e.get("v")]} for c in cl]
        for c in cl:
            c["groups"] = sorted({e["group"] for e in c["support"]})
            c["n"] = len(c["support"]) + len(c["negate"])
        cl = [c for c in cl if c["n"]]
        mech = [c for c in cl if c["mech"]]
    for c in cl:
        x, y = sorted((c["subj"], c["obj"]))
        if not ({x, y} & upstream) or EBY[x]["cat"] in skipcat or EBY[y]["cat"] in skipcat:
            continue
        P = pairs.setdefault((x, y), {"subj": x, "obj": y, "rels": Counter(), "support": {}, "negate": {}})
        P["rels"][c["rel"]] += len(c["support"])
        for side in ("support", "negate"):
            for e in c[side]:
                P[side].setdefault(e["pmid"], e)
    pair_claims = []
    for (x, y), P in pairs.items():
        sup = sorted(P["support"].values(), key=lambda e: (e["year"] or 0))
        neg = sorted(P["negate"].values(), key=lambda e: (e["year"] or 0))
        ys = [e["year"] for e in sup + neg if e["year"]]
        prim = [e for e in sup if e["pmid"] not in review]
        pair_claims.append({
            "key": f"{x}|{'/'.join(r for r, _ in P['rels'].most_common(2))}|{y}", "subj": x, "obj": y,
            "rel": "/".join(r for r, _ in P["rels"].most_common(2)), "support": sup, "negate": neg,
            "n": len(sup) + len(neg), "groups": sorted({e["group"] for e in prim}), "prim": prim,
            "first": min(ys) if ys else None, "last": max(ys) if ys else None,
            "systems": sorted({s for e in sup for s in e["sys"]}),
            "nodes": sorted({EBY[z]["node"] for z in (x, y) if EBY[z]["node"]}),
            "notes_claims": [], "notes_cites": 0, "mech": True})
    notes_pm = set(load("notes_link.json")["notes_pmids"])
    by_pair = {tuple(sorted((c["subj"], c["obj"]))): c for c in cl}
    for pc in pair_claims:
        pc["notes_cites"] = sum(e["pmid"] in notes_pm for e in pc["support"] + pc["negate"])
        pc["notes_claims"] = (by_pair.get((pc["subj"], pc["obj"])) or {}).get("notes_claims", [])

    # 1. single-lab, load-bearing: every primary (non-review) abstract linking the pair comes from one group
    single = []
    for c in pair_claims:
        if len(c["groups"]) == 1 and not c["negate"]:
            load_ = sum(indeg.get(e["pmid"], 0) for e in c["prim"])
            if load_ >= 10:
                single.append({**c, "load": load_})
    single.sort(key=lambda c: -c["load"])

    # 2. model-system gaps: shown in mice / cell lines, never in human primary cells or patients, never with M694V
    gaps = []
    for c in pair_claims:
        if len(c["prim"]) < 2:
            continue
        sy = {s for e in c["prim"] for s in e["sys"]}
        human = bool(sy & {"human primary cells", "patients (clinical)"})
        m694 = any("M694V" in docs["ents"].get(e["pmid"], []) for e in c["prim"])
        if not human or not m694:
            gaps.append({**c, "human": human, "m694v": m694})
    gaps.sort(key=lambda c: (c["human"], c["m694v"], -len(c["prim"])))

    # 3. contradictions between pathway entities (diseases/phenotypes excluded: those are mostly parsing noise)
    contra = []
    byk = {c["key"]: c for c in cl}
    ok = lambda c: EBY[c["subj"]]["cat"] not in skipcat and EBY[c["obj"]]["cat"] not in skipcat
    med = lambda evs: sorted(e["year"] or 0 for e in evs)[len(evs) // 2] if evs else None
    for c in cl:
        if not ok(c):
            continue
        if c["support"] and c["negate"] and (len(c["support"]) + len(c["negate"])) >= 3:
            contra.append({"type": "affirmed vs negated", "a": c, "b": None, "strength": min(len(c["support"]), len(c["negate"])),
                           "years": [med(c["support"]), med(c["negate"])]})
        if c["rel"] == "activates":
            o = byk.get(f"{c['subj']}|inhibits|{c['obj']}")
            if o and len(c["support"]) >= 2 and len(o["support"]) >= 2:
                contra.append({"type": "activates vs inhibits", "a": c, "b": o, "strength": min(len(c["support"]), len(o["support"])),
                               "years": [med(c["support"]), med(o["support"])]})
    contra.sort(key=lambda x: -x["strength"])

    # 4. citation islands: pathway-node literatures that rarely cite each other
    node_docs = defaultdict(set)
    for p, es in docs["ents"].items():
        for e in es:
            if EBY[e]["node"]:
                node_docs[EBY[e]["node"]].add(p)
    for p, es in docs["ents"].items():
        if "MKD" in es or "geranylgeranylation" in es:
            node_docs["MKD/mevalonate"].add(p)
        if "FMF" in es and any(EBY[e]["cat"] == "drug" for e in es):
            node_docs["FMF clinical"].add(p)
    names = sorted(node_docs)
    E = len(cites) or 1
    tot = len(recs)
    mat, islands = {}, []
    for a in names:
        for b in names:
            if a >= b:
                continue
            A_, B_ = node_docs[a] - node_docs[b], node_docs[b] - node_docs[a]
            obs = sum(1 for u, v in cites if (u in A_ and v in B_) or (u in B_ and v in A_))
            exp = 2 * E * (len(A_) / tot) * (len(B_) / tot)
            lift = obs / exp if exp else 0
            mat[f"{a}|{b}"] = {"obs": obs, "exp": round(exp, 1), "lift": round(lift, 2)}
            if len(A_) >= 40 and len(B_) >= 40:
                islands.append({"a": a, "b": b, "na": len(A_), "nb": len(B_), "obs": obs, "exp": round(exp, 1), "lift": round(lift, 2)})
    mid = sorted(i["lift"] for i in islands)[len(islands) // 2] if islands else 1
    for i in islands:  # relative to the typical pair: citations cluster by topic, so raw lifts are all < 1
        i["rel"] = round(i["lift"] / mid, 2) if mid else 0
    islands.sort(key=lambda x: x["lift"])

    # 5. emerging topics (fast recent growth in the pyrin/FMF literature)
    emerging = sorted([e for e in lin["emergence"] if e["n"] >= 8], key=lambda e: -e["growth"])[:15]

    br = bridges()
    trim = lambda c: {k: c[k] for k in ("key", "subj", "rel", "obj", "n", "groups", "first", "last", "systems", "nodes", "notes_claims", "notes_cites")} | {
        "support": c["support"][:6], "negate": c["negate"][:6]}
    save("discoveries.json", {
        "generated": date.today().isoformat(),
        "bridges": br[:80],
        "single_lab": [trim(c) | {"load": c["load"]} for c in single[:60]],
        "model_gaps": [trim(c) | {"human": c["human"], "m694v": c["m694v"]} for c in gaps[:80]],
        "contradictions": [{"type": x["type"], "strength": x["strength"], "years": x["years"], "a": trim(x["a"]), "b": trim(x["b"]) if x["b"] else None} for x in contra[:50]],
        "islands": islands, "matrix": mat, "emerging": emerging,
    })
    print(f"discover: {len(br)} bridge leads, {len(single)} single-lab load-bearing claims, {len(gaps)} model-system gaps, "
          f"{len(contra)} contradictions, {len(islands)} literature pairs scored")


# ---------------------------------------------------------------- snapshots and "what changed"

SNAP = os.path.join(G, "snapshots")


def snapshot():
    """Freeze today's state, then diff it against the most recent earlier snapshot -> changes.json."""
    recs = load("records.json")
    docs = load("docs.json")
    cl = load("claims.json")
    dis = load("discoveries.json")
    V = load("verified.json", {})
    pyrin_docs = sorted(p for p, es in docs["ents"].items() if PYRIN_DOC & set(es))
    snap = {"date": date.today().isoformat(), "papers": pyrin_docs, "n_records": len(recs), "n_verified": len(V),
            "claims": {c["key"]: [len(c["support"]), len(c["negate"]), c.get("nv", 0)] for c in cl if c["mech"]},
            "bridges": {f"{b['B']}::{b['C']}": {"nAC": b["nAC"], "score": b["score"], "label": b.get("label", b["C"])} for b in dis["bridges"]},
            "single": [c["key"] for c in dis["single_lab"]], "gaps": [c["key"] for c in dis["model_gaps"]],
            "contra": [x["a"]["key"] + (" vs " + x["b"]["key"] if x["b"] else "") for x in dis["contradictions"]]}
    os.makedirs(SNAP, exist_ok=True)
    json.dump(snap, open(os.path.join(SNAP, snap["date"] + ".json"), "w"))
    prev = sorted(f for f in os.listdir(SNAP) if f.endswith(".json") and f[:10] < snap["date"])
    if not prev:
        save("changes.json", {"baseline": snap["date"], "since": None, "items": []})
        print(f"snapshot: baseline {snap['date']} ({len(pyrin_docs)} pyrin papers, {len(snap['claims'])} mechanism claims)")
        return
    old = json.load(open(os.path.join(SNAP, prev[-1])))
    items = []
    newp = sorted(set(snap["papers"]) - set(old["papers"]), key=lambda p: -(recs[p]["year"] or 0))
    for p in newp[:60]:
        r = recs[p]
        items.append({"kind": "new paper", "pmid": p, "year": r["year"], "text": r["title"],
                      "ents": [e for e in docs["ents"][p] if EBY[e]["node"] in MECH_NODES][:6]})
    for k, (ns, nn, nv) in snap["claims"].items():
        o = old["claims"].get(k)
        if o is None and ns >= 1:
            items.append({"kind": "new claim", "key": k, "text": k.replace("|", " "), "n": ns})
        elif o and ns - o[0] >= 2:
            items.append({"kind": "claim strengthened", "key": k, "text": f"{k.replace('|', ' ')}: {o[0]} → {ns} supporting sources", "n": ns})
        elif o and nn > o[1]:
            items.append({"kind": "claim challenged", "key": k, "text": f"{k.replace('|', ' ')}: negations {o[1]} → {nn}", "n": nn})
    for k, b in snap["bridges"].items():
        o = old["bridges"].get(k)
        if o and o["nAC"] == 0 and b["nAC"] > 0:
            items.append({"kind": "bridge crossed", "key": k, "text": f"{k.split('::')[0]} × {b['label']}: first pyrin/FMF paper(s) appeared ({b['nAC']})"})
        elif not o:
            items.append({"kind": "new bridge", "key": k, "text": f"{k.split('::')[0]} × {b['label']} (A–C = {b['nAC']})"})
    for k in old["bridges"]:
        if k not in snap["bridges"]:
            items.append({"kind": "bridge dropped", "key": k, "text": k.replace("::", " × ")})
    for name, label in (("single", "single-lab claim"), ("gaps", "model-system gap"), ("contra", "contradiction")):
        for k in set(snap[name]) - set(old[name]):
            items.append({"kind": "new " + label, "key": k, "text": k.replace("|", " ")})
        for k in set(old[name]) - set(snap[name]):
            items.append({"kind": label + " resolved", "key": k, "text": k.replace("|", " ")})
    save("changes.json", {"baseline": None, "since": old["date"], "date": snap["date"], "items": items,
                          "counts": dict(Counter(i["kind"] for i in items))})
    print(f"snapshot: {snap['date']} vs {old['date']}: " + ", ".join(f"{v} {k}" for k, v in Counter(i['kind'] for i in items).items()))



# ---------------------------------------------------------------- research board

NODE_SPEC = {"N3": 1.0, "N2": 0.95, "N0": 0.9, "N1": 0.85, "N4": 0.5, "N6": 0.45, "N5": 0.3, "N7": 0.15, "": 0.3}
REL_WORD = {"activates": "activates", "inhibits": "inhibits", "requires": "depends on", "binds": "binds", "phosphorylates": "phosphorylates"}


def _spec(ents):
    vals = [NODE_SPEC[EBY[e]["node"]] for e in ents if e in EBY and e not in ("pyrin", "FMF", "MEFV")]
    return round(max(vals or [0.5]) + (0.05 if "pyrin" in ents else 0), 3)


def _evidence(cl, ents, limit=6):
    es, out, seen = set(ents), [], set()
    rows = [(c, e) for c in cl if {c["subj"], c["obj"]} <= es | {"pyrin"} and len({c["subj"], c["obj"]} & es) >= 1
            for e in c["support"] + c["negate"] if e.get("v")]
    rows.sort(key=lambda t: (t[1]["src"] != "abstract", -(t[1]["year"] or 0)))
    for c, e in rows:
        if e["pmid"] in seen:
            continue
        seen.add(e["pmid"])
        out.append({"p": e["pmid"], "y": e["year"], "g": e["group"], "s": e["s"][:360], "src": e["src"],
                    "claim": f"{c['subj']} {REL_WORD.get(c['rel'], c['rel'])} {c['obj']}", "neg": e in c["negate"]})
        if len(out) >= limit:
            break
    return out


def cards():
    """Turn detectors + hand-checked leads into ranked research-question cards -> data/graph/cards.json."""
    cl = load("claims.json")
    dis = load("discoveries.json")
    ch = load("changes.json", {"items": []})
    comp = json.load(open(os.path.join(ROOT, "config", "compounds.json")))
    leads = json.load(open(os.path.join(ROOT, "config", "leads_curated.json")))["leads"]
    crossed = {i["key"] for i in ch.get("items", []) if i["kind"] == "bridge crossed"}
    nv = lambda ents: sum(1 for c in cl if {c["subj"], c["obj"]} & set(ents) for e in c["support"] if e.get("v"))
    evscore = lambda n: round(min(1.0, math.log1p(n) / math.log1p(25)), 3)
    out, claimed = [], set()

    def add(card):
        card["id"] = hashlib.sha1(card["key"].encode()).hexdigest()[:10]
        out.append(card)

    # 1. hand-checked leads absorb every detector signal touching their entities
    for l in leads:
        ents = l["entities"]
        sig = [d for d in l["detectors"]]
        comps = []
        for b in dis["bridges"]:
            if b["B"] in ents and b["C"] in comp and b["nAC"] == 0:
                comps.append({"name": b.get("label", b["C"]), "status": comp[b["C"]]["status"], "nBC": b["nBC"]})
                claimed.add(b["B"] + "::" + b["C"])
        sc = dict(l["scores"])
        sc["evidence"] = evscore(nv(ents))
        add({"key": "lead::" + l["title"], "kind": "lead", "title": l["title"], "node": l["node"], "entities": ents,
             "why": l["why"], "established": l["established"], "open": l["speculative"], "certainty": l["certainty"],
             "signals": sig, "compounds": comps, "scores": sc, "pmids": l["pmids"], "checked": True,
             "evidence": _evidence(cl, l.get("pair", ents)), "auto_col": "investigate",
             "in_notes": "not in notes" not in " ".join(sig)})
        claimed |= set(ents)

    # 2. bridges not covered by a lead, grouped by mechanism
    by_b = defaultdict(list)
    for b in dis["bridges"]:
        k = b["B"] + "::" + b["C"]
        if b["C"] in comp and k not in claimed and b["nAC"] <= 1:
            by_b[b["B"]].append(b)
    for B, bs in by_b.items():
        names = [x.get("label", x["C"]) for x in bs]
        feas = max(comp[x["C"]]["feas"] for x in bs)
        add({"key": "bridge::" + B, "kind": "bridge", "node": EBY[B]["node"], "entities": [B],
             "title": f"Has anyone tested {', '.join(names[:2])} on pyrin via {B}?",
             "why": f"{', '.join(names)} {'is' if len(names) == 1 else 'are'} well studied on {B} outside FMF "
                    f"({sum(x['nBC'] for x in bs)} papers), but no PubMed paper puts {'it' if len(names) == 1 else 'them'} together with pyrin or FMF.",
             "established": "", "open": f"Would acting on {B} this way change pyrin activity, especially with FMF variants? Unknown in either direction.",
             "certainty": "Mechanistic hypothesis", "signals": [f"untested bridge: {n} (0 pyrin/FMF papers)" for n in names],
             "compounds": [{"name": x.get("label", x["C"]), "status": comp[x["C"]]["status"], "nBC": x["nBC"]} for x in bs],
             "scores": {"specificity": _spec([B]), "novelty": 0.9 if not any(x.get("in_notes") for x in bs) else 0.5,
                        "evidence": evscore(nv([B])), "feasibility": feas, "m694v": 0.4},
             "pmids": [p["pmid"] for x in bs for p in x.get("bc_papers", [])][:4], "checked": False,
             "evidence": _evidence(cl, [B]), "auto_col": "tested" if any(B + "::" + x["C"] in crossed for x in bs) else "new",
             "in_notes": any(x.get("in_notes") for x in bs)})

    # 3. entity pairs from single-lab / model-gap / contradiction detectors
    pairs = {}
    def pair_of(c):
        return tuple(sorted((c["subj"], c["obj"])))
    for c in dis["single_lab"]:
        P = pairs.setdefault(pair_of(c), {"c": c, "sig": [], "kinds": set()})
        P["sig"].append(f"single lab: every primary paper comes from the {c['groups'][0]} lab (cited {c['load']}x)")
        P["kinds"].add("single")
    for c in dis["model_gaps"]:
        P = pairs.setdefault(pair_of(c), {"c": c, "sig": [], "kinds": set()})
        P["sig"].append("shown only in mice / cell lines" if not c["human"] else "never shown with M694V")
        P["kinds"].add("nohuman" if not c["human"] else "nom694v")
    for x in dis["contradictions"]:
        c = x["a"]
        if not ({c["subj"], c["obj"]} & ({e for e, v in EBY.items() if v["node"] in {"N1", "N2", "N3"}} | {"pyrin", "MEFV"})):
            continue
        P = pairs.setdefault(pair_of(c), {"c": c, "sig": [], "kinds": set()})
        P["sig"].append(f"papers disagree ({x['type']})")
        P["kinds"].add("contra")
    for (a, b), P in pairs.items():
        if {a, b} <= claimed or (a in claimed and b in ("pyrin", "MEFV")) or (b in claimed and a in ("pyrin", "MEFV")):
            continue
        c, k = P["c"], P["kinds"]
        rel = REL_WORD.get(c["rel"].split("/")[0], c["rel"])
        claim = f"{c['subj']} {rel} {c['obj']}"
        if "contra" in k:
            title, kind = f"Does {c['subj']} activate or inhibit {c['obj']}? Papers disagree", "resolve"
        elif "single" in k:
            title, kind = f"Has anyone outside the {c['groups'][0]} lab shown that {claim}?", "replicate"
        elif "nohuman" in k:
            title, kind = f"Does \"{claim}\" hold in human cells?", "model"
        else:
            title, kind = f"Does \"{claim}\" hold in M694V cells?", "model"
        ents = [a, b]
        add({"key": f"pair::{a}|{b}", "kind": kind, "title": title, "node": EBY[a]["node"] or EBY[b]["node"], "entities": ents,
             "why": "Flagged by: " + "; ".join(P["sig"]) + ".", "established": "", "open": "",
             "certainty": "Automated lead, verified evidence", "signals": P["sig"], "compounds": [],
             "scores": {"specificity": _spec(ents), "novelty": 0.7 if not c.get("notes_cites") else 0.35,
                        "evidence": evscore(len(c["support"]) + len(c["negate"])),
                        "feasibility": 0.75 if kind in ("replicate", "model") else 0.6,
                        "m694v": 1.0 if "nom694v" in k else (0.85 if "nohuman" in k else 0.5)},
             "pmids": sorted({e["pmid"] for e in c["support"][:4]}), "checked": False,
             "evidence": _evidence(cl, ents), "auto_col": "new", "in_notes": bool(c.get("notes_cites"))})
    save("cards.json", out)
    print(f"cards: {len(out)} research cards ({Counter(c['kind'] for c in out)})")


def mapdata():
    """Verified pathway network for the board's map: entities as nodes, verified claims as edges."""
    cl = load("claims.json")
    edges = defaultdict(lambda: {"n": 0, "rels": Counter(), "pmids": []})
    for c in cl:
        ver = [e for e in c["support"] if e.get("v")]
        if not ver or c["subj"] == c["obj"]:
            continue
        if EBY[c["subj"]]["cat"] == "disease" or EBY[c["obj"]]["cat"] == "disease":
            continue
        k = (c["subj"], c["obj"])
        E = edges[k]
        E["n"] += len(ver)
        E["rels"][c["rel"]] += len(ver)
        E["pmids"] += [e["pmid"] for e in ver][:3]
    es = [{"a": a, "b": b, "n": v["n"], "rel": v["rels"].most_common(1)[0][0], "pmids": sorted(set(v["pmids"]))[:6]}
          for (a, b), v in edges.items() if v["n"] >= 1]
    used = {x for e in es for x in (e["a"], e["b"])}
    nodes = [{"id": e, "node": EBY[e]["node"], "cat": EBY[e]["cat"]} for e in EBY if e in used]
    save("map.json", {"nodes": nodes, "edges": es})
    print(f"map: {len(nodes)} entities, {len(es)} verified edges")



# ---------------------------------------------------------------- page

def page():
    recs = load("records.json")
    cl = load("claims.json")
    lin = load("lineage.json")
    dis = load("discoveries.json")
    nl = load("notes_link.json")
    cites = load("citations.json", [])

    def ev(e):
        return {"p": e["pmid"], "y": e["year"], "g": e["group"], "h": e["hedged"], "s": e["s"][:320],
                "src": e.get("src", "abstract"), "v": e.get("v", ""), "dr": e.get("dr", "")}

    def slim(c):
        return {"k": c["key"], "s": c["subj"], "r": c["rel"], "o": c["obj"], "n": c["n"], "g": len(c["groups"]),
                "f": c["first"], "l": c["last"], "sy": c["systems"], "nd": c["nodes"], "m": c.get("mech", False),
                "nc": c["notes_claims"][:5], "ni": c.get("notes_cites", 0),
                "sup": [ev(e) for e in c["support"][:5]], "neg": [ev(e) for e in c["negate"][:4]],
                "ns": len(c["support"]), "nn": len(c["negate"]), "nv": c.get("nv", 0), "nf": c.get("nconf", 0)}

    keep = sorted(cl, key=lambda c: (not c["mech"], -c.get("nv", 0), -c["n"]))[:900]
    V = load("verified.json", {})
    ft = load("fulltext.json", {})
    data = {
        "generated": date.today().isoformat(),
        "stats": {"records": len(recs), "abstracts": sum(bool(r["abstract"]) for r in recs.values()), "citations": len(cites),
                  "claims": len(cl), "mech": sum(c["mech"] for c in cl), "notes": len(nl["notes"]), "curated": len(nl["curated"]),
                  "fulltexts": sum(1 for x in ft.values() if x.get("ok")), "verified": len(V),
                  "verdicts": dict(Counter(v["verdict"] for v in V.values()))},
        "changes": load("changes.json", {"baseline": None, "since": None, "items": []}),
        "entities": {e["id"]: {"node": e["node"], "cat": e["cat"]} for e in ENT["entities"]},
        "claims": [slim(c) for c in keep],
        "paths": lin["paths"], "claim_edges": lin["claim_edges"][:150], "emergence": lin["emergence"],
        "leads": {"bridges": dis["bridges"][:60], "single": [slim(c) | {"load": c["load"]} for c in dis["single_lab"][:40]],
                  "gaps": [slim(c) | {"human": c["human"], "m694v": c["m694v"]} for c in dis["model_gaps"][:60]],
                  "contra": [{"t": x["type"], "a": slim(x["a"]), "b": slim(x["b"]) if x["b"] else None} for x in dis["contradictions"][:40]],
                  "islands": dis["islands"], "emerging": dis["emerging"]},
        "notes": nl["notes"],
        # research-question cards; hand-checked leads are shown from "curated", so skip their card twins
        "cards": [{k: c[k] for k in ("id", "kind", "title", "node", "why", "open", "certainty", "signals", "compounds",
                                     "scores", "pmids", "evidence", "in_notes")}
                  for c in load("cards.json", []) if c["kind"] != "lead"],
        "curated": json.load(open(os.path.join(ROOT, "config", "leads_curated.json")))["leads"]
                   if os.path.exists(os.path.join(ROOT, "config", "leads_curated.json")) else [],
    }
    for p in data["paths"].values():
        p.pop("key_edges", None)
    os.makedirs(OUT, exist_ok=True)
    tpl = open(os.path.join(ROOT, "config", "graph_page.html")).read()
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    open(os.path.join(OUT, "index.html"), "w").write(tpl.replace("/*DATA*/null", blob))
    print(f"page: out/graph/index.html ({len(blob) // 1024} KB of data)")


STAGES = {
    "all": ["corpus", "claims", "fulltext", "claims", "lineage", "discover", "snapshot", "cards", "mapdata", "page"],
    # weekly: refresh data and export what still needs verifying; verify; then 'rebuild'
    "refresh": ["corpus", "claims", "fulltext", "claims", "lineage", "discover", "vexport"],
    "rebuild": ["vimport", "claims", "lineage", "discover", "snapshot", "cards", "mapdata", "page"],
}

if __name__ == "__main__":
    for cmd in (sys.argv[1:] or ["all"]):
        for step in STAGES.get(cmd, [cmd]):
            globals()[step]()
