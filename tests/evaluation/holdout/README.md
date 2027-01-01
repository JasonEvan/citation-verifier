# Reliability evaluation — 1.0.0rc2

**Not a stable-release qualification.** This is a new development holdout of 30 papers from the Journal of Open Source Software, separate from the 120 synthetic cases and the two earlier JOSS examples. Each paper has one constructed manuscript sentence. These are not naturally occurring citing manuscripts. A coding agent wrote the labels and selected short excerpts from the originals before the two blinded readings. No independent human adjudication has occurred. The data are public now: use another split for future holdout claims.

## Reproduce

Run from the repository root with the installed dependencies. Source PDFs are not bundled. Each original credits its authors and states [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); see [bibliographic credits and DOIs](citations.json). This collection includes short extracted passages, some rejected transcriptions, newly written statements and reviewer commentary. The optional download uses the journal's official archive. With local copies named by five-digit article number, skip the download.

```sh
py=.venv/bin/python
base=tests/evaluation
work=$(mktemp -d)
mkdir "$work/papers"
for n in 00011 00012 00016 00017 00021 00023 00029 00031 00032 00033 00034 00035 00036 00037 00038 00040 00041 00042 00044 00045 00046 00050 00051 00052 00054 00055 00056 00058 00061 00063; do
  curl -fLsS "https://raw.githubusercontent.com/openjournals/joss-papers/master/joss.$n/10.21105.joss.$n.pdf" -o "$work/papers/$n.pdf" || exit 1
done
$py "$base/reliability.py" "$work/papers" --output "$work/audits" > "$work/results.json"
$py "$base/reliability.py" "$work/papers" --export "$work/blind"
$py "$base/scale.py"
```

Replay checks SHA-256 and page-indexed annotation excerpts, exercises the CLI parser and runner, indexes the original PDFs, searches full text and opposing cues, locates literal quotes, submits readings, imports mandatory blind packets, reconciles disagreements and validates final reports. The output directory must be fresh. No API or model call occurs during replay. A hash mismatch, ambiguous anchor or invalid reading stops replay rather than dropping a case. pypdf 7.4.2 warned about optional fontTools for some mathematical glyphs; no result relies on decoding a formula. Check figures, fonts and page layout separately before using these papers in research.

## Review protocol

- `cases.json` records frozen labels, reasons and source provenance. `--export` produces label-free payloads containing DOI, statement, claim and page-grouped passages. Give each reviewer only one such payload per fresh context. Never expose the answer files, earlier reading or original workspace. Reviewer 1 used `prompt.txt`; reviewer 2 prepended `second.txt`. They received all extracted text, not images or metadata lookup results. This tests the review workflow with recorded model decisions, not autonomous navigation of 30 manuscripts.
- First readings used the `smol` tier. Ten second calls completed on that tier; after provider rate limiting the remaining 20 ran on `slow`. `readings.json` records the initial second tier. Eighteen initial submissions failed literal/length or evidence-relation requirements. These were sent for fresh `slow` readings with `retry.txt` prepended, without the label or previous verdict. One split-word excerpt required another request prefixed with `split-word.txt`. Rejected attempts are preserved, not counted as accepted evidence. Reviewer identities and model versions are not attested; the CLI uses `ISOLATED`, not `INDEPENDENT`.
- The adapter uses the requested verdict, explanation, literal quote, relation, scope, causality and attribution. It assigns common low-risk software-corpus settings (`high_risk=false`, `counterevidence=NONE_FOUND` meaning no additional unresolved opposing finding), flags abstentions for human review, and makes no revisions. These are benchmark assumptions, not reviewer attestations for real audits. The unchanged first-attempt verdict matched 26/30 labels before structural resubmission. Trigger decisions use the submitted proposals, not these rejected attempts. The replay invokes a second reading only where the production gate requires one; other second readings are retained but do not influence results. All disagreements, including differing structured checks, are escalated with `reconcile --choice human`, never resolved by consulting the expected label.

## Executed results

| Metric | Valid submission | After mandatory review |
|---|---:|---:|
| False SUPPORTED / annotated non-supported | 0/23 | 0/23 |
| Exact verdict matches | 28/30 | 25/30 |
| Abstentions | 2/30 | 7/30 |
| Exact matches among non-abstentions | 26/28 | 23/23 |

All 30 were processed. Ten needed no second reading, 13 agreed and seven required a human (21, 37, 41, 50, 51, 55, 63). A disagreement is not an automatic correction. Five escalations ended as AMBIGUOUS where the annotated verdict was more specific. There were no fresh false supports to correct; these data cannot establish an improvement in false-supported rate. Even assuming independent representative negatives, zero events in 23 has a one-sided 95% exact binomial upper bound of about 12.2%, not 2%. The short software-paper sample is not representative.

**Separate regression cohort:** the erroneous first readings B27, C30 and C31 from the [synthetic baseline](../README.md) were replayed with new, blinded second readings (`regressions.json`, `slow` tier). B27 triggered attribution and quantitative review. C30 and C31 triggered scope review. All three went from false SUPPORTED to AMBIGUOUS with mandatory human review. This is 3/3 intercepted known failures, not three factual corrections and not a re-estimate of the baseline denominator. Never pool this selected set with the holdout.

## Scale and context

Synthetic manuscripts use one unique local two-paragraph text file and one mapped claim per reference. All pairs were prepared in batches of 25. The runner verifies exact identities, no duplicated work on resume, paged queue coverage, and an INCOMPLETE report with zero evidence coverage. This measures preparation and checkpoint costs, not model inference, long PDFs, OCR or network latency.

| References | Initialized | Resolve (s) | Batch (s) | Queue traversal (s) | Largest `next` (characters) | Largest `resolve` (characters) |
|---:|---:|---:|---:|---:|---:|---:|
| 50 | 50 | 0.0360 | 0.1708 | 0.0248 | 11,547 | 35,465 |
| 100 | 100 | 0.0543 | 0.3369 | 0.0655 | 11,549 | 70,917 |
| 200 | 200 | 0.1157 | 0.6615 | 0.1832 | 11,550 | 71,133 |

Single local run; times vary by machine and filesystem. Output is measured as JSON characters, not tokens. Pair creation dominated elapsed work at the largest size. Queue traversal revalidates live state on each page. Full resolver output dominated context even with 100-record pagination; use `--summary-only` then page through stored records before attesting. Local candidate indexing trades memory proportional to header terms for fewer comparisons. Common title tokens and repeated directory scans across resolver invocations remain expensive. This run measures the indexed implementation, not a speedup factor.
