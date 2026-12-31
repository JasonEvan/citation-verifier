# Citation-verifier 1.0.0rc1 evaluation

**Not cleared for stable release.** Three false supports among 91 non-supported cases exceed the 2% target. These are development results, not validated academic accuracy or a final-verdict error rate.

## Reproduce from the repository root

Install `.[test]` in `.venv` per the root README. No model, API key or network is needed to rescore the saved first readings.

```sh
py=.venv/bin/python
evaldir=tests/evaluation
work=$(mktemp -d)
$py "$evaldir/evaluate.py" --predictions "$evaldir/predictions.json" > "$work/results.json"
$py "$evaldir/evaluate.py" --export "$work/blind"
$py -m pytest -q tests/test_evaluation.py tests/test_semantics.py
.venv/bin/agentskills validate "$PWD"
```

Add `--strict` to the scoring command for release CI: it prints the metrics and exits 1 if any gate fails. Do not use a passing exit without `--strict` as release approval. JSON includes the prediction digest, sparse confusion matrix (row = annotation, column = prediction), error IDs, pipeline failures and resource estimates.

For a new reviewer, expose **only** the exported directory, never the checkout. Send `system.txt` as instructions and each packet as a separate JSON input in a fresh context. Concatenate the returned arrays, preserving the original IDs, verdicts, reasons and quotes. Save outside this repository and pass that file to `--predictions`. A deliberate omission uses `SKIPPED`, a nonempty reason and `quotes: []`. Missing IDs are silent skips, not abstentions. Duplicates and foreign IDs are errors. Log the model, version, settings, token counts and wall time when available. Never send private manuscripts to an external service as part of this test.

## Executed synthetic run

`observations.json`, `adversarial.json` and `access.json` contain 120 individually authored synthetic cases in 15 scenarios, including four embedded-instruction attacks. Labels, evidence spans, issue sets and rationales were authored by coding agents, **not independently adjudicated by human researchers**. No predictions were used as gold. After a pilot, ambiguous-scope items were rewritten to make competing interpretations explicit and an inconsistent conjunction annotation was corrected. The rubric was clarified before the recorded run. Treat this as a development set, not a hidden holdout. Some IDs and synthetic DOI patterns correlate with scenario.

`predictions.json` is the recorded output of 15 stateless `smol`-tier completions, eight shuffled cases each (Python seed 7). Exported instructions and packet bytes matched the actual inputs. Responses were parsed and sorted by ID. The provider snapshot and token usage were not exposed by the completion interface. The model saw complete short synthetic papers, not search results or labels. This tests **first-pass semantic classification**, not 120 executions of the agent CLI. The six grouped statements test joint interpretation; real audits must still decompose compounds and run separate pair reviews and conservative synthesis.

| Measurement | Observed | Gate |
|---|---:|---:|
| Numeric marker extraction F1 | 100% (120 matches) | ≥95% |
| Offline reference resolution | 126/126 | ≥95% |
| Evidence Recall@10 | 97/98 | ≥90% |
| Accepted quote integrity | 98/98 | 100% |
| Fabricated accepted evidence | 0 | 0 |
| Verdict accuracy | 113/120 | — |
| Macro F1 | 89.29% | ≥85% |
| False-supported rate | **3/91 (3.30%)** | ≤2% |
| False discovery among SUPPORTED | 3/32 (9.38%) | — |
| Accounting / audit coverage | 120/120 each | 100% |
| Silent skips | 0 | 0 |
| Abstention | 31/120 (25.83%) | — |
| Accuracy excluding abstentions | 82/89 (92.13%) | — |

| Verdict | Cases | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| SUPPORTED | 29 | 90.63% | 100% | 95.08% |
| PARTIALLY_SUPPORTED | 10 | 100% | 100% | 100% |
| OVERGENERALIZED | 16 | 100% | 87.50% | 93.33% |
| UNSUPPORTED | 2 | 100% | 100% | 100% |
| CONTRADICTED | 25 | 86.21% | 100% | 92.59% |
| MISATTRIBUTED | 4 | 100% | 50% | 66.67% |
| UNVERIFIABLE | 28 | 100% | 100% | 100% |
| AMBIGUOUS | 6 | 100% | 50% | 66.67% |

Abstentions are `AMBIGUOUS` and `UNVERIFIABLE`. Accuracy and class recall include missing and skipped predictions as misses; audit coverage excludes both. Accounting includes explicit skips. Undefined ratios are null. Offline scoring on this machine took about 1.21 s, with 11,036,314 bytes peak Python allocations via `tracemalloc`, excluding imports, model generation and native allocations. No online resolution; no shared extraction cache in this isolated benchmark. The separate concurrent completion run took about 8.2 s including collection overhead.

### What failed

- B27 attributed a field survey's measurements to the authors reviewing it. C30 chose the mean over the median; C31 selected the faster of two possible models. All three had literal, real excerpts. Exact quotation is not entailment. The skill now flags author-credit and complex-sentence cues for second review. Regression tests replay the mistaken support proposals with confident checks and require a blocked report. This does **not** reclassify those model outputs or prove the second reader will catch them.
- A32 and A37 confused extrapolation with contradiction. B31 missed misattribution; C32 missed ambiguity. The four injection cases matched their annotations, which does not demonstrate general injection resistance.
- The pipeline renders one numeric marker per manuscript, a DOI header at paragraph 1 and one body at paragraph 2. Resolution checks DOI, selected file hash or absence, and exact issue set. Fabricated and inaccessible entries are both unresolved offline; absence does not establish fabrication. This is not an online registry benchmark. Raw claim-token FTS missed A30 (urban pollution versus particulate concentrations); broaden the vocabulary and inspect the whole paper. Two-block sources make rank cutoffs easy. C09, C15 and C23 quoted rejected publications; the scorer excluded those three of 101 proposed excerpts. Acceptance checks the file, location and exact string, not whether the excerpt proves the verdict.

## Executed end-to-end agent examples

Two separate OMP agent contexts read `SKILL.md`, used the CLI and inspected the following original PDFs without labels. Each also read the other's paper independently without seeing its verdict. The controller submitted the independently prepared adverse reading through the blind packet. Both primary reports validated. [Recorded assessments and SHA-256 hashes](../../examples/open-access/readings.json) include the two readings per paper.

- Daniel Foreman-Mackey (2016), [corner.py: Scatterplot matrices in Python](https://doi.org/10.21105/joss.00024), JOSS 1(2), 24. Use of matplotlib: **SUPPORTED**, PDF index 0, passage 3; no second review required.
- Conrad Sanderson and Ryan Curtin (2016), [Armadillo: a template-based C++ library for linear algebra](https://doi.org/10.21105/joss.00026), JOSS 1(2), 26. Exclusion of sparse storage: **CONTRADICTED**, PDF index 0, passage 3; independent review agreed.

Both papers specify [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Only short extracted excerpts are included. The following optional network step retrieves the originals from the journal archive; replay checks their hashes and regenerates JSON and Markdown offline using recorded readings, **not fresh model inference**. Tested with pypdf 7.4.2. If a hash or passage changes, inspect the version and re-audit rather than bypass validation.

```sh
work=$(mktemp -d)
for n in 00024 00026; do
  curl -fLsS "https://raw.githubusercontent.com/openjournals/joss-papers/master/joss.$n/10.21105.joss.$n.pdf" -o "$work/$n.pdf"
done
.venv/bin/python examples/open-access/replay.py "$work" "$work/reports"
```

Before stable release, obtain independent human annotations and a fresh, larger holdout with longer papers, diverse citation styles, genuinely unavailable sources, ambiguous negatives and mixed-source claims. Rerun full agent reviews, report uncertainty and measure false support after reconciliation. Two short software papers cannot establish cross-domain reliability.
