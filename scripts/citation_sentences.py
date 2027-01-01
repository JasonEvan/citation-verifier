"""Locate citation-bearing sentences without altering manuscript text."""
from bisect import bisect_left, bisect_right
import re


_PAGE = re.compile(r'^page (\d+)$', re.I)
_REFERENCE_HEADING = re.compile(r'(?im)^\s*(?:references|bibliography|works cited|literature cited|daftar pustaka)\s*[.:]?\s*$')
_ABBREVIATIONS = {'mr', 'mrs', 'ms', 'dr', 'prof', 'sr', 'jr', 'st', 'vs', 'etc',
                  'fig', 'figs', 'eq', 'eqs', 'ref', 'refs', 'no', 'vol', 'pp',
                  'e.g', 'i.e', 'et al', 'cf', 'approx', 'inc'}
_CLOSERS = '"\'”’)]}'


_TRAILING_MARKERS = re.compile(r'(?:\s*(?:\[[^\]\n]+\]|\([^()\n]*\d{4}[^()\n]*\)|[⁰¹²³⁴⁵⁶⁷⁸⁹]+))+')


def _boundaries(text):
    """Return sentence ends and ambiguous period positions."""
    ends, uncertain = [], set()
    for match in re.finditer(r'[.!?]+', text):
        start, end = match.span()
        punctuation = match.group()
        if punctuation == '.':
            if start and end < len(text) and text[start - 1].isdigit() and text[end].isdigit():
                continue
            word = re.search(r'([\w.]+|et\s+al)$', text[max(0, start - 24):start], re.I)
            token = ' '.join(word.group().lower().split()) if word else ''
            if token in _ABBREVIATIONS or (len(token) == 1 and token.isalpha()):
                continue
            if re.fullmatch(r'(?:[a-z]\.)+[a-z]', token, re.I):
                continue
            if len(token) <= 3 and token.isalpha() and re.match(r'\s+[a-z]', text[end:end + 16]):
                uncertain.add(end)
        while end < len(text) and text[end] in _CLOSERS:
            end += 1
        chain = _TRAILING_MARKERS.match(text, end)
        if chain:
            end = chain.end()
        if (end == len(text) or text[end].isspace()) and (not ends or end > ends[-1]):
            ends.append(end)
    return ends, uncertain


def _consecutive_pages(first, second):
    a, b = _PAGE.fullmatch(first['location']), _PAGE.fullmatch(second['location'])
    return bool(a and b and int(b[1]) == int(a[1]) + 1)


def _continues(first, second):
    left, right = first['text'].rstrip(), second['text'].lstrip()
    return bool(left and right and not first.get('heading') and not second.get('heading')
                and not _REFERENCE_HEADING.search(left) and not _REFERENCE_HEADING.search(right)
                and left[-1] not in '.!?"”' and right[0].islower())


def _sentence(text, start, end, boundaries=None):
    ends, uncertain = boundaries or _boundaries(text)
    left, right = bisect_right(ends, start), bisect_left(ends, end)
    before = ends[left - 1] if left else 0
    after = ends[right] if right < len(ends) else len(text)
    if before in uncertain or after in uncertain:
        return None
    while before < start and text[before].isspace():
        before += 1
    while after > end and text[after - 1].isspace():
        after -= 1
    return before, after


def ordered_sentences(occurrences, blocks):
    """Yield (report item, exact excerpt, locator, scope) in manuscript order."""
    blocks = list(blocks)
    locations = {}
    for index, block in enumerate(blocks):
        locations.setdefault(block['location'], []).append(index)

    prepared = []
    for order, item in enumerate(occurrences):
        if (item.get('decision') or {}).get('status') == 'NOT_CITATION':
            continue
        occurrence = item['occurrence']
        location = occurrence['location']
        statement = occurrence.get('statement', '')
        indices = locations.get(location, [])
        index = next((i for i in indices if blocks[i]['text'] == statement),
                     indices[0] if len(indices) == 1 else None)
        text = blocks[index]['text'] if index is not None else statement
        start, end = occurrence.get('start'), occurrence.get('end')
        marker = occurrence.get('citation')
        valid = (isinstance(start, int) and isinstance(end, int) and isinstance(marker, str)
                 and 0 <= start < end <= len(text) and text[start:end] == marker
                 and (not statement or statement == text))
        offset = start if valid else float('inf')
        prepared.append((index if index is not None else len(blocks), offset, order,
                         item, text, location, start, end, valid, index))

    if blocks:
        prepared.sort(key=lambda row: row[:3])
    else:
        # Keep locations in input order, sorting offsets only within the same block.
        group_order = {}
        for row in prepared:
            group_order.setdefault((row[5], row[4]), len(group_order))
        prepared.sort(key=lambda row: (group_order[(row[5], row[4])], row[1], row[2]))

    previous_text = None
    for _, _, _, item, text, location, start, end, valid, index in prepared:
        if not valid:
            yield item, text, location, 'context'
            continue
        if text is not previous_text:
            previous_text = text
            heading = _REFERENCE_HEADING.search(text)
            body = text[:heading.start()] if heading else text
            boundaries = _boundaries(body)
        if end > len(body):
            yield item, text, location, 'context'
            continue
        span = _sentence(body, start, end, boundaries)
        if span is None:
            yield item, body.rstrip() if body is not text else text, location, 'context'
            continue
        begin, finish = span
        excerpt = body[begin:finish]
        loc = location
        if heading and finish == len(body) and not body.rstrip().endswith(('.', '!', '?')):
            yield item, body.rstrip(), location, 'context'
            continue
        if index is not None and begin == len(text) - len(text.lstrip()) and index > 0:
            previous = blocks[index - 1]
            if _consecutive_pages(previous, blocks[index]) and _continues(previous, blocks[index]):
                prior_span = _sentence(previous['text'], len(previous['text']) - 1, len(previous['text']))
                if prior_span:
                    excerpt = previous['text'][prior_span[0]:].rstrip() + '\n' + excerpt
                    loc = previous['location'] + ' – ' + location
        if index is not None and not text[finish:].strip() and index + 1 < len(blocks):
            following = blocks[index + 1]
            if _consecutive_pages(blocks[index], following) and _continues(blocks[index], following):
                next_start = len(following['text']) - len(following['text'].lstrip())
                next_span = _sentence(following['text'], next_start, next_start + 1)
                if next_span:
                    excerpt += '\n' + following['text'][next_start:next_span[1]]
                    loc += ' – ' + following['location']
        yield item, excerpt, loc, 'sentence'
