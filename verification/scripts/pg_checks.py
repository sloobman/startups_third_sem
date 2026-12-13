"""Run in the HoldIt checkout with api_fastapi/requirements.txt installed.
Set HOLDIT_REPO and PG_BIN if the checkout and PostgreSQL are elsewhere.
Each run creates a new, isolated loopback cluster and a fresh restored database.
"""
from pgutil import BIN,J,cluster,server,run,repo
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
import hashlib, json, math, secrets, statistics, time, sys
import psycopg2
import httpx
from pathlib import Path

N=100
def digest_file(f):
    with open(f,'rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()

def perform(c,method,path,code=200,**kwargs):
    resp=c.request(method,path,**kwargs)
    assert resp.status_code==code,(method,path,resp.status_code,resp.text[:140])
    return resp.json()

def session(c,account,signup=False):
    route='register' if signup else 'login'
    return {'Authorization':'Bearer '+perform(c,'POST','/api/auth/'+route,201 if signup else 200,json=account)['token']}

def test_api(c,accounts):
    one,two=[session(c,a,True) for a in accounts]
    article={'url':'https://example.org/reading','client_id':'r01','title':'Янтарный маяк',
             'raw_html':'<article><p>Записки о северных библиотеках и путешествиях по морю.</p><nav>Меню</nav></article>',
             'tags':['рукописи']}
    new=perform(c,'POST','/api/articles',201,headers=one,json=article)
    same=perform(c,'POST','/api/articles',headers=one,json=article)
    other=perform(c,'POST','/api/articles',201,headers=two,json=article)
    assert new['id']==same['id'] and new['id']!=other['id'] and 'Меню' not in new['cleaned_text']
    quote={'quote':'о северных библиотеках','note':'Глава 2','client_id':'hl01'}
    for item,hdr in [(new,one),(other,two)]:
        path=f"/api/articles/{item['id']}/highlights"
        high=perform(c,'POST',path,201,headers=hdr,json=quote)
        repeated=perform(c,'POST',path,headers=hdr,json=quote)
        assert high['id']==repeated['id']
    perform(c,'GET','/api/articles',401)
    perform(c,'GET',f"/api/articles/{new['id']}",404,headers=two)
    return one,two,new['id'],other['id']

def seed(last,size):
    with closing(psycopg2.connect(dbname='holdit')) as con:
        con.autocommit=True
        with con.cursor() as cur:
            cur.execute("""INSERT INTO articles
                (user_id,client_id,url,title,cleaned_text,summary,tags_json)
                SELECT 1,'bench-'||n,'https://example.org/'||n,'Карточка '||n,
                repeat('Материал для чтения. Текст домашней коллекции. ',10) ||
                CASE WHEN n %% 20=0 THEN ' Полярная экспедиция.' ELSE '' END,
                'Материал для чтения','["архив"]' FROM generate_series(%s,%s) AS n""",(last+1,size))
            cur.execute('VACUUM (ANALYZE) articles')
            cur.execute('SELECT count(*) FROM articles WHERE user_id=1')
            assert cur.fetchone()[0]==size

def check_search(c,one,two,ida,idb):
    examples={}
    for q in ['маяк','библиотека','рукопись','рукописи','северная библиотека','обсерватория']:
        result=perform(c,'GET','/api/articles',headers=one,params={'q':q,'limit':25})
        ids=[a['id'] for a in result['items']]
        print(q,ids[:3],flush=True)
        assert ids==([] if q in ('обсерватория','рукопись') else [ida]),(q,ids)
        examples[q]=ids
    other=perform(c,'GET','/api/articles',headers=two,params={'q':'библиотека'})
    assert [a['id'] for a in other['items']]==[idb]
    return examples

def profile(c,auth,size,search,workers):
    params={'limit':25,'offset':0}
    if search:params['q']='полярные экспедиции'
    expected=size//20 if search else size
    def once(index):
        start=time.perf_counter_ns()
        res=c.get('/api/articles',params=params,headers=auth)
        duration=(time.perf_counter_ns()-start)/1e6
        assert res.status_code==200,res.status_code
        payload=res.json()
        assert payload['total']==expected and len(payload['items'])==min(25,expected), (params,expected,payload['total'])
        return round(duration,4)
    for i in range(5):once(i)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        start=time.perf_counter()
        times=list(pool.map(once,range(N)))
        elapsed=time.perf_counter()-start
    ordered=sorted(times)
    metrics={'volume':size,'route':'search' if search else 'list','clients':workers,
             'total':expected,'count':N,'median_ms':round(statistics.median(ordered),2),
             'p95_ms':round(ordered[math.ceil(.95*N)-1],2),'rps':round(N/elapsed,2)}
    print(metrics,flush=True)
    return dict(metrics,times_ms=times)

def explain(db):
    with closing(psycopg2.connect(dbname=db)) as con, con.cursor() as cur:
        cur.execute('ANALYZE articles')
        cur.execute("""EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
            SELECT id FROM articles WHERE user_id=1
            AND to_tsvector('russian',coalesce(title,'') || ' ' || coalesce(cleaned_text,'') ||
                ' ' || coalesce(tags_json,'')) @@ plainto_tsquery('russian',%s)
            ORDER BY id DESC LIMIT 25""",('библиотека',))
        plan=cur.fetchone()[0][0]
        print('GIN',db,'idx_articles_fts' in str(plan),flush=True)
        return plan

def snapshot(db):
    result={}
    with closing(psycopg2.connect(dbname=db)) as con,con.cursor() as cur:
        cur.execute("SET TIME ZONE 'UTC'")
        for table in ('users','articles','highlights'):
            cur.execute('SELECT row_to_json(t)::text FROM '+table+' t ORDER BY id')
            checksum=hashlib.sha256()
            count=0
            for record, in cur:
                checksum.update((record+'\n').encode())
                count+=1
            cur.execute('SELECT last_value FROM '+table+'_id_seq')
            result[table]={'rows':count,'sha256':checksum.hexdigest(),'seq':cur.fetchone()[0]}
        cur.execute("SELECT indexname FROM pg_indexes WHERE schemaname='public' ORDER BY indexname")
        result['indexes']=[r[0] for r in cur]
        cur.execute("""SELECT count(*) FROM highlights h LEFT JOIN articles a ON a.id=h.article_id
                       LEFT JOIN users u ON a.user_id=u.id WHERE a.id IS NULL OR u.id IS NULL""")
        result['orphans']=cur.fetchone()[0]
    return result

def restore(root):
    dump=root/'library.dump'
    before=snapshot('holdit')
    start=time.perf_counter()
    run([BIN/'pg_dump.exe','-Fc','--file',dump,'holdit'],timeout=90)
    dump_time=round(time.perf_counter()-start,3)
    run([BIN/'createdb.exe','-T','template0','restored'],timeout=30)
    start=time.perf_counter()
    run([BIN/'pg_restore.exe','--exit-on-error','--single-transaction','--dbname=restored',dump],timeout=120)
    restore_time=round(time.perf_counter()-start,3)
    after=snapshot('restored')
    assert before==after and before['orphans']==0 and 'idx_articles_fts' in after['indexes']
    print('Restore passed',restore_time,dump.stat().st_size,flush=True)
    return dict(before=before,after=after,bytes=dump.stat().st_size,sha256=digest_file(dump),
                dump_s=dump_time,restore_s=restore_time)

def main():
    report={'version':'066c37b+local.20261213','date':datetime.now().astimezone().isoformat(),
            'python':sys.version.split()[0],'postgres':run([BIN/'postgres.exe','--version']).strip(),
            'benchmark':[]}
    accounts=[{'email':f'reader{i}@example.org','password':secrets.token_urlsafe(24)} for i in [1,2]]
    with cluster('pg-'+secrets.token_hex(4)) as root:
        with server(root) as c:
            report['health']=perform(c,'GET','/api/health')
            one,two,ida,idb=test_api(c,accounts)
            report['search']=check_search(c,one,two,ida,idb)
            with closing(psycopg2.connect(dbname='holdit')) as con,con.cursor() as cur:
                cur.execute("""SELECT tags_json,to_tsvector('russian',tags_json)::text,
                    plainto_tsquery('russian','рукопись')::text,
                    plainto_tsquery('russian','рукописи')::text,
                    to_tsvector('russian','Полярная экспедиция.')::text,
                    plainto_tsquery('russian','полярные экспедиции')::text
                    FROM articles WHERE id=1""")
                report['lexemes']=list(cur.fetchone())
                print(report['lexemes'],flush=True)
            last=1
            for size in (100,1000,10000):
                seed(last,size)
                last=size
                for workers in (1,4):
                    for search in (False,True):
                        report['benchmark'].append(profile(c,one,size,search,workers))
            report['plan']=explain('holdit')
        report['backup']=restore(root)
        with server(root,'restored',8001) as c:
            one,two=[session(c,u) for u in accounts]
            assert check_search(c,one,two,ida,idb)==report['search']
            article=perform(c,'GET',f'/api/articles/{ida}',headers=one)
            assert article['highlights_count']==1 and article['highlights'][0]['note']=='Глава 2'
            perform(c,'GET',f'/api/articles/{ida}',404,headers=two)
            report['restored_api']={'search':'ok','quote':'ok','other_user_status':404,'login':'ok'}
        report['plan_after']=explain('restored')
    (J/'protocol.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
    print('Completed.')
if __name__=='__main__':main()
