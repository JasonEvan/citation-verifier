import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from finalization import prepare_final, validate_files
from manuscript_report import build, markdown
from verify import export
from test_manuscript_report import fixtures, pair


def report_with_provenance(tmp_path):
    data, decisions = fixtures()
    source = str(tmp_path / '.workspace' / 'papers' / 'paper.pdf')
    data['inputs'] = {'manuscript': source}
    result = pair()
    result['report']['reference'] = {'path': source, 'sha256': 'a' * 64,
                                      'identifier': '10.1234/example'}
    resolution = {'status': 'MATCHED', 'source': {'path': source, 'sha256': 'a' * 64,
                                                    'url': 'https://example.org/paper.pdf'},
                  'issues': [], 'doi': '10.1234/example'}
    return build(data, decisions, {'REF-001': resolution},
                 {('CLM-001', 'REF-001'): result}, {})


def test_final_provenance_and_retention(tmp_path):
    original = report_with_provenance(tmp_path)
    final = prepare_final(original, tmp_path / '.workspace', 'results-only')
    source = final['references'][0]['resolution']['source']
    reference = final['claims'][0]['references'][0]['report']['reference']
    assert source['path'] is None and reference['path'] is None
    assert source['url'] == 'https://example.org/paper.pdf'
    assert source['sha256'] == reference['sha256'] == 'a' * 64
    assert reference['identifier'] == '10.1234/example'
    assert final['inputs'] == original['inputs']
    assert final['citation_matrix'][0]['evidence'] == original['citation_matrix'][0]['evidence']
    assert original['references'][0]['resolution']['source']['path']
    assert final['finalization']['timestamp'].endswith('Z')
    assert final['finalization']['skill_version']
    assert '## Finalization' in markdown(final)
    for retention in ('keep-sources', 'keep-all'):
        retained = prepare_final(original, tmp_path / '.workspace', retention)
        assert retained['references'][0]['resolution']['source']['path'] == original['inputs']['manuscript']


@pytest.mark.parametrize('kind', ['json', 'md', 'csv', 'xlsx'])
def test_detect_tampered_exports(tmp_path, kind):
    report = prepare_final(report_with_provenance(tmp_path), tmp_path / '.workspace', 'results-only')
    paths = export(tmp_path, report, name='manuscript', renderer=markdown)
    if kind == 'xlsx' and kind not in paths:
        pytest.skip('optional spreadsheet dependency unavailable')
    validate_files(report, paths)
    if kind == 'json':
        data = json.loads(Path(paths[kind]).read_text())
        data['citation_matrix'][0]['evidence'][0]['quote'] = 'altered evidence'
        Path(paths[kind]).write_text(json.dumps(data))
    elif kind == 'xlsx':
        from openpyxl import load_workbook
        workbook = load_workbook(paths[kind])
        workbook.active['R2'] = 'altered evidence'
        workbook.save(paths[kind])
        workbook.close()
    else:
        with Path(paths[kind]).open('a', encoding='utf-8') as stream:
            stream.write('altered evidence')
    with pytest.raises(ValueError):
        validate_files(report, paths)
