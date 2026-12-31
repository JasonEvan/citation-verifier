"""Split extracted reference text into traceable, structurally labelled passages."""
import re


_HEADING = re.compile(
    r'^(?:abstract|introduction|background|materials and methods|methods|methodology|'
    r'results|discussion|conclusions?|limitations|references|bibliography|'
    r'appendi(?:x|ces)(?:\s+[A-Z0-9]+)?|acknowledg(?:e)?ments)\s*$', re.I
)
_NUMBERED = re.compile(r'^(?:\d+(?:\.\d+)*\.?|[IVX]+\.)\s+(.+)$')
_CAPTION = re.compile(r'^(table|fig(?:ure)?\.?)\s+([A-Z]?\d+[a-z]?)\b(.*)$', re.I)
_MENTION = re.compile(r'^\s+(?:shows?|presents?|illustrates?|depicts?|summari[sz]es?|'
                      r'describes?|reports?|lists?|provides?|contains?|indicates?|'
                      r'compares?|displays?|demonstrates?|was|were|is|are|'
                      r'and|in|of|for|from|as|below|above)\b', re.I)


def _heading(line):
    """Return the exact heading prefix, if this line has one."""
    candidate = line.strip()
    if not candidate:
        return None
    # A colon can introduce prose on the same line, but only known headings
    # are sufficiently unambiguous to recognize in that form.
    prefix = candidate.split(':', 1)[0]
    if _HEADING.fullmatch(prefix):
        return candidate[:len(prefix) + (1 if len(candidate) > len(prefix) else 0)]
    numbered = _NUMBERED.fullmatch(candidate)
    if numbered:
        title = numbered.group(1).strip()
        if (title[0].isalpha() and len(title) <= 100 and len(title.split()) <= 12
                and not re.search(r'[.!?;:]\s*$', title)):
            return candidate
    return None


def _caption(line):
    match = _CAPTION.match(line.strip())
    if not match:
        return None
    rest = match.group(3)
    if _MENTION.match(rest):
        return None
    # A label must end or be followed by a caption delimiter, not just a
    # reference embedded at the beginning of an ordinary sentence.
    if rest and not re.match(r'^\s*[.:\-–—]', rest):
        return None
    kind = 'table' if match.group(1).lower() == 'table' else 'figure'
    return kind, match.group(0)[:match.end(2)]


def _tabular(line):
    line = line.strip()
    return bool(line and (re.search(r'\S\s{2,}\S', line)
                          or re.search(r'\S\t+\S', line)
                          or line.count('|') >= 2))


def blocks(text: str, section: str | None = None):
    """Yield exact substrings of a page with conservative structural metadata.

    Pass the final block's section into the next page to retain context.
    Blank lines delimit paragraphs; headings, captions, and tabular rows also
    delimit blocks when extraction does not preserve paragraph spacing.
    """
    lines = text.splitlines(keepends=True)
    chunks = []
    current = []
    current_kind = None
    current_section = section
    current_label = None

    def flush():
        nonlocal current, current_kind, current_label
        if current:
            value = ''.join(current).strip()
            if value:
                chunks.append({'text': value, 'section': current_section,
                               'table': current_label if current_kind == 'table' else None,
                               'figure': current_label if current_kind == 'figure' else None,
                               '_kind': current_kind})
        current = []
        current_kind = None
        current_label = None

    for line in lines:
        stripped = line.strip()
        if not stripped:
            flush()
            continue
        heading = _heading(stripped)
        caption = _caption(stripped)
        if heading:
            flush()
            current_section = heading
            current = [line]
            current_kind = 'heading'
        elif caption:
            flush()
            current = [line]
            current_kind, current_label = caption
        elif _tabular(line):
            if current_kind != 'rows':
                flush()
            current_kind = 'rows'
            current.append(line)
        else:
            if current_kind in ('heading', 'table', 'figure', 'rows'):
                # Inline headings already include their prose and remain one block.
                flush()
            current_kind = 'prose'
            current.append(line)
    flush()

    # Caption and rows may be separated by a blank line, but not by any other
    # passage. Support captions both above and below their table.
    for index, chunk in enumerate(chunks):
        if chunk['_kind'] != 'rows':
            continue
        labels = set()
        for neighbour in (index - 1, index + 1):
            if 0 <= neighbour < len(chunks):
                adjacent = chunks[neighbour]
                if adjacent['_kind'] == 'table' and adjacent['section'] == chunk['section']:
                    labels.add(adjacent['table'])
        if len(labels) == 1:
            chunk['table'] = labels.pop()
    for chunk in chunks:
        del chunk['_kind']
        yield chunk
