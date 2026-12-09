#!/usr/bin/env python3
"""Copy the public parts of a local fmf-pyrin-engine run into this repo.

    python3 tools/export.py /path/to/fmf-pyrin-engine

Ships code, configuration, AI verdicts and the claim graph. Leaves out paper text (abstract and
full-text sentences belong to their publishers; `python3 graph.py all` re-fetches them from
PubMed/PMC and verdicts re-attach by evidence id), the engine's private notes and curation, and
bulky caches. Also renders docs/index.html, the hosted page, with the sentences blanked.
Standard library only.
"""
import importlib.util, json, os, shutil, sys, tempfile

SRC = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "../fmf-pyrin-engine")
DST = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
G = os.path.join(SRC, "data", "graph")
TEXT = {"s", "sentence", "abstract", "text"}
SITE = "https://moshejs.github.io/pyrin-evidence-map/"
REPO = "https://github.com/moshejs/pyrin-evidence-map"
# The engine's page and leads are written to their author. config/public_wording.json in the engine
# (private, not exported) lists the [from, to] pairs that turn them into public wording.
NOTES = [tuple(p) for p in json.load(open(os.path.join(SRC, "config", "public_wording.json"), encoding="utf-8"))["pairs"]]
# Exact template strings swapped in the public page. Each must match once, or the export stops.
PAGE_EDITS = [
    ('<title>Pyrin Evidence Graph</title>',
     '<title>Pyrin Evidence Graph: a claim map of the pyrin / FMF literature</title>\n'
     '<meta name="description" content="An open, AI-checked map of subject-relation-object claims in the pyrin, '
     'MEFV and familial Mediterranean fever literature, with gaps, single-lab findings and contradictions. '
     'A lead generator for researchers, not medical advice.">\n'
     f'<link rel="canonical" href="{SITE}">'),
    ('<button role="tab" data-t="notes" aria-selected="false">The Medical Companions FMF notes</button>',
     '<button role="tab" data-t="notes" aria-selected="false">FMF notes</button>'),
    ('with every abstract sentence that asserts it (left rule) or negates it (red rule).',
     'with every paper that asserts it (left rule) or negates it (red rule). The sentences themselves belong to '
     'their publishers and are not shown here: follow each PubMed link, or rebuild locally to see them.'),
    ('Sources: PubMed (NCBI E-utilities) and moshejs/medical-companions.`;',
     'Sources: PubMed (NCBI E-utilities) and moshejs/medical-companions. Evidence was checked by AI, not by '
     f'human experts. Nothing here is medical advice. Code and data: {REPO}`;'),
]


def public_wording(text):
    for a, b in NOTES:
        text = text.replace(a, b)
    return text


def public_page():
    """Render the engine's page into docs/index.html with paper sentences removed."""
    spec = importlib.util.spec_from_file_location("engine_graph", os.path.join(SRC, "graph.py"))
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    tpl = open(os.path.join(SRC, "config", "graph_page.html"), encoding="utf-8").read()
    head, tail = tpl.split("/*DATA*/null")
    with tempfile.TemporaryDirectory() as tmp:
        g.OUT = tmp
        g.page()
        html = open(os.path.join(tmp, "index.html"), encoding="utf-8").read()
    data = json.loads(html[len(head):len(html) - len(tail)].replace("<\\/", "</"))

    def blank(x):
        """Evidence rows live in 'sup' / 'neg' / 'evidence' lists; their 's' is the quoted sentence."""
        if isinstance(x, dict):
            for k, v in x.items():
                if k in ("sup", "neg", "evidence") and isinstance(v, list):
                    for e in v:
                        e["s"] = ""
                else:
                    blank(v)
        elif isinstance(x, list):
            for v in x:
                blank(v)

    blank(data)
    data["site"] = SITE                      # canonical base for "copy link"
    data["feedback"] = REPO + "/issues/new"  # turns on the per-item report link
    blob = public_wording(json.dumps(data, ensure_ascii=False, separators=(",", ":"))).replace("</", "<\\/")
    tpl = public_wording(tpl)
    for a, b in PAGE_EDITS:
        if tpl.count(a) != 1:
            sys.exit(f"export: page template changed, expected exactly one match for: {a[:60]!r}")
        tpl = tpl.replace(a, b)
    out = os.path.join(DST, "docs", "index.html")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    open(out, "w", encoding="utf-8").write(tpl.replace("/*DATA*/null", blob))
    open(os.path.join(DST, "docs", ".nojekyll"), "w").close()
    print(f"  docs/index.html: {os.path.getsize(out) // 1024} KB")


def load(name):
    return json.load(open(os.path.join(G, name), encoding="utf-8"))


def save(name, obj):
    path = os.path.join(DST, "release", name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    print(f"  release/{name}: {os.path.getsize(path) // 1024} KB")


def strip(x):
    """Drop paper text anywhere in a structure, keep ids/PMIDs/years/verdicts."""
    if isinstance(x, dict):
        return {k: strip(v) for k, v in x.items() if k not in TEXT}
    if isinstance(x, list):
        return [strip(v) for v in x]
    return x


def main():
    for f in ["graph.py", "config/entities.json", "config/VERIFY_INSTRUCTIONS.md",
              "config/leads_curated.json", "config/graph_page.html", "config/compounds.json"]:
        os.makedirs(os.path.dirname(os.path.join(DST, f)) or DST, exist_ok=True)
        shutil.copy(os.path.join(SRC, f), os.path.join(DST, f))
        print(f"  {f}")
    for f in ["config/leads_curated.json", "config/graph_page.html"]:
        path = os.path.join(DST, f)
        text = public_wording(open(path, encoding="utf-8").read())
        open(path, "w", encoding="utf-8").write(text)

    recs = load("records.json")
    recs = recs if isinstance(recs, dict) else {r["pmid"]: r for r in recs}
    save("papers.json", {p: {"year": r.get("year"), "journal": r.get("journal"), "title": r.get("title"),
                             "last_author": (r.get("authors") or [""])[-1]} for p, r in recs.items()})
    save("claims.json", strip(load("claims.json")))
    save("verified.json", load("verified.json"))
    save("discoveries.json", strip(load("discoveries.json")))
    save("lineage.json", strip(load("lineage.json")))
    save("citations.json", load("citations.json"))
    if os.path.exists(os.path.join(G, "audit", "double_read.json")):
        save("double_read.json", load("audit/double_read.json"))
    snaps = os.path.join(G, "snapshots")
    for f in sorted(os.listdir(snaps)):
        save(f"snapshots/{f}", strip(json.load(open(os.path.join(snaps, f), encoding="utf-8"))))
    if os.path.exists(os.path.join(G, "changes.json")):
        save("changes.json", strip(load("changes.json")))

    v = load("verified.json")
    stats = {"papers": len(recs), "claims": len(load("claims.json")), "verdicts": len(v),
             "verdict_counts": {}}
    for x in v.values():
        stats["verdict_counts"][x["verdict"]] = stats["verdict_counts"].get(x["verdict"], 0) + 1
    save("stats.json", stats)
    print(json.dumps(stats))
    public_page()


if __name__ == "__main__":
    main()
