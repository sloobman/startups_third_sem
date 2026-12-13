"""One barrier per batch, one account, eight clients, five new keys for each operation."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from collections import Counter
import json
import secrets
from datetime import datetime
import psycopg2
from pgutil import J, cluster, server
from pg_checks import session

CLIENTS = 8
BATCHES = 5


def parallel(c, route, payload, headers):
    gate = Barrier(CLIENTS, timeout=15)

    def send(_):
        gate.wait()
        res = c.post(route, json=payload, headers=headers)
        return [res.status_code, res.json()['id'] if res.is_success else None]

    with ThreadPoolExecutor(max_workers=CLIENTS) as pool:
        return list(pool.map(send, range(CLIENTS)))


def main():
    report = {"time": datetime.now().astimezone().isoformat(), "clients": CLIENTS, "series": []}
    with cluster('race-' + secrets.token_hex(4)) as root, server(root) as c:
        who = session(c, {'email': 'parallel@example.org', 'password': secrets.token_urlsafe(24)}, True)
        with psycopg2.connect(dbname='holdit') as conn, conn.cursor() as cur:
            for i in range(BATCHES):
                a = {'client_id': f'ar-{i}', 'url': 'https://example.org/article',
                     'title': 'Проверка', 'content': 'Синхронная отправка.'}
                for table in ('articles', 'highlights'):
                    if table == 'articles':
                        payload, route = a, '/api/articles'
                    else:
                        payload = {'client_id': f'hi-{i}', 'quote': 'Синхронная отправка'}
                        route = f'/api/articles/{article_id}/highlights'
                    results = parallel(c, route, payload, who)
                    cur.execute('SELECT id FROM ' + table + ' WHERE client_id=%s', (payload['client_id'],))
                    ids = [r[0] for r in cur.fetchall()]
                    assert len(ids) == 1
                    if table == 'articles':
                        article_id = ids[0]
                    counts = Counter(code for code, _ in results)
                    ok = counts == {201: 1, 200: CLIENTS-1} and {v for _, v in results} == set(ids)
                    report["series"].append(dict(table=table, client_id=payload["client_id"],
                                                  responses=results, ids_in_db=ids, ok=ok))
                    print(table, i, counts, flush=True)
    (J/'concurrency.json').write_text(json.dumps(report, indent=2), encoding='utf8')
    assert all(s["ok"] for s in report["series"]), 'Unexpected status or id'


if __name__ == '__main__':
    main()
