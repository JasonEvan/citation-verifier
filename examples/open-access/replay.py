"""Replay recorded agent readings, not model inference. Requires original JOSS PDFs."""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'scripts'))
from audit import digest
from verify import parser, run


def replay(case, papers, output):
    cli = parser()
    source = papers / case['pdf']
    if digest(source) != case['sha256']:
        raise ValueError(f'Unexpected paper digest: {source}')
    primary = output / case['name']
    blind = output / (case['name'] + '-packet')

    def cv(command, *args, folder=primary):
        return run(cli.parse_args([command, '--workdir', str(folder), *map(str, args)]))

    def submit(folder, key):
        cv('search', '--limit', '100', folder=folder)
        cv('search', '--contradictions', folder=folder)
        path = folder / 'reading.json'
        path.write_text(json.dumps(case[key]), encoding='utf-8')
        return cv('submit', '--input', path, folder=folder)

    cv('init', '--source', source, '--claim', case['claim'], '--citation', '[1]', '--location', 'Results',
       '--statement', case['claim'].rstrip('.') + ' [1].', '--reference', case['bibliography'],
       '--identifier', case['doi'], '--access', 'FULL_TEXT', '--identity', 'CONFIRMED')
    if submit(primary, 'first')['review']['status'] == 'PENDING':
        cv('review-packet', '--output', blind)
        submit(blind, 'second')
        cv('review', '--packet', blind, '--mode', 'INDEPENDENT')
    cv('validate')
    paths = cv('report')
    report = json.loads(Path(paths['json']).read_text(encoding='utf-8'))
    if report['assessment']['verdict'] != case['expected'] or not any(
            a['pdf_page_index'] == case['page_index'] for a in report['anchors']):
        raise ValueError(f"Reading or page mismatch: {case['name']}")
    return dict(doi=case['doi'], verdict=report['assessment']['verdict'], review=report['review']['status'], **paths)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('papers', type=Path)
    cli.add_argument('output', type=Path)
    args = cli.parse_args()
    readings = json.loads((HERE / 'readings.json').read_text(encoding='utf-8'))
    print(json.dumps([replay(r, args.papers, args.output) for r in readings], indent=2))
