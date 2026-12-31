"""Validate and synthesize already-finalized claim/reference reports."""
import json
from pathlib import Path

from jsonschema import Draft202012Validator
from manuscript import _validate


SCHEMA = json.loads((Path(__file__).resolve().parents[1] / 'schemas/collective.schema.json').read_text(encoding='utf-8'))
VALIDATOR = Draft202012Validator(SCHEMA)


def index_claims(data, decisions):
    _validate(data, decisions)
    occurrences = {item['id']: item for item in data['occurrences']}
    references = {item['id']: item for item in data['references']}
    claims = {}
    for oid, decision in decisions.items():
        for claim in decision.get('claims', []):
            item = claims.setdefault(claim['id'], dict(atomic=claim['atomic'], mappings={}))
            for rid in claim['reference_ids']:
                item['mappings'].setdefault(rid, []).append(oid)
    return occurrences, references, claims


def _observations(record):
    """Ignore lookup time and cache hits, but never ignore changed metadata or notices."""
    if not record:
        return record
    stable = {k: v for k, v in record.items() if k != 'checked_at'}
    if 'checks' in stable:
        stable['checks'] = {provider: {k: v for k, v in check.items() if k != 'requests'}
                            for provider, check in stable['checks'].items()}
    return stable


def check_link(index, manuscript_hash, resolutions, cid, rid, claim, reference):
    occurrences, references, claims = index
    origin = claim.get('origin', {})
    oid = origin.get('occurrence_id')
    if origin.get('reference_id') != rid or oid not in claims.get(cid, {}).get('mappings', {}).get(rid, []):
        raise ValueError('Foreign or stale claim/reference occurrence mapping')
    if (claim['id'] != cid or claim['atomic'] != claims[cid]['atomic'] or
            origin.get('manuscript_sha256') != manuscript_hash or
            any(claim[key] != occurrences[oid][key] for key in ('statement', 'citation', 'location'))):
        raise ValueError(f'Stale claim provenance for {rid}')
    expected = references[rid]
    resolution = resolutions.get(rid)
    identifier = (resolution.get('doi') or expected['identifier']) if resolution else expected['identifier']
    if reference['bibliography'] != expected['bibliography'] or reference['identifier'] != identifier:
        raise ValueError(f'Stale bibliography for {rid}')
    if _observations(reference.get('resolution')) != _observations(resolution):
        raise ValueError(f'Stale resolution for {rid}')
    if resolution and (not resolution.get('source') or reference['sha256'] != resolution['source']['sha256']):
        raise ValueError(f'Stale resolved source for {rid}')


def combine(data: dict, decisions: dict, claim_id: str, reports: list[dict],
            submission: dict, resolutions: dict, *, index=None) -> dict:
    """Validate one reviewer synthesis, never determine a verdict by vote."""
    error = next(VALIDATOR.iter_errors(submission), None)
    if error:
        raise ValueError(f'{error.json_path}: {error.message}')
    index = index or index_claims(data, decisions)
    if claim_id not in index[2]:
        raise ValueError('No mapped references for claim')
    atomic = index[2][claim_id]['atomic']
    mappings = index[2][claim_id]['mappings']
    if len(mappings) < 2:
        raise ValueError('Collective synthesis requires multiple references')
    covered = {}
    for report in reports:
        claim, reference = report['claim'], report['reference']
        origin = claim.get('origin', {})
        ref = origin.get('reference_id')
        check_link(index, data['inputs']['manuscript']['sha256'], resolutions, claim_id, ref, claim, reference)
        if ref in covered:
            raise ValueError(f'Duplicate report for {ref}')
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
