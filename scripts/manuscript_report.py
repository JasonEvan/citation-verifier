"""Aggregate manuscript audit results without treating missing work as a verdict."""
from collections import Counter
import json
from pathlib import Path
from jsonschema import Draft202012Validator
from citation_matrix import build_matrix, markdown_table
from identity import doi

_SCHEMA = Draft202012Validator(json.loads(
    (Path(__file__).resolve().parents[1] / 'schemas/manuscript-report.schema.json').read_text(encoding='utf-8')))


_CONCLUSIVE = {'SUPPORTED', 'PARTIALLY_SUPPORTED', 'OVERGENERALIZED', 'UNSUPPORTED', 'CONTRADICTED', 'MISATTRIBUTED'}
_INVALID = {'REFERENCE_NOT_FOUND', 'IDENTITY_UNCONFIRMED', 'METADATA_MISMATCH',
            'DOI_MISMATCH', 'VERSION_MISMATCH', 'RETRACTED', 'RETRACTION'}


def build(data, decisions, resolutions, pairs, syntheses, *, blocks=()):
    references = {r['id']: r for r in data['references']}
    claims = {}
    occurrences = []
    for occurrence in data['occurrences']:
        decision = decisions.get(occurrence['id'])
        occurrences.append({'occurrence': occurrence, 'decision': decision})
        if not decision or decision['status'] != 'MAPPED':
            continue
        for item in decision['claims']:
            claim = claims.setdefault(item['id'], {'id': item['id'], 'atomic': item['atomic'],
                                                    'occurrences': [], 'references': {}})
            claim['occurrences'].append(occurrence)
            for ref in item['reference_ids']:
                claim['references'].setdefault(ref, []).append(occurrence['id'])

    results = []
    verdicts = Counter()
    audited = conclusive = revisions = humans = 0
    for claim in claims.values():
        details = []
        for ref, locations in claim['references'].items():
            pair = pairs.get((claim['id'], ref), {'status': 'PENDING', 'reason': 'Audit not available', 'report': None})
            details.append({'reference_id': ref, 'occurrence_ids': locations,
                            'reference': references[ref], 'resolution': resolutions.get(ref),
                            'status': pair['status'], 'reason': pair.get('reason'),
                            'report': pair.get('report')})
        synthesis = syntheses.get(claim['id'])
        complete_pairs = all(d['status'] == 'FINAL' and d['report'] is not None for d in details)
        assessments = [d['report']['assessment'] for d in details if d['status'] == 'FINAL' and d['report'] is not None]
        multi = len(details) > 1
        processed = complete_pairs and (not multi or synthesis is not None)
        assessment = synthesis if multi else (assessments[0] if assessments else None)
        verdict = assessment.get('verdict') if processed and assessment else None
        human = (any(a.get('human_review', False) for a in assessments)
                 or any(d['status'] == 'CONFLICT' for d in details)
                 or bool(synthesis and synthesis.get('human_review')))
        revision = any(a.get('revision') for a in assessments) or bool(synthesis and synthesis.get('synthesis', {}).get('revision'))
        is_conclusive = processed and verdict in _CONCLUSIVE and not human
        audited += int(complete_pairs)
        conclusive += int(is_conclusive)
        humans += int(human)
        revisions += int(bool(revision))
        if verdict:
            verdicts[verdict] += 1
        results.append({'id': claim['id'], 'atomic': claim['atomic'], 'occurrences': claim['occurrences'],
                        'references': details, 'synthesis': synthesis, 'verdict': verdict,
                        'audited': complete_pairs, 'processed': processed, 'conclusive': is_conclusive,
                        'human_review': human, 'revision': bool(revision)})

    dispositions = Counter((item['decision'] or {}).get('status', 'PENDING') for item in occurrences)
    issues = []
    identities = set()
    invalid = inaccessible = 0
    for ref in data['references']:
        resolution = resolutions.get(ref['id'])
        identifier = (resolution or {}).get('doi') or ref.get('identifier')
        identities.add(('identifier', doi(identifier) or identifier.strip()) if identifier else
                       ('bibliography', ' '.join(ref['bibliography'].casefold().split())))
        flags = (resolution or {}).get('issues', [])
        bad = bool(set(flags) & _INVALID) or bool(resolution and resolution.get('status') in ('CONFLICT', 'AMBIGUOUS'))
        unavailable = bool(resolution and not resolution.get('source'))
        invalid += int(bad)
        inaccessible += int(unavailable)
        issues.append({'reference': ref, 'resolution': resolution, 'invalid_or_inconsistent': bad,
                       'inaccessible': unavailable})
    count = len(results)
    incomplete_occurrences = sum(dispositions[k] for k in ('PENDING', 'SKIPPED', 'UNRESOLVED', 'AMBIGUOUS'))
    limitations = ['Citation detection and reference identity are not exhaustive; inspect the manuscript and sources.',
                   'Coverage is measured over mapped atomic claims, not undetected claims or citations.',
                   'Inaccessible counts include resolved records without a source; references not checked are not counted as inaccessible.']
    limitations.extend(data.get('warnings', []))
    skipped = sum(any(d['status'] == 'SKIPPED' for d in c['references']) for c in results)
    summary = {'status': 'COMPLETE' if count and not incomplete_occurrences and conclusive == count else 'INCOMPLETE',
               'skipped_claims': skipped, 'unresolved_claims': count - conclusive - skipped,
               'pair_counts': dict(Counter(d['status'] for c in results for d in c['references'])),
               'atomic_claims': count, 'audited_claims': audited, 'coverage': audited / count if count else 0.0,
               'processed_claims': sum(c['processed'] for c in results),
               'conclusive_claims': conclusive, 'conclusive_coverage': conclusive / count if count else 0.0,
               'bibliography_entries': len(references), 'unique_references': len(identities),
               'cited_references': len({d['reference_id'] for c in results for d in c['references']}),
               'candidate_occurrences': len(occurrences),
               'in_text_occurrences': len(occurrences) - dispositions['NOT_CITATION'] - dispositions['PENDING'],
               'dispositions': dict(dispositions), 'skipped_occurrences': dispositions['SKIPPED'],
               'unresolved_occurrences': dispositions['UNRESOLVED'] + dispositions['AMBIGUOUS'] + dispositions['PENDING'],
               'verdict_distribution': dict(verdicts), 'invalid_or_inconsistent_references': invalid,
               'inaccessible_references': inaccessible, 'human_review_claims': humans,
               'revision_claims': revisions, 'limitations': limitations}
    matrix = build_matrix(occurrences, results, blocks)
    output = {'schema_version': '1.1', 'inputs': data.get('inputs', {}), 'summary': summary, 'claims': results,
              'occurrences': occurrences, 'references': issues, 'citation_matrix': matrix}
    _SCHEMA.validate(output)
    return output


def markdown(report):
    lines = ['# Manuscript citation audit', '']
    from finalization import metadata_lines
    lines.extend(metadata_lines(report))

    def field(label, value):
        if value is None:
            return
        lines.extend(['', f'**{label}**', ''])
        lines.extend('    ' + line for line in str(value).splitlines() or [''])

    summary = report['summary']
    field('Status', summary['status'])
    field('Coverage', f"{summary['audited_claims']}/{summary['atomic_claims']} audited; "
          f"{summary['conclusive_claims']}/{summary['atomic_claims']} conclusive")
    for key in ('bibliography_entries', 'unique_references', 'cited_references', 'candidate_occurrences',
                'in_text_occurrences', 'skipped_occurrences', 'unresolved_occurrences',
                'skipped_claims', 'unresolved_claims', 'processed_claims',
                'invalid_or_inconsistent_references', 'inaccessible_references', 'human_review_claims', 'revision_claims'):
        field(key.replace('_', ' ').title(), summary[key])
    for verdict, count in summary['verdict_distribution'].items():
        field('Verdict ' + verdict, count)
    for limitation in summary['limitations']:
        field('Limitation', limitation)
    lines.append('')
    lines.extend(markdown_table(report['citation_matrix']))
    lines.extend(['', '## Claims'])
    for claim in report['claims']:
        lines.extend(['', '### ' + claim['id']])
        field('Atomic claim', claim['atomic'])
        field('Processing', 'Final' if claim['processed'] else 'Incomplete')
        field('Verdict', claim['verdict'] or 'Not yet conclusive')
        field('Human review required', 'Yes' if claim['human_review'] else 'No')
        for occurrence in claim['occurrences']:
            field('Manuscript location', occurrence['location'])
            field('Statement and citation', occurrence['statement'])
            field('Citation marker', occurrence['citation'])
        synthesis = claim['synthesis']
        if synthesis:
            for key in ('explanation', 'limitations', 'revision'):
                field('Synthesis ' + key, synthesis['synthesis'].get(key))
            for contribution in synthesis['synthesis'].get('contributions', []):
                field('Contribution ' + contribution['reference_id'], contribution['explanation'])
        for detail in claim['references']:
            field('Reference ' + detail['reference_id'], detail['reference']['bibliography'])
            field('Pair status', detail['status'])
            field('Reason', detail['reason'])
            pair = detail['report']
            if pair:
                assessment = pair['assessment']
                for key in ('identifier', 'access', 'identity', 'sha256'):
                    field(key.title(), pair.get('reference', {}).get(key))
                for key in ('verdict', 'explanation', 'limitations', 'revision', 'human_review'):
                    field(key.replace('_', ' ').title(), assessment.get(key))
                review = pair.get('review', {})
                field('Review status', review.get('status'))
                field('Review mode', review.get('mode'))
                field('Reconciliation', review.get('rationale'))
                for reason in review.get('reasons', []):
                    field('Review trigger', reason)
                groups = [('Evidence', pair.get('anchors', []))]
                if review.get('choice'):
                    for role in ('primary', 'secondary'):
                        if role in review:
                            label = f'{role.title()} reading (not the final verdict)'
                            field(label, review[role]['verdict'])
                            field(label + ' explanation', review[role]['explanation'])
                            if not pair['anchors'] or review[role]['evidence'] != assessment['evidence']:
                                groups.append((label, review[role + '_anchors']))
                for label, anchors in groups:
                    for anchor in anchors:
                        field(label + ' quote', anchor.get('quote'))
                        for key, value in anchor.items():
                            if key != 'quote':
                                field('Anchor ' + key.replace('_', ' '), value)
    lines.extend(['', '## Citation occurrences'])
    for item in report['occurrences']:
        occurrence, decision = item['occurrence'], item['decision']
        field('Occurrence ' + occurrence['id'], f"{occurrence['citation']} — {occurrence['location']}")
        field('Disposition', decision['status'] if decision else 'PENDING')
        field('Reason', decision.get('reason') if decision else None)
    lines.extend(['', '## Reference issues'])
    for item in report['references']:
        field('Reference ' + item['reference']['id'], item['reference']['bibliography'])
        resolution = item['resolution']
        if resolution:
            field('Resolution status', resolution.get('status'))
            field('Notice check', resolution.get('notice_status'))
            field('DOI', resolution.get('doi'))
            for issue in resolution.get('issues', []):
                field('Issue', issue)
            for warning in resolution.get('warnings', []):
                field('Warning', warning)
        else:
            field('Resolution', 'Not checked')
    return '\n'.join(lines) + '\n'
