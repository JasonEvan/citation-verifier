"""Validate and synthesize already-finalized claim/reference reports."""
import json
from pathlib import Path

from jsonschema import Draft202012Validator
from manuscript import _validate


SCHEMA = json.loads((Path(__file__).resolve().parents[1] / 'schemas/collective.schema.json').read_text(encoding='utf-8'))
VALIDATOR = Draft202012Validator(SCHEMA)


def combine(data: dict, decisions: dict, claim_id: str, reports: list[dict],
            submission: dict, resolutions: dict) -> dict:
    """Return a synthesis, rejecting incomplete, stale, or unsafe submissions.

    One finalized report is required per distinct reference, from any occurrence
    that currently maps that reference to the claim. The reports are retained
    intact; synthesis judgments are supplied by the caller, never voted on.
    """
    error = next(VALIDATOR.iter_errors(submission), None)
    if error:
        raise ValueError(f'{error.json_path}: {error.message}')
    _validate(data, decisions)
    occurrences = {item['id']: item for item in data['occurrences']}
    references = {item['id']: item for item in data['references']}
    mappings = {}
    atomic = None
    for occurrence_id, decision in decisions.items():
        if decision['status'] != 'MAPPED':
            continue
        for claim in decision['claims']:
            if claim['id'] != claim_id:
                continue
            if atomic is None:
                atomic = claim['atomic']
            elif atomic != claim['atomic']:
                raise ValueError('Inconsistent atomic claim')
            for ref in claim['reference_ids']:
                mappings.setdefault(ref, set()).add(occurrence_id)
    if not mappings:
        raise ValueError('No mapped references for claim')

    covered = {}
    for report in reports:
        claim, reference = report['claim'], report['reference']
        origin = claim.get('origin', {})
        ref = origin.get('reference_id')
        occurrence_id = origin.get('occurrence_id')
        if ref not in mappings or occurrence_id not in mappings[ref]:
            raise ValueError('Foreign or stale claim/reference occurrence mapping')
        if ref in covered:
            raise ValueError(f'Duplicate report for {ref}')
        occurrence = occurrences[occurrence_id]
        if (claim['id'] != claim_id or claim['atomic'] != atomic or
                origin.get('manuscript_sha256') != data['inputs']['manuscript']['sha256'] or
                any(claim[key] != occurrence[key] for key in ('statement', 'citation', 'location'))):
            raise ValueError(f'Stale claim provenance for {ref}')
        expected = references[ref]
        resolution = resolutions.get(ref)
        identifier = (resolution.get('doi') or expected['identifier']) if resolution else expected['identifier']
        if reference['bibliography'] != expected['bibliography'] or reference['identifier'] != identifier:
            raise ValueError(f'Stale bibliography for {ref}')
        if reference.get('resolution') != resolution:
            raise ValueError(f'Stale resolution for {ref}')
        if resolution and (not resolution.get('source') or
                           reference['sha256'] != resolution['source']['sha256']):
            raise ValueError(f'Stale resolved source for {ref}')
        covered[ref] = report
    if set(covered) != set(mappings):
        raise ValueError('Reports must cover every distinct mapped reference exactly once')
    contributions = [item['reference_id'] for item in submission['contributions']]
    if len(contributions) != len(set(contributions)) or set(contributions) != set(mappings):
        raise ValueError('Contributions must cover every distinct mapped reference exactly once')

    assessments = [report['assessment'] for report in covered.values()]
    verdicts = {assessment['verdict'] for assessment in assessments}
    disagreement = len(verdicts) > 1
    flagged = any(assessment['human_review'] for assessment in assessments)
    if (disagreement or flagged or submission['verdict'] in ('AMBIGUOUS', 'UNVERIFIABLE')) and not submission['human_review']:
        raise ValueError('Disagreement or unresolved review requires human review')
    verdict = submission['verdict']
    if verdict not in ('UNVERIFIABLE', 'AMBIGUOUS', 'SUPPORTED') and verdict not in verdicts:
        raise ValueError('No per-reference assessment substantiates this synthesis')
    if verdict == 'UNSUPPORTED' and verdicts != {'UNSUPPORTED'}:
        raise ValueError('Cannot conclude absence of support from incomplete or mixed evidence')
    if submission['revision'] and not any(a.get('revision') == submission['revision'] for a in assessments):
        raise ValueError('Use an evidence-checked pair revision or null')
    if submission['verdict'] == 'SUPPORTED':
        direct = any(a['verdict'] == 'SUPPORTED' for a in assessments)
        blockers = any(a['verdict'] not in ('SUPPORTED', 'PARTIALLY_SUPPORTED') or
                       a['human_review'] or any(e['relation'] == 'contradicts' for e in a['evidence'])
                       for a in assessments)
        if not direct or blockers or disagreement or submission['human_review']:
            raise ValueError('Collective SUPPORTED requires direct support without blockers or disagreement')

    return dict(claim_id=claim_id, atomic=atomic, verdict=verdict,
                human_review=submission['human_review'], synthesis=submission,
                disagreement=disagreement,
                source_verdicts={ref: report['assessment']['verdict'] for ref, report in covered.items()},
                reports=reports)


def markdown(combined: dict) -> str:
    lines = [f"# Collective claim synthesis — {combined['claim_id']}", '', f"## {combined['verdict']}"]

    def field(label, value):
        lines.extend(['', f'**{label}**', ''])
        lines.extend('    ' + line for line in str(value).splitlines())

    field('Atomic claim', combined['atomic'])
    synthesis = combined['synthesis']
    for key in ('explanation', 'limitations', 'revision', 'human_review'):
        if synthesis[key] is not None:
            field(key.replace('_', ' ').title(), synthesis[key])
    contributions = {c['reference_id']: c['explanation'] for c in synthesis['contributions']}
    for report in combined['reports']:
        ref = report['claim']['origin']['reference_id']
        lines.extend(['', f"## {ref} — {combined['source_verdicts'][ref]}"])
        field('Reference', report['reference']['bibliography'])
        field('Manuscript statement', report['claim']['statement'])
        field('Location', report['claim']['location'])
        field('Contribution', contributions[ref])
        field('Review', report['review']['status'])
        for anchor in report['anchors']:
            field('Evidence', anchor['quote'])
            field('Anchor', json.dumps({k: v for k, v in anchor.items() if k != 'quote'}, ensure_ascii=False))
    return '\n'.join(lines) + '\n'
