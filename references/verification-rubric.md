# Review one claim against one reference

Check the paper's identity before interpreting it. A valid DOI, shared topic, or mention of a method is not evidence that it works. Distinguish preprints, published versions and corrections. Local checks do not determine retraction status.

Compare subject, intervention, control, population, sample size, dataset, assumptions, outcome, time, uncertainty, significance and limitations. Recalculate changes using the right denominator: 70% to 82% is 12 percentage points, not 12% relative. Association alone cannot demonstrate causation. Check whether the finding belongs to a secondary citation. Inspect captions, units and footnotes in the original if relevant. Never infer values from broken PDF layout.

## Choose the most specific defensible verdict

Read the original sentence to resolve pronouns and citation scope before rating its atomic wording. If plausible referents yield different verdicts, use AMBIGUOUS rather than selecting the most favorable referent. A missing measurement is not a contrary result. Prefer MISATTRIBUTED when the dispute is who performed the work, and OVERGENERALIZED when an observed association is promoted to causation without identification. If the association itself was not examined, that is a different failure.

- UNVERIFIABLE: insufficient access, unclear identity, unreliable extraction or inadequate evidence. Required for limited access or unconfirmed identity. Explain what is missing.
- AMBIGUOUS: multiple reasonable interpretations of the claim, scope or evidence. Flag for a human.
- MISATTRIBUTED: the verified paper attributes the finding elsewhere or establishes a wrong attribution. Cite that context; do not replace the source.
- CONTRADICTED: direct incompatible evidence for the same conditions. Quote the contradiction.
- OVERGENERALIZED: a narrower result is supported but the claim exceeds its conditions. Quote the result and explain the boundary.
- PARTIALLY_SUPPORTED: evidence establishes only part of the stated proposition. Identify exactly what remains unproven.
- UNSUPPORTED: sufficiently examined full text does not substantiate the statement. Document queries, sections and negative findings; never invent a quote to prove absence. Missing retrieval hits alone are insufficient.
- SUPPORTED: direct evidence establishes every material element, within scope, without unresolved contradictions. Quote enough to preserve qualifiers.

Use supports, contradicts or context for each excerpt relative to the claim. Keep quotes short and within applicable limits. For conflicting findings include both sides; if unresolved, abstain and require human review. Suggest narrower wording only when evidenced; otherwise recommend removing or checking the claim. Never edit the original.

## Required per-reference checks

Complete `checks` for the **atomic claim against this paper**, not for the citation group. Explain each material judgment in `explanation` or `limitations`. A checkbox cannot establish entailment.

- `scope`: EXACT only if population, dataset, comparison, baseline, experimental setting, outcome, time and quantifiers all match. PARTIAL if a material component lacks evidence; NARROWER for a subgroup or narrower conditions; UNCLEAR for ambiguity. Distinguish efficacy in a benchmark from deployment effectiveness. A null result is not proof of equivalence.
- `causality`: NOT_CLAIMED for descriptive or explicitly noncausal wording. ASSOCIATION_ONLY if only a relationship is established. CAUSAL_DESIGN requires defensible identification, timing, controls and assumptions; quote the design and outcome and explain residual confounding. Use UNCLEAR if the design cannot be determined. Do not convert association to causation even if the authors speculate.
- `attribution`: PRIMARY for the paper's own methods or results (including its own synthesis). SECONDARY_EXPLICIT when the manuscript correctly describes another study as reported by this paper. SECONDARY_AS_PRIMARY if the manuscript credits those results to this paper. Quote the attribution and flag MISATTRIBUTED. UNCLEAR when the origin is uncertain. Never transfer a verdict to the upstream work without inspecting it.
- `counterevidence`: NONE_FOUND only after checking alternative explanations, conflicting results, limitations and relevant tables. RECONCILED requires the competing evidence and an explanation of why it is not a direct conflict under the claimed conditions. UNRESOLVED or NOT_CHECKED cannot support a positive conclusion. For UNSUPPORTED, run an explicit counterevidence search and inspect all passages in order. Search logs alone do not prove adequate examination.
- `high_risk`: true for clinical, safety, consequential recommendations, contentious interpretations, questionable extraction or material uncertainty. Do not switch it off to avoid review. Follow the independent review protocol when PENDING.

## Quantities and suggested wording

For each number identify its original row, unit, denominator, scale, endpoints, confidence interval and subgroup. Recompute absolute and relative differences separately. Preserve direction, comparator, inequalities, sign, decimal placement, rounding and significance thresholds. Exact values must appear in supporting excerpts for SUPPORTED. If a computed value is not quoted directly, show the derivation in the explanation instead of treating it as a verbatim finding. The CLI checks selected numeric forms and obvious conflicts, not every unit, inequality, model assumption or paraphrase.

Set `revision` to null when no change is needed or a replacement lacks anchored evidence. Otherwise supply a minimally edited claim supported by the cited passages. Do not add a mechanism, population, causal verb, significance, estimate or stronger generalization. If only removal or a new citation is warranted, explain that in `limitations`. Never modify the manuscript.

## Collective judgment

For every reference explain which proposition it supports, qualifies or contradicts. Reconcile differences in dataset, measurement and version. Duplicate citations do not count as independent replications. Never turn incompatible or individually partial evidence into full support by counting papers. The collective CLI only permits SUPPORTED when all included pair verdicts support it without review blockers. With conflicting interpretations explain the conflict, flag human review and abstain if unresolved. A collective revision must reuse an evidenced per-reference revision or be null.
