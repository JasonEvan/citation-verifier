"""Evidence search: lexical candidates, never semantic verdicts."""
import json
import re
from decimal import Decimal, InvalidOperation


# Keep the sign and percent unit, not just FTS tokens. English decimal notation.
_NUMBER = re.compile(
    r'(?<![\w.])([+−-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)'
    r'(?:[eE][+−-]?\d+)?)(?:[ \t]*(%|percent\b))?(?!\d|\.\d)', re.I)
_CUES = ('no', 'not', 'neither', 'without', 'failed', 'failure', 'null', 'nonsignificant',
         'non significant', 'insignificant', 'unchanged', 'contrary', 'contradicts', 'however',
         'inconsistent', 'lower', 'worse', 'decreased', 'declined', 'limitations', 'unlikely')
_SELECT = '''SELECT p.rowid AS passage_id, p.text, p.pdf_page_index, p.paragraph,
                    l.section, l.table_label AS "table", l.figure_label AS figure,
                    coalesce(l.ocr, 0) AS ocr'''
_FROM = ' FROM passages AS p LEFT JOIN locations AS l ON l.passage_id=p.rowid'


def prepare(db):
    # Keep old FTS rowids intact: already issued anchors must never be renumbered.
    db.execute('''CREATE TABLE IF NOT EXISTS locations (
        passage_id INTEGER PRIMARY KEY, section TEXT, table_label TEXT, figure_label TEXT, ocr INTEGER)''')
    db.execute('''CREATE TABLE IF NOT EXISTS searches (
        id INTEGER PRIMARY KEY, searched_at TEXT DEFAULT CURRENT_TIMESTAMP, params TEXT, hits TEXT)''')
    db.execute('''CREATE TABLE IF NOT EXISTS page_views (
        page_index INTEGER, image_sha256 TEXT, dpi INTEGER, PRIMARY KEY(page_index, image_sha256))''')


def _value(match):
    try:
        return Decimal(match[1].replace(',', '').replace('−', '-')), bool(match[2])
    except InvalidOperation:
        return None


def _numeric_filter(raw):
    match = _NUMBER.fullmatch(raw.strip())
    expected = _value(match) if match else None
    if expected is None:
        raise ValueError('Expected a signed decimal, scientific number or percentage')
    return lambda text: any(_value(m) == expected for m in _NUMBER.finditer(text))


def _terms(terms):
    return '(' + ' OR '.join(f'"{term}"' for term in terms) + ')'


def _page(args):
    if not 1 <= args.limit <= 100 or args.offset < 0:
        raise ValueError('Use limit 1..100 and a nonnegative offset')
    return args.limit, args.offset


def history(db, args):
    rows = db.execute('SELECT * FROM searches ORDER BY id DESC LIMIT ? OFFSET ?', _page(args))
    return [dict(id=r['id'], searched_at=r['searched_at'], params=json.loads(r['params']),
                 hits=json.loads(r['hits'])) for r in rows]


def search(db, args):
    if not 0 <= args.context <= 10:
        raise ValueError('Context must be between 0 and 10 blocks on each side')
    if args.phrase and not args.query:
        raise ValueError('--phrase requires --query')
    filters, params, expressions = [], [], []
    if args.query is not None:
        words = re.findall(r'[^\W_]+', args.query)
        if not words:
            raise ValueError('Query needs at least one word or number')
        expressions.append(_terms([' '.join(words)] if args.phrase else dict.fromkeys(words)))
    if args.contradictions:
        expressions.append(_terms(_CUES))
    if expressions:
        filters.append('passages MATCH ?')
        params.append(' AND '.join(expressions))
    if args.number is not None:
        db.create_function('numeric_match', 1, _numeric_filter(args.number), deterministic=True)
        filters.append('numeric_match(p.text)')
    if args.section is not None:
        filters.append('instr(lower(l.section),lower(?)) > 0')
        params.append(args.section)
    for field, label in [('table_label', args.table), ('figure_label', args.figure)]:
        if label is not None:
            filters.append(f'l.{field} IS NOT NULL')
            if label:
                filters.append(f'l.{field} = ? COLLATE NOCASE')
                params.append(label)
    if args.page_index is not None:
        if args.page_index < 0:
            raise ValueError('PDF index must be nonnegative')
        filters.append('p.pdf_page_index = ?')
        params.append(args.page_index)
    if args.passage_id is not None:
        filters.append('p.rowid = ?')
        params.append(args.passage_id)
    sql = _SELECT + (', bm25(passages) AS bm25' if expressions else '') + _FROM
    if filters:
        sql += ' WHERE ' + ' AND '.join(filters)
    sql += ' ORDER BY ' + ('bm25, ' if expressions else '') + 'p.rowid LIMIT ? OFFSET ?'
    rows = db.execute(sql, (*params, *_page(args)))
    budget = args.max_chars
    if budget is not None and budget < 2:
        raise ValueError('--max-chars must allow at least an empty JSON array')
    hits, logged = [], []
    for row in rows:
        hit = dict(row)
        pid = hit['passage_id']
        if args.context:
            # Do not apply retrieval filters to neighbors: a qualification may be on the next page.
            neighbors = db.execute(_SELECT + _FROM + ' WHERE p.rowid BETWEEN ? AND ? AND p.rowid != ? ORDER BY p.rowid',
                                   (pid - args.context, pid + args.context, pid))
            hit['context'] = [dict(r) for r in neighbors]
        if budget is not None:
            budget -= len(json.dumps(hit, ensure_ascii=False)) + 2
            if budget < 0:
                raise ValueError('Search exceeds --max-chars; reduce --limit/--context or increase the budget')
        hits.append(hit)
        logged.append(dict(passage_id=pid, context=[r['passage_id'] for r in hit.get('context', [])]))
    options = {k: v for k, v in vars(args).items() if k not in ('command', 'workdir')}
    db.execute('INSERT INTO searches(params,hits) VALUES (?,?)', (json.dumps(options), json.dumps(logged)))
    return hits


def anchor(db, evidence):
    row = db.execute(_SELECT + _FROM + ' WHERE p.rowid=?', (evidence['passage_id'],)).fetchone()
    if (row is None or not isinstance(evidence['quote'], str) or not evidence['quote'].strip()
            or evidence['quote'] not in row['text']):
        raise ValueError(f"Exact quote not found in passage {evidence['passage_id']}")
    visual = evidence.get('visual')
    if row['ocr'] and not visual:
        raise ValueError('OCR evidence requires visual verification of the original page')
    if visual and not db.execute('SELECT 1 FROM page_views WHERE page_index=? AND image_sha256=?',
                                 (row['pdf_page_index'], visual['image_sha256'])).fetchone():
        raise ValueError('Visual check does not match a rendered image of this page')
    return dict(evidence, pdf_page_index=row['pdf_page_index'], paragraph=row['paragraph'],
                character_offset=row['text'].index(evidence['quote']), section=row['section'],
                table=row['table'], figure=row['figure'], ocr=bool(row['ocr']))
