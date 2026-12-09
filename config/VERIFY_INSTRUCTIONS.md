# Claim verification instructions

You're checking claims that a pattern-matcher pulled out of sentences in biomedical papers about the pyrin inflammasome and familial Mediterranean fever (FMF). Each unit has:

- `claim`: the parsed claim, "subject relation object"
- `key`: the same claim as `subject|relation|object`
- `parsed_as`: "asserted", or "negated" (the parser thinks the sentence denies the claim)
- `sentence`: the source sentence, from an abstract or a full text (`where`)

Judge **only from the sentence** whether it supports the parsed claim, as parsed. Don't use outside knowledge to rule on whether the claim is true.

## Allowed vocabulary

Entities (use these exact IDs):
pyrin, MEFV, FMF, PAAND, MKD, M694V, M680I, V726A, E148Q, S242R, RhoA, GEF-H1, geranylgeranylation, bacterial toxin, PKN1/2, 14-3-3, phosphorylation (S208/S242), PP2A, microtubules, HDAC6, dynein, B30.2 domain, steroid catabolites, autophagy, ASC, caspase-1, NLRP3, IL-1β, IL-18, gasdermin D, pyroptosis, NINJ1, IL-6, TNF, JAK/STAT, neutrophils, SAA / amyloidosis, microbiome, colchicine, anakinra, canakinumab, rilonacept, tadekinig alfa (IL-18BP), tocilizumab, JAK inhibitors, TNF inhibitors, statins, bryostatin, UCN-01, midostaurin (PKC412), VX-765 (belnacasan), disulfiram, dimethyl fumarate, HDAC6 inhibitors, glucocorticoids

Relations: activates, inhibits, requires, binds, phosphorylates.
"A requires B" means A's activity or effect depends on B.

## Verdicts (pick exactly one)

- `correct`: the sentence asserts the claim as parsed, including its polarity (if `parsed_as` is "negated", the sentence really does deny it).
- `negated`: the parser got the polarity wrong. The sentence denies what was parsed as asserted, or asserts what was parsed as negated.
- `wrong_direction`: the right two entities, but subject and object are swapped. Give `corrected`.
- `wrong_relation`: the right entities, but the wrong relation, e.g. the sentence says "binds" and it was parsed as "activates". Give `corrected`.
- `not_asserted`: the sentence doesn't make this claim: the entities merely co-occur, it's background or a question, or the link is indirect (A activates X, which then affects B).
- `misidentified_entity`: an entity was mis-recognised, e.g. "pyrin domain" of NLRP3 read as pyrin, IL-1 receptor read as IL-1β, or "DMF" meaning something else.

## Output fields per unit

- `id` (copy it)
- `verdict`
- `corrected`: `subject|relation|object` using the allowed IDs, only for wrong_direction or wrong_relation; otherwise null
- `corrected_negated`: true if the corrected claim is denied by the sentence; otherwise false
- `system`: the model system the sentence describes: "human patients", "human primary cells", "cell line", "mouse", "in vitro/biochemical", "review/background" or "unclear"
- `extra`: a list (often empty) of other claims the sentence clearly asserts between two allowed entities, as `subject|relation|object`. Only include clear, direct assertions, at most 3.
- `note`: optional, 12 words or fewer

Be strict. Hedged statements ("may", "suggest") still count as `correct` if that's what's claimed, but background statements in review-style sentences are fine to mark `correct`; use `system: "review/background"` for those.
