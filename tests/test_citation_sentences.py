import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

from citation_sentences import ordered_sentences


def item(text, marker, location='line 1', start=None, decision=None):
    if start is None:
        start = text.index(marker)
    return {'occurrence': {'id': str(start), 'statement': text, 'location': location,
                           'citation': marker, 'start': start, 'end': start + len(marker)},
            'decision': decision}


def test_order_offsets_repeated_and_grouped_markers():
    text = 'First [1]. Second [1, 2] and [1]. Third.'
    one = item(text, '[1]')
    two = item(text, '[1, 2]')
    three = item(text, '[1]', start=text.rindex('[1]'))
    rows = list(ordered_sentences([three, two, one], [{'location': 'line 1', 'text': text}]))
    assert [row[0] for row in rows] == [one, two, three]
    assert [row[1] for row in rows] == ['First [1].', 'Second [1, 2] and [1].', 'Second [1, 2] and [1].']
    assert all(row[3] == 'sentence' for row in rows)


def test_abbreviations_decimals_lines_and_post_punctuation_markers():
    text = 'Dr. Smith measured 3.14\nunits. [1] [2] Next result [3].'
    rows = list(ordered_sentences([item(text, '[2]'), item(text, '[3]')],
                                  [{'location': 'line 1', 'text': text}]))
    assert [row[1] for row in rows] == ['Dr. Smith measured 3.14\nunits. [1] [2]', 'Next result [3].']


def test_page_continuation_in_both_directions():
    blocks = [{'location': 'page 1', 'text': 'Earlier. This result shows'},
              {'location': 'page 2', 'text': 'that effects [2] are significant. Another.'}]
    row = next(ordered_sentences([item(blocks[1]['text'], '[2]', 'page 2')], blocks))
    assert row[1:] == ('This result shows\nthat effects [2] are significant.', 'page 1 – page 2', 'sentence')
    blocks = [{'location': 'page 1', 'text': 'Earlier. This result [1] shows'},
              {'location': 'page 2', 'text': 'that effects are significant. Another.'}]
    row = next(ordered_sentences([item(blocks[0]['text'], '[1]', 'page 1')], blocks))
    assert row[1:] == ('This result [1] shows\nthat effects are significant.', 'page 1 – page 2', 'sentence')


def test_ambiguous_and_invalid_marker_are_context_not_invented():
    text = 'The result is approx. uncertain [1] here.'
    # Unknown abbreviation before a lowercase continuation is ambiguous.
    text = text.replace('approx.', 'xyz.')
    row = next(ordered_sentences([item(text, '[1]')], [{'location': 'line 1', 'text': text}]))
    assert row[1:] == (text, 'line 1', 'context')
    broken = item(text, '[1]')
    del broken['occurrence']['start']
    broken['occurrence']['citation'] = '[9]'
    assert next(ordered_sentences([broken], [{'location': 'line 1', 'text': text}]))[1:] == (text, 'line 1', 'context')


def test_reference_heading_and_not_citation():
    text = 'A finding [1].\nReferences\n[1] Smith. A paper.'
    kept = item(text, '[1]')
    rejected = item(text, '[1]', decision={'status': 'NOT_CITATION'})
    rows = list(ordered_sentences([rejected, kept], [{'location': 'page 1', 'text': text}]))
    assert len(rows) == 1
    assert rows[0][1] == 'A finding [1].'


def test_no_blocks_and_manuscript_block_order():
    a, b = 'One [1]. Two [2].', 'Later [3].'
    first = item(a, '[1]')
    second = item(a, '[2]')
    last = item(b, '[3]', 'line 9')
    assert [r[0] for r in ordered_sentences([second, first, last], [])] == [first, second, last]
    blocks = [{'location': 'line 1', 'text': a}, {'location': 'line 9', 'text': b}]
    assert [r[0] for r in ordered_sentences([last, second, first], iter(blocks))] == [first, second, last]
