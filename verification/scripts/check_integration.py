"""Launch unmodified browser traffic, stop the API, restart with a fresh session key."""
from pgutil import cluster, server, repo, J
from pg_checks import perform, session
from pathlib import Path
import os, secrets, subprocess, json, datetime, psycopg2


def signal(child, expected, resume=False):
    if resume:
        child.stdin.write('resume\n')
        child.stdin.flush()
    line = child.stdout.readline().strip()
    print(line, flush=True)
    assert line == expected, (line, expected)


def main():
    users = [dict(email=f'reader{i}@example.org',password=secrets.token_urlsafe(16)) for i in (1, 2)]
    child = None
    with cluster('ui-' + secrets.token_hex(4)) as root:
        try:
            with server(root,log_requests=True) as c:
                for account in users:
                    session(c, account, True)
                env = {k:v for k,v in os.environ.items() if not k.startswith('PG')}
                env.update(HOLDIT_REPO=str(repo),PASS1=users[0]['password'],PASS2=users[1]['password'])
                child = subprocess.Popen([os.environ.get('NODE_BIN','node'),J/'integration.cjs'],
                    stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,encoding='utf8',env=env)
                signal(child,'STOP')
            (root/'holdit_api.log').rename(root/'first.log')
            signal(child,'START',True)
            with server(root,log_requests=True) as c:
                signal(child,'POPUP_OK',True)
                signal(child,'WEB_OK')
                assert child.wait(timeout=15)==0
                report = json.loads((J/'browser.json').read_text(encoding='utf8'))
                report['date']=datetime.datetime.now().astimezone().isoformat()
                one,two=[session(c,u) for u in users]
                a,b=[perform(c,'GET','/api/articles',headers=s) for s in (one,two)]
                assert a['total']==3 and b['total']==0
                assert {x['title'] for x in a['items']}=={'Клиппер онлайн','Клиппер без сети','Черновик первого'}
                for item in a['items']:
                    route='/api/articles/'+str(item['id'])
                    own=perform(c,'GET',route,headers=one)
                    if own['title'].startswith('Клиппер'):
                        assert own['cleaned_text']=='Расширение передаёт статью в личную библиотеку.'
                    perform(c,'GET',route,404,headers=two)
                report['api']={'owner':a['total'],'other':b['total'],'other_get':[404]*3}
                with psycopg2.connect(dbname='holdit') as conn,conn.cursor() as cur:
                    cur.execute('SELECT user_id,id,title,client_id FROM articles ORDER BY id')
                    report['database']=cur.fetchall()
                import re
                log = [f.read_text(encoding='utf8', errors='replace') for f in (root/'first.log',root/'holdit_api.log')]
                report['post_articles'] = [int(x) for x in re.findall(r'POST /api/articles HTTP/1.1" (\d{3})', '\n'.join(log))]
                assert report['post_articles'] == [201,401,201,201], report['post_articles']
                (J/'integration.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf8')
                print('Integration passed.',flush=True)
        finally:
            if child and child.poll() is None:
                child.terminate()
                child.wait(10)


if __name__=='__main__':
    main()
