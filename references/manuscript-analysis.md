# Manuscript analysis

## Inventory before deciding

Run extract --workdir DIR --manuscript FILE [--bib FILE.bib] once. Keep manuscript, bibliography and working files local and separate. Run inventory --workdir DIR --section occurrences --limit 20 --offset 0, then page through occurrences, references and blocks. Read the original too: extraction is heuristic. IDs are scoped to one snapshot, not stable across edits. Locations refer to the extracted block, offsets are zero-based Unicode characters, end exclusive. PDF manuscript page 1 means viewer index 0, not printed page 1.

Check headings, citations spanning lines, narrative attributions, tables, captions, lists, footnotes and appendices. If a marker was missed, use add-citation --workdir DIR --block N --start OFFSET --citation MARKER with one --reference-id REF-NNN per known intended reference. Do not invent a target. If content isn't available in blocks, report it separately as unprocessed. Never claim comprehensive detection.

## Scope and decomposition

For each candidate inspect the sentence, neighboring text and surrounding paragraph. Distinguish footnotes, formula numbers, list labels, years and exponents from actual citations. Verify every proposed bibliographic match: common surnames, multiple versions, duplicate labels and omitted year suffixes can all mislead. Entries are candidates, not verified identities. A missing target must remain unresolved. Do not infer that a trailing marker applies to all preceding clauses.

Split factual, method, comparison, causal and quantitative propositions when independently testable. Keep each subject, baseline, dataset, sample, unit, time and qualification attached. Do not turn an association into causality. For a grouped marker, assign only the references intended for each proposition. If two citations apply to the same atomic proposition, reuse one claim ID and identical text across occurrences; do not reuse it for a distinct assertion elsewhere.

## Submit and reconcile

Write a JSON array of decisions (see the claims schema and example linked from SKILL.md), then run claims --workdir DIR --input FILE. Submit batches as needed. For MAPPED include all atomic claims for that occurrence together, with one or more reference_ids each. Across the claims select exactly one candidate per target. Include reason for ambiguous markers, explaining the evidence that resolves scope or identity. Mapped decisions are immutable; correct mistakes in a fresh inventory.

For other dispositions provide occurrence_id, status and a specific reason, without claims:

- AMBIGUOUS: multiple plausible scopes or references. Seek clarification.
- UNRESOLVED: mapping is missing. Request the corresponding bibliography or source.
- NOT_CITATION: verified false positive, e.g. an equation label.
- SKIPPED: out of requested scope or blocked for a documented reason.

Run status and validate. Validation fails on pending candidates or no detected candidates. Accounted means every detected marker has a disposition, not that every claim is verified. Report skipped and unresolved items, warnings and detection gaps explicitly. Counts distinguish candidate markers, bibliography entries (not deduplicated publications), unique mapped reference IDs, atomic claims and claim/reference pairs.

## Verify each selected source

Resolve each reference following SKILL.md. When a paper is selected, run init-claim --inventory DIR --workdir FRESH_DIR --occurrence-id CIT-001 --claim-id CLM-001 --reference-id REF-001 with the appropriate identity and access attestations. Continue the evidence workflow in SKILL.md. For a grouped citation, review all individual sources before submitting a collective assessment. Track outstanding pairs and conflicting results explicitly. Synthesis never counts votes and does not constitute a manuscript-wide report.
