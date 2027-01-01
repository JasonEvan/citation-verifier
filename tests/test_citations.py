from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

from citations import inventory


def block(text, **extra):
    return {'text': text, 'location': 'line 1', **extra}


def test_author_year_and_numeric_mapping():
    result = inventory([
        block('Smith (2020) agrees (Jones, 2019; Smith, 2020), as shown [1, 3–4] and (2).'),
        block('References', heading=True),
        block('[1] Smith, J. (2020). First.'),
        block('[2] Jones, A. (2019). Second.'),
        block('[3] Another work.'),
        block('[4] Last work.'),
    ])
    found = result['occurrences']
    assert [item['citation'] for item in found] == [
        'Smith (2020)', '(Jones, 2019; Smith, 2020)', '[1, 3–4]', '(2)']
    assert [target['candidates'] for target in found[1]['targets']] == [['REF-002'], ['REF-001']]
    assert [target['candidates'] for target in found[2]['targets']] == [['REF-001'], ['REF-003'], ['REF-004']]
    assert found[3]['ambiguous']
    for item in found:
        assert item['statement'][item['start']:item['end']] == item['citation']


def test_latex_bibtex_duplicates_and_unresolved(tmp_path):
    bib = tmp_path / 'refs.bib'
    bib.write_text('@article{one, author={Smith, Jane}, title={One}, year={2020}}\n'
                   '@book{two, author={Smith, John}, title={Two}, year={2020}}', encoding='utf-8')
    result = inventory([block(r'\citep[see][p. 2]{one,missing} and (Smith, 2020).')], bib)
    latex, author = result['occurrences']
    assert latex['targets'] == [{'key': 'one', 'candidates': ['REF-001']},
                                {'key': 'missing', 'candidates': []}]
    assert author['targets'][0]['candidates'] == ['REF-001', 'REF-002']


def test_mask_superscript_bibitem_and_range_limit():
    text = r'ignored [1] real ¹⁻³ and [1-999999999] and \cite{x}'
    result = inventory([block(text, scan=text.replace('[1]', '   ')),
                        block(r'\bibitem{x} Smith (2020). A work.')])
    found = result['occurrences']
    assert [item['citation'] for item in found] == ['¹⁻³', '[1-999999999]', r'\cite{x}']
    assert len(found[1]['targets']) == 1
    assert result['warnings']
    assert found[2]['targets'][0]['candidates'] == ['REF-001']


def test_harvard_et_al_and_apa_suffixes():
    result = inventory([
        block('Prior work (Smith et al. 2020; Lee & Chen, 2021b) supports this.'),
        block('References'),
        block('Smith, A., Taylor, J. & Lim, B. (2020). Paper A.'),
        block('Lee, X. & Chen, Y. (2021a). Paper B.'),
        block('Lee, X. & Chen, Y. (2021b). Paper C.'),
    ])
    occurrence, = result['occurrences']
    assert [target['candidates'] for target in occurrence['targets']] == [['REF-001'], ['REF-003']]


def test_grouped_years_keep_all_works_and_reset_author():
    result = inventory([block('Smith (2019, 2020) agrees (Smith, 2019, 2020; Lee, 2021).'),
                        block('References'), block('Smith, A. (2019). A.'),
                        block('Smith, A. (2020). B.'), block('Lee, B. (2021). C.')])
    first, second = result['occurrences']
    assert [t['candidates'] for t in first['targets']] == [['REF-001'], ['REF-002']]
    assert [t['candidates'] for t in second['targets']] == [['REF-001'], ['REF-002'], ['REF-003']]


def test_latex_bibliography_does_not_hide_adjacent_prose():
    text = r"""Main \cite{x}.
\begin{thebibliography}{9}
\bibitem{x} A study.
\end{thebibliography} Appendix \cite{x}."""
    result = inventory([block(text)])
    assert [r['key'] for r in result['references']] == ['x']
    assert [o['start'] for o in result['occurrences']] == [text.index(r'\cite'), text.rindex(r'\cite')]


def test_docx_superscript_offsets():
    result = inventory([block('Evidence1–3 follows.', superscripts=[[8, 11]]),
                        block('References', heading=True),
                        block('[1] First.'), block('[2] Second.'), block('[3] Third.')])
    citation = result['occurrences'][0]
    assert citation['citation'] == '1–3'
    assert citation['style'] == 'vancouver-superscript'
    assert [target['candidates'] for target in citation['targets']] == [
        ['REF-001'], ['REF-002'], ['REF-003']]
