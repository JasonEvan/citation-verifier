"""One local reference per audit. No network or model calls."""
import hashlib
import json
from pathlib import Path

import pypdf
from jsonschema import Draft202012Validator
from identity import doi, header
from evidence import anchor, prepare
from passages import blocks
from semantics import evaluate
import source_cache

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
    prepare(db)
    if args.ocr != 'off':
        if not pdf:
            raise ValueError('OCR requires a PDF source')
        source['ocr'] = dict(mode=args.ocr, language=args.ocr_language, pages=[], warnings=[])
    inventory = getattr(args, 'inventory', None)
    cache_key = source_cache.key(source['sha256'], path.suffix.lower(), args.ocr, args.ocr_language) if isinstance(inventory, Path) else None
    cached = source_cache.load(inventory, cache_key) if cache_key else None
    if cached is not None:
        ocr = cached['ocr']
        if ((args.ocr == 'off' and ocr is not None)
                or (args.ocr != 'off' and (ocr is None or ocr['mode'] != args.ocr
                                           or ocr['language'] != args.ocr_language))):
            cached = None
    count = 0
    section = None
    rows = []
    cache_size = 0
    first_text = ''
    if cached is not None:
        if expected_doi and args.identity == 'CONFIRMED':
            observed = doi(header(cached['header']))
            if observed and observed != expected_doi:
                raise ValueError('DOI mismatch between source and intended reference')
        source['empty_pages'] = cached['empty_pages']
        if args.ocr != 'off':
            source['ocr'] = cached['ocr']
        for text, page, number, section, table, figure, used_ocr in cached['passages']:
            pid = db.execute('INSERT INTO passages VALUES (?,?,?)', (text, page, number)).lastrowid
            db.execute('INSERT INTO locations VALUES (?,?,?,?,?)', (pid, section, table, figure, used_ocr))
            count += 1
    for page, text in (() if cached is not None else extract(path)):
        used_ocr = False
        if args.ocr == 'force' or (args.ocr == 'auto' and not text.strip()):
            from page_images import ocr
            try:
                recognized = ocr(path, page, args.ocr_language)
            except ValueError as exc:
                if args.ocr == 'force':
                    raise
                source['ocr']['warnings'].append(f'PDF index {page}: {exc}')
            else:
                if recognized.strip():
                    text = recognized
                    used_ocr = True
                    source['ocr']['pages'].append(page)
                else:
                    source['ocr']['warnings'].append(f'PDF index {page}: OCR produced no text')
        if page in (None, 0):
            first_text = header(text)
        if page in (None, 0) and expected_doi and args.identity == 'CONFIRMED':
            observed = doi(header(text))
            if observed and observed != expected_doi:
                raise ValueError('DOI mismatch between source and intended reference')
        if not text.strip() and page is not None:
            source['empty_pages'].append(page)
        for number, block in enumerate(blocks(text, section), 1):
            section = block['section']
            pid = db.execute('INSERT INTO passages VALUES (?,?,?)', (block['text'], page, number)).lastrowid
            db.execute('INSERT INTO locations VALUES (?,?,?,?,?)',
                       (pid, section, block['table'], block['figure'], used_ocr))
            count += 1
            if cache_key and rows is not None:
                row = [block['text'], page, number, section, block['table'], block['figure'], used_ocr]
                cache_size += sum(len(value) * 6 if isinstance(value, str) else 32 for value in row)
                if cache_size > source_cache._LIMIT // 2:
                    rows = None
                else:
                    rows.append(row)
    if not count:
        source['access'] = 'EXTRACTION_FAILED'
    elif source['empty_pages'] and source['access'] == 'FULL_TEXT':
        source['access'] = 'PARTIAL_TEXT'
    check(source, 'reference')
    db.execute('INSERT INTO audit VALUES (?,?,NULL)', (json.dumps(claim), json.dumps(source)))
    if cache_key and cached is None and rows is not None and digest(path) == source['sha256']:
        source_cache.store(inventory, cache_key, dict(header=first_text, empty_pages=source['empty_pages'],
                                                     ocr=source.get('ocr'), passages=rows))
    result = dict(claim=claim, reference=source, passages=count)
    if isinstance(inventory, Path):
        result['cache_hit'] = cached is not None
    return result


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
    if verdict in ('AMBIGUOUS', 'UNVERIFIABLE') and not assessment['human_review']:
        raise ValueError('Flag this assessment for human review')
    if verdict == 'UNSUPPORTED' and 'supports' in relations:
        raise ValueError('Reconcile the supporting excerpt before declaring absence of support')


def _inspection(db, assessment, reviewer):
    seen = set()
    counter_search = False
    for params, hits in db.execute('SELECT params,hits FROM searches'):
        counter_search |= json.loads(params)['contradictions']
        for hit in json.loads(hits):
            seen.add(hit['passage_id'])
            seen.update(hit['context'])
    if reviewer and (not seen or any(item['passage_id'] not in seen for item in assessment['evidence'])):
        raise ValueError('Reviewer must inspect the original passages in this packet before submitting')
    if assessment['verdict'] == 'UNSUPPORTED':
        if not counter_search or len(seen) != db.execute('SELECT count(*) FROM passages').fetchone()[0]:
            raise ValueError('UNSUPPORTED requires a counterevidence search and full passage coverage')


def result(db, claim, source, assessment, *, reviewer=False, check_search=True):
    enforce(assessment, source)
    anchors = [anchor(db, item) for item in assessment['evidence']]
    reasons = evaluate(claim, assessment, source)
    if check_search and (reviewer or assessment['verdict'] == 'UNSUPPORTED'):
        _inspection(db, assessment, reviewer)
    return dict(schema_version='1.1', scope='one claim, one local reference', claim=claim,
                reference=source, assessment=assessment, anchors=anchors, review=dict(reasons=reasons))


def inspect_audit(db, hashes=None):
    row = db.execute('SELECT * FROM audit').fetchone()
    claim, source, assessment = (json.loads(value) if value else None for value in row)
    path = Path(source['path'])
    if hashes is None:
        observed = digest(path)
    else:
        if path not in hashes:
            hashes[path] = digest(path)
        observed = hashes[path]
    if observed != source['sha256']:
        raise ValueError('Source changed since indexing; start a new audit')
    return claim, source, assessment
