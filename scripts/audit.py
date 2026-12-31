"""One local reference per audit. No network or model calls."""
import hashlib
import json
import re
import sqlite3
from pathlib import Path

import pypdf
from jsonschema import Draft202012Validator
from identity import doi, header

SCHEMA = json.loads((Path(__file__).resolve().parents[1] / 'schemas/audit-result.schema.json').read_text(encoding='utf-8'))


def check(data, definition=None):
    schema = SCHEMA if not definition else {'$ref': f'#/$defs/{definition}', '$defs': SCHEMA['$defs']}
    error = next(Draft202012Validator(schema).iter_errors(data), None)
    if error:
        raise ValueError(f'{error.json_path}: {error.message}')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def extract(path):
    if path.suffix.lower() == '.txt':
        yield None, path.read_text(encoding='utf-8-sig')
    elif path.suffix.lower() == '.pdf':
        with path.open('rb') as stream:
            for index, page in enumerate(pypdf.PdfReader(stream).pages):
                yield index, page.extract_text()
    else:
        raise ValueError('Source must be UTF-8 .txt or .pdf')


def initialize(db, args):
    path = args.source.resolve(strict=True)
    if args.citation not in args.statement:
        raise ValueError('Citation marker missing from original statement')
    claim = dict(id=getattr(args, 'claim_id', 'CLM-001'), statement=args.statement, atomic=args.claim,
                 location=args.location, citation=args.citation)
    if hasattr(args, 'origin'):
        claim['origin'] = args.origin
    check(claim, 'claim')
    pdf = path.suffix.lower() == '.pdf'
    source = dict(bibliography=args.reference, identifier=args.identifier,
                  identity=args.identity, access=args.access, path=str(path),
                  sha256=digest(path), parser=f'pypdf {pypdf.__version__}' if pdf else 'utf-8',
                  empty_pages=[])
    if hasattr(args, 'resolution'):
        source['resolution'] = args.resolution
        if source['sha256'] != args.resolution['source']['sha256']:
            raise ValueError('Resolved paper changed during registration')
    expected_doi = doi(args.identifier) or doi(args.reference)
    if args.identity == 'CONFIRMED' and doi(args.reference) and doi(args.reference) != expected_doi:
        raise ValueError('DOI mismatch between reference and identifier')
    db.execute('BEGIN IMMEDIATE')
    db.execute('CREATE TABLE audit (claim TEXT, reference TEXT, assessment TEXT)')
    db.execute('CREATE VIRTUAL TABLE passages USING fts5(text, pdf_page_index UNINDEXED, paragraph UNINDEXED)')
    count = 0
    for page, text in extract(path):
        if page in (None, 0) and expected_doi and args.identity == 'CONFIRMED':
            observed = doi(header(text))
            if observed and observed != expected_doi:
                raise ValueError('DOI mismatch between source and intended reference')
        if not text.strip() and page is not None:
            source['empty_pages'].append(page)
        # Paragraphs are extraction blocks, not publisher paragraph numbers.
        for number, block in enumerate(re.split(r'\n[ \t]*\n+', text.strip()), 1):
            if block.strip():
                db.execute('INSERT INTO passages VALUES (?,?,?)', (block, page, number))
                count += 1
    if not count:
        source['access'] = 'EXTRACTION_FAILED'
    elif source['empty_pages'] and source['access'] == 'FULL_TEXT':
        source['access'] = 'PARTIAL_TEXT'
    check(source, 'reference')
    db.execute('INSERT INTO audit VALUES (?,?,NULL)', (json.dumps(claim), json.dumps(source)))
    return dict(claim=claim, reference=source, passages=count)


def search(db, args):
    if not 1 <= args.limit <= 100 or args.offset < 0:
        raise ValueError('Use limit 1..100 and a nonnegative offset')
    sql = 'SELECT rowid AS passage_id, text, pdf_page_index, paragraph FROM passages'
    params = []
    if args.query is not None:
        words = re.findall(r'[^\W_]+', args.query)
        if not words:
            raise ValueError('Query needs at least one word or number')
        terms = [' '.join(words)] if args.phrase else words
        params.append(' OR '.join(f'"{term}"' for term in terms))
        sql += ' WHERE passages MATCH ? ORDER BY rank, rowid'
    else:
        sql += ' ORDER BY rowid'
    rows = db.execute(sql + ' LIMIT ? OFFSET ?', (*params, args.limit, args.offset))
    return [dict(row) for row in rows]


def enforce(assessment, source):
    check(assessment, 'assessment')
    verdict = assessment['verdict']
    relations = {item['relation'] for item in assessment['evidence']}
    if source['identity'] != 'CONFIRMED' or source['access'] != 'FULL_TEXT':
        if verdict != 'UNVERIFIABLE':
            raise ValueError('Limited access or unconfirmed identity requires UNVERIFIABLE')
    issues = source.get('resolution', {}).get('issues', [])
    if set(issues) & {'RETRACTED', 'CORRECTED'} and not assessment['human_review']:
        raise ValueError('Publication notice requires human review')
    if verdict in ('SUPPORTED', 'PARTIALLY_SUPPORTED', 'OVERGENERALIZED') and 'supports' not in relations:
        raise ValueError('Missing supporting evidence')
    if verdict == 'SUPPORTED' and 'contradicts' in relations:
        raise ValueError('Conflicting evidence blocks SUPPORTED')
    if verdict == 'CONTRADICTED' and 'contradicts' not in relations:
        raise ValueError('Missing contradictory evidence')
    if verdict == 'MISATTRIBUTED' and not relations:
        raise ValueError('Quote the attribution context')
    if verdict in ('UNSUPPORTED', 'CONTRADICTED', 'AMBIGUOUS', 'MISATTRIBUTED') and assessment['review'] == 'NOT_REQUIRED':
        raise ValueError('Record a second review or mark PENDING')
    if (assessment['review'] == 'PENDING' or verdict in ('AMBIGUOUS', 'UNVERIFIABLE')) and not assessment['human_review']:
        raise ValueError('Flag this assessment for human review')
    if verdict == 'SUPPORTED' and assessment['review'] == 'PENDING':
        raise ValueError('Pending review blocks SUPPORTED')


def result(db, claim, source, assessment):
    enforce(assessment, source)
    anchors = []
    for evidence in assessment['evidence']:
        row = db.execute('SELECT * FROM passages WHERE rowid=?', (evidence['passage_id'],)).fetchone()
        if row is None or evidence['quote'] not in row['text']:
            raise ValueError(f"Exact quote not found in passage {evidence['passage_id']}")
        anchors.append(dict(evidence, pdf_page_index=row['pdf_page_index'], paragraph=row['paragraph'],
                            character_offset=row['text'].index(evidence['quote'])))
    report = dict(schema_version='1.0', scope='one claim, one local reference', claim=claim,
                  reference=source, assessment=assessment, anchors=anchors)
    check(report)
    return report


def inspect_audit(db):
    row = db.execute('SELECT * FROM audit').fetchone()
    claim, source, assessment = (json.loads(value) if value else None for value in row)
    if digest(Path(source['path'])) != source['sha256']:
        raise ValueError('Source changed since indexing; start a new audit')
    return claim, source, assessment
