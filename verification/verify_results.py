"""Offline consistency checks for the attached local test results."""
from collections import Counter
import csv
import json
from pathlib import Path
import statistics
import sys


def load(root, name):
    return json.loads((root / (name + '.json')).read_text(encoding="utf-8-sig"))


def require(ok, label):
    if not ok:
        raise ValueError(label)


def validate(folder):
    data = load(folder, 'protocol')
    require(data['health']['db'] == 'postgresql', 'Wrong engine')
    series = data['benchmark']
    expected = {(n, r, k) for n in (100,1000,10000) for r in ('list','search') for k in (1,4)}
    for row in series:
        n, r, k = row['volume'], row['route'], row['clients']
        expected.remove((n,r,k))
        times = sorted(row['times_ms'])
        require(len(times) == row['count'] == 100, 'Sample count')
        require(row['total'] == (n if r == 'list' else n//20), 'Hit count')
        require(round(statistics.median(times),2) == row['median_ms'], 'Median')
        require(round(times[94],2) == row['p95_ms'], '95th percentile')
        if n == 1000 and k == 4:
            require(row['p95_ms'] <= 500, 'NFR-01')
    require(not expected, 'Missing series')
    require(data['search']['библиотека'] == [1] and data['search']['рукопись'] == []
            and data['search']['рукописи'] == [1], 'FR-03')
    print('12 series, 1,200 measurements. Search and percentiles OK.')
    b = data['backup']
    require(b['before'] == b['after'] and b['after']['orphans'] == 0, 'Backup mismatch')
    for key, n in [('users',2),('articles',10001),('highlights',2)]:
        row = b['after'][key]
        require(row['rows'] == n and len(row['sha256']) == 64, key)
    require(data['restored_api'] == dict(search='ok',quote='ok',other_user_status=404,login='ok'),
            'Restored API')
    print('Before and after snapshots match. Access control and search repeated.')
    for file in ('baseline_concurrency','concurrency'):
        if not (folder/(file+'.json')).exists() and file.startswith('baseline'):
            continue
        tests = load(folder, file)['series']
        require(len(tests) == 10, 'Series count')
        totals = Counter()
        for case in tests:
            rows = case['responses']
            require(len(rows) == 8 and len(case['ids_in_db']) == 1, 'Race inputs')
            codes = Counter(code for code,_ in rows)
            totals.update(codes)
            if file == 'concurrency':
                require(codes == {201:1,200:7} and set(case['ids_in_db']) == {i for _,i in rows}, 'FR-02')
        print(file, dict(totals))
    ui = load(folder, 'integration')
    require(ui['api'] == {'owner':3, 'other':0, 'other_get':[404]*3}, 'FR-01')
    require(ui['post_articles'] == [201,401,201,201], 'FR-04')
    require([len(x['visible']) for x in ui['web']] == [2,3,0,0,0,3,3], 'FR-05')
    require(all(x['privateInCache'] == 0 for x in ui['web']), 'Cached API content')
    require(len(ui['database']) == 3 and {row[0] for row in ui['database']} == {1}, 'Owners')
    print('Native login, delayed delivery and account isolation OK.')
    if (folder/'unit-tests.txt').exists():
        log = (folder/'unit-tests.txt').read_text(encoding='utf8')
        require('Ran 19 tests' in log and log.strip().endswith('OK'), 'Unit tests')
        print('19 project tests OK.')


if __name__ == '__main__':
    validate(Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).parent/'results')
