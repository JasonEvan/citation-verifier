from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

from passages import blocks


def test_existing_example_preserves_paragraph_ids():
    text = (Path(__file__).resolve().parents[1] / 'examples/single-claim/source.txt').read_text()
    passages = list(blocks(text))
    assert len(passages) == 4
    assert passages[2]['text'] == 'Results: Accuracy increased from 70% to 82% on the 120 classroom images.'
    assert passages[2]['section'] == 'Results:'
    assert all(set(p) == {'text', 'section', 'table', 'figure'} for p in passages)
    assert all(p['text'] in text for p in passages)


def test_headings_without_blank_lines_and_page_carry():
    text = 'Abstract\nA study of birds.\n1. Introduction\nThe first line\ncontinues here.\n2.1 Methods\nWe measured wings.'
    passages = list(blocks(text))
    assert [p['section'] for p in passages] == [
        'Abstract', 'Abstract', '1. Introduction', '1. Introduction', '2.1 Methods', '2.1 Methods'
    ]
    assert passages[3]['text'] == 'The first line\ncontinues here.'
    assert list(blocks('More measurements.\nReferences\nA. Author (2020).', passages[-1]['section'])) == [
        {'text': 'More measurements.', 'section': '2.1 Methods', 'table': None, 'figure': None},
        {'text': 'References', 'section': 'References', 'table': None, 'figure': None},
        {'text': 'A. Author (2020).', 'section': 'References', 'table': None, 'figure': None},
    ]


def test_caption_anchors_adjacent_table_rows_not_prose():
    text = ('Results\nTable 2. Outcomes\nGroup  Mean  SD\nA  12  3\n'
            'The results were substantial.\nFig. 1. Distribution\n'
            'Figure 1 shows the distribution.\nTable 2 shows the outcomes.')
    passages = list(blocks(text))
    assert passages[1]['table'] == 'Table 2'
    assert passages[2]['table'] == 'Table 2'
    assert passages[3]['table'] is None
    assert passages[4]['figure'] == 'Fig. 1'
    assert passages[5]['figure'] is None
    assert passages[5]['table'] is None
    assert all(p['text'] in text for p in passages)


def test_caption_below_rows_and_no_label_leak_across_prose():
    text = ('Methods\nArm | Count | Rate\nA | 10 | 20%\n\nTable 3: Sample\n'
            'Ordinary prose.\nX  1  2\nMore prose.')
    passages = list(blocks(text))
    assert passages[1]['table'] == 'Table 3'
    assert passages[2]['table'] == 'Table 3'
    assert passages[3]['table'] is None
    assert passages[4]['table'] is None
    assert passages[5]['table'] is None


def test_empty_and_appendix_heading():
    assert list(blocks(' \n\n', 'Results')) == []
    passages = list(blocks('Appendix A\nSupplementary methods.', 'Results'))
    assert all(p['section'] == 'Appendix A' for p in passages)
