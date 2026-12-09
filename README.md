# Pyrin Evidence Map

An open claim map of the pyrin / MEFV / familial Mediterranean fever (FMF) literature, built to surface questions nobody has written up yet.

**Browse it:** https://moshejs.github.io/pyrin-evidence-map/

**This is a lead generator, not a set of findings.** Every flagged gap is a question someone would need to check against the papers. The evidence was checked by AI models, not by human experts. Nothing here is medical advice.

## What's in it

Figures are from the 2026-12-07 build (`release/stats.json`).

| | |
|---|---|
| PubMed records on pyrin / MEFV / FMF | 12,026 |
| Citation links between them | 52,086 |
| PMC full texts read | 802 |
| Subject–relation–object claims (for example "PKN1/2 phosphorylates pyrin") | 1,026 |
| Evidence sentences checked one by one by an AI reviewer | 4,521 |
| …of which the pattern-matcher's claim was judged correct | 991 (22%) |

The pattern-matcher alone was right about 1 time in 5, so the checked set is the useful part. Detectors run on checked evidence only:

- **Bridges**: compounds with a literature on a pyrin-pathway mechanism but no paper mentioning pyrin or FMF.
- **Single-lab claims**: findings that other work builds on, supported by one group only.
- **Model gaps**: findings never shown in human cells or with the M694V variant.
- **Contradictions**: places where papers disagree.
- **Citation islands** and **fastest-growing topics**.

A few leads have also been checked by hand against PubMed abstracts: `config/leads_curated.json`.

## How far to trust the verdicts

- All verdicts come from AI models following `config/VERIFY_INSTRUCTIONS.md`. No human has scored a sample yet, so there is no accuracy figure.
- Every accepted verdict was read again, blind, by two further AI readers (`release/double_read.json`, 887 verdicts): 575 confirmed by both, 60 split, 65 rejected by both, 183 read by one second reader only (171 accept, 12 reject), 4 with no sentence found. Verdicts a second reader rejected do not count as verified.
- The readers are probably from the same model family as the first checker, so agreement overstates accuracy.
- A verdict says whether a sentence states a claim. It does not say the claim is true.

## Files

| Path | Contents |
|---|---|
| `release/papers.json` | PMID → year, journal, title, last author |
| `release/claims.json` | Claims with the PMIDs that support or negate each one |
| `release/verified.json` | AI verdicts, keyed by evidence id. Six-way scheme: correct, negated, wrong direction, wrong relation, not asserted, misidentified entity, with corrected triples |
| `release/double_read.json` | Second-reader tiers for accepted verdicts |
| `release/discoveries.json` | Detector output |
| `release/lineage.json`, `release/citations.json` | Main-path analysis and citation edges |
| `release/snapshots/`, `release/changes.json` | Dated snapshots and what changed between them |
| `graph.py`, `config/` | The code and its configuration |
| `docs/index.html` | The hosted page |
| `tools/export.py` | Builds this repo from a private engine run |

Paper text is not redistributed. Abstract and full-text sentences belong to their publishers, so the release holds ids, PMIDs, years and verdicts only, and the hosted page links to PubMed instead of quoting.

## Rebuild it locally

Python 3, standard library only. Fetching about 12,000 records takes a while; `export NCBI_API_KEY=...` speeds it up.

```
mkdir -p data/graph/audit
cp release/verified.json data/graph/
cp release/double_read.json data/graph/audit/
python3 graph.py all
open out/graph/index.html
```

That re-fetches the corpus from PubMed and PMC, re-extracts the claims, and re-attaches the verdicts by evidence id. The local page shows the sentences. The "FMF notes" tab will be empty: it comes from a separate step that reads the [Medical Companions](https://github.com/moshejs/medical-companions) FMF guide.

## Corrections

If a lead is already answered by published or unpublished work, or a verdict is wrong, please open an issue or a pull request.

## Licence

Code: MIT (`LICENSE`). Data in `release/` and `config/`: CC BY 4.0 (`LICENSE-DATA`). Source records come from PubMed and PMC (NCBI E-utilities).
