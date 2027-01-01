import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import audit
import source_cache


@pytest.fixture
def setup(tmp_path):
    inventory = tmp_path / 'inventory'
    inventory.mkdir()
    source = tmp_path / 'paper.txt'
    source.write_text('Title\n\nMethods\n\nSome evidence is here.', encoding='utf-8')
    args = SimpleNamespace(source=source, inventory=inventory, statement='A claim [1].',
                           claim='A claim', citation='[1]', location='Results',
                           reference='A reference', identifier=None, identity='CONFIRMED',
                           access='FULL_TEXT', ocr='off', ocr_language='eng')
    return args


def initialize(args):
    db = sqlite3.connect(':memory:')
    result = audit.initialize(db, args)
    rows = db.execute('SELECT text, pdf_page_index, paragraph, section, table_label, figure_label, ocr '
                      'FROM passages JOIN locations ON passages.rowid = locations.passage_id '
                      'ORDER BY passages.rowid').fetchall()
    return result, rows


def test_reuses_extraction_without_sharing_claims(setup, monkeypatch):
    first, rows = initialize(setup)
    assert first['cache_hit'] is False
    setup.claim = 'Another claim'
    monkeypatch.setattr(audit, 'extract', lambda path: pytest.fail('unexpected extraction'))
    second, reused = initialize(setup)
    assert second['cache_hit'] is True
    assert second['claim']['atomic'] == 'Another claim'
    assert second['reference'] == first['reference']
    assert reused == rows


def test_source_settings_and_parser_invalidate(setup, monkeypatch):
    initialize(setup)
    setup.source.write_text('Different evidence', encoding='utf-8')
    assert not initialize(setup)[0]['cache_hit']
    setup.ocr_language = 'fra'
    assert not initialize(setup)[0]['cache_hit']
    monkeypatch.setattr(source_cache, 'parser_key', lambda *args: 'new parser')
    assert not initialize(setup)[0]['cache_hit']


def test_ocr_diagnostics_are_reused(setup, monkeypatch):
    import page_images
    setup.source = setup.source.with_suffix('.pdf')
    setup.source.write_bytes(b'fake pdf')
    setup.ocr = 'auto'
    monkeypatch.setattr(source_cache, 'parser_key', lambda *args: 'model')
    monkeypatch.setattr(audit, 'extract', lambda path: iter([(0, ''), (1, '')]))
    def recognize(path, page, language):
        if page == 1:
            raise ValueError('unavailable')
        return 'Recognized evidence'
    monkeypatch.setattr(page_images, 'ocr', recognize)
    first, rows = initialize(setup)
    assert first['reference']['ocr']['pages'] == [0]
    assert first['reference']['ocr']['warnings'] == ['PDF index 1: unavailable']
    monkeypatch.setattr(page_images, 'ocr', lambda *args: pytest.fail('unexpected OCR'))
    second, reused = initialize(setup)
    assert second['cache_hit'] and second['reference'] == first['reference']
    assert rows == reused


def test_corrupt_cache_is_ignored(setup):
    initialize(setup)
    cache, = (setup.inventory / 'cache').glob('*.json')
    cache.write_text('{bad json')
    assert not initialize(setup)[0]['cache_hit']
    assert initialize(setup)[0]['cache_hit']


def test_doi_guard_on_cache_hit(setup):
    setup.source.write_text('Article DOI: 10.1234/actual\n\nEvidence')
    setup.identity = 'UNCONFIRMED'
    initialize(setup)
    setup.identity = 'CONFIRMED'
    setup.identifier = '10.1234/other'
    with pytest.raises(ValueError, match='DOI mismatch'):
        initialize(setup)


def test_symlink_cache_directory_is_not_followed(setup, tmp_path):
    outside = tmp_path / 'outside'
    outside.mkdir()
    (setup.inventory / 'cache').symlink_to(outside, target_is_directory=True)
    assert not initialize(setup)[0]['cache_hit']
    assert list(outside.iterdir()) == []


def test_symlink_cache_file_is_not_followed(setup, tmp_path):
    initialize(setup)
    cache, = (setup.inventory / 'cache').glob('*.json')
    cache.unlink()
    victim = tmp_path / 'victim'
    victim.write_text('unchanged')
    cache.symlink_to(victim)
    assert not initialize(setup)[0]['cache_hit']
    assert victim.read_text() == 'unchanged'


def test_standalone_does_not_create_cache(setup):
    del setup.inventory
    result, _ = initialize(setup)
    assert 'cache_hit' not in result


@pytest.mark.parametrize('used_ocr,ocr_pages', [(False, [0]), (True, [])])
def test_cache_rejects_inconsistent_ocr_provenance(tmp_path, used_ocr, ocr_pages):
    key = 'a' * 64
    payload = {
        'header': 'Result',
        'empty_pages': [],
        'ocr': {'mode': 'auto', 'language': 'eng', 'pages': ocr_pages, 'warnings': []},
        'passages': [['Result', 0, 1, None, None, None, used_ocr]],
    }
    source_cache.store(tmp_path, key, payload)
    assert source_cache.load(tmp_path, key) is None


def test_cache_preserves_consistent_ocr_provenance(tmp_path):
    key = 'a' * 64
    payload = {
        'header': 'Result',
        'empty_pages': [],
        'ocr': {'mode': 'auto', 'language': 'eng', 'pages': [0], 'warnings': []},
        'passages': [['Result', 0, 1, None, None, None, True]],
    }
    source_cache.store(tmp_path, key, payload)
    assert source_cache.load(tmp_path, key) == payload
