"""Project validated pair reports onto citation occurrences, never onto a whole citation group."""
import html
import re

from identity import doi


_STATUS = {
    'SUPPORTED': 'VALID', 'PARTIALLY_SUPPORTED': 'PARTIALLY VALID',
    'OVERGENERALIZED': 'OVERGENERALIZED', 'UNSUPPORTED': 'INVALID',
    'CONTRADICTED': 'INVALID', 'MISATTRIBUTED': 'INVALID',
    'UNVERIFIABLE': 'UNVERIFIABLE', 'AMBIGUOUS': 'AMBIGUOUS',
}


def evidence_text(anchor):
    location = []
    if anchor['pdf_page_index'] is not None:
        location.append(f"PDF index {anchor['pdf_page_index']}")
    for key in ('section', 'table', 'figure'):
        if anchor.get(key):
            location.append(f'{key}: {anchor[key]}')
    location.extend((f"block {anchor['paragraph']}", f"passage {anchor['passage_id']}",
                     f"offset {anchor['character_offset']}"))
    if anchor.get('ocr'):
        location.append('OCR')
    text = f"{anchor['relation']}: “{anchor['quote']}”\n" + ', '.join(location)
    if anchor.get('visual'):
        text += '\nVisual interpretation (not a quotation): ' + anchor['visual']['note']
    return text


def _pair_fields(detail, synthesis):
    ref = detail['reference']
    processing = detail['status']
    pair = detail['report'] if processing == 'FINAL' else None
    result = dict(reference_id=detail['reference_id'], bibliography=ref['bibliography'],
                  doi=doi(ref.get('identifier')) or doi(ref['bibliography']) or doi((detail['resolution'] or {}).get('doi')),
                  processing=processing, explanation=detail['reason'], human_review=processing == 'CONFLICT',
                  verdict=None, evidence=[], revision=None,
                  status='UNVERIFIABLE' if processing == 'BLOCKED' else 'NOT AUDITED')
    if processing == 'FINAL':
        if not pair:
            raise ValueError('Missing final pair report')
        assessment = pair['assessment']
        verdict = assessment['verdict']
        result.update(status=_STATUS[verdict], verdict=verdict, evidence=pair['anchors'],
                      human_review=assessment['human_review'] or bool(synthesis and synthesis['human_review']),
                      explanation=assessment['explanation'], revision=assessment.get('revision'))
    return result


def build_matrix(occurrences, claims, blocks):
    from citation_sentences import ordered_sentences

    # Use the mapping on this occurrence, not the union of references on repeated claims.
    pairs = {}
    for claim in claims:
        for detail in claim['references']:
            fields = _pair_fields(detail, claim['synthesis'])
            for oid in detail['occurrence_ids']:
                pairs[oid, claim['id'], detail['reference_id']] = fields
    remaining = {item['occurrence']['id'] for item in occurrences
                 if (item['decision'] or {}).get('status') != 'NOT_CITATION'}
    rows = []
    for item, sentence, location, scope in ordered_sentences(occurrences, blocks):
        occurrence = item['occurrence']
        oid = occurrence['id']
        if oid not in remaining:
            raise ValueError(f'Unexpected or duplicate matrix occurrence: {oid}')
        remaining.remove(oid)
        base = dict(occurrence_id=oid, citation=occurrence['citation'], sentence=sentence,
                    location=location, scope=scope)
        decision = item['decision'] or {'status': 'PENDING'}
        state = decision['status']
        if state != 'MAPPED':
            rows.append(dict(base, number=len(rows) + 1, claim_id=None, atomic=None, reference_id=None,
                             bibliography=None, doi=None, processing=state, verdict=None,
                             status='AMBIGUOUS' if state == 'AMBIGUOUS' else 'NOT AUDITED',
                             human_review=state in ('AMBIGUOUS', 'UNRESOLVED'),
                             explanation=decision.get('reason'), revision=None, evidence=[]))
            continue
        for claim in decision['claims']:
            for rid in claim['reference_ids']:
                fields = pairs.pop((oid, claim['id'], rid), None)
                if fields is None:
                    raise ValueError(f'No unique matrix mapping for {oid}, {claim["id"]}, {rid}')
                rows.append(dict(base, number=len(rows) + 1, claim_id=claim['id'], atomic=claim['atomic'], **fields))
    if remaining or pairs:
        raise ValueError('Citation matrix does not account for the inventory')
    return rows


def _cell(value):
    # Encode Markdown syntax before introducing our own line breaks. A backslash
    # escape alone is insufficient for table pipes preceded by untrusted slashes.
    text = html.escape(str(value), quote=False)
    text = re.sub(r'[|\\`*_\[\]~!$]', lambda m: f'&#{ord(m[0])};', text)
    return '<br>'.join(text.splitlines())


def markdown_table(rows):
    yield '## Citation Evidence Matrix'
    yield ''
    if not rows:
        yield 'No citation candidates to display. Check detection and coverage above.'
        return
    yield 'One row per occurrence, atomic claim and reference. Status concerns this pair only. PDF indices start at 0.'
    yield ''
    yield '| No. | Manuscript location / marker | Original sentence | Atomic claim | Reference | Source evidence and location | Status | Explanation |'
    yield '| ---: | --- | --- | --- | --- | --- | --- | --- |'
    for row in rows:
        locator = f"{row['occurrence_id']} · {row['location']} · {row['citation']}"
        if row['scope'] == 'context':
            locator += ' (context; check boundaries)'
        atomic = f"{row['claim_id']}: {row['atomic']}" if row['claim_id'] else '—'
        ref = f"{row['reference_id']}: {row['bibliography']}" if row['reference_id'] else '—'
        if row['doi'] and row['doi'] not in ref:
            ref += '\nDOI: ' + row['doi']
        evidence = '\n'.join(f'{i}. {evidence_text(a)}' for i, a in enumerate(row['evidence'], 1))
        status = row['status']
        if row['human_review']:
            status += ' · HUMAN REVIEW REQUIRED'
        status += '\n' + (row['verdict'] or row['processing'])
        cells = (row['number'], locator, row['sentence'], atomic, ref, evidence or '—', status,
                 row['explanation'] or '—')
        yield '| ' + ' | '.join(map(_cell, cells)) + ' |'
