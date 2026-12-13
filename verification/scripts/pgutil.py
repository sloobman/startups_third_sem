from pathlib import Path
import os,sys,ctypes,subprocess,secrets,time,json,socket
J=Path(__file__).parent
repo=Path(os.environ.get('HOLDIT_REPO',Path.cwd())).resolve()
buf=ctypes.create_unicode_buffer(2048)
ctypes.windll.kernel32.GetShortPathNameW(str(J),buf,len(buf))
W=Path(buf.value)
BIN=Path(os.environ.get('PG_BIN',W/'pgsql/bin'))

import psycopg2,httpx
from contextlib import contextmanager
port=58432
def run(args,**kw):
 cp=subprocess.run([str(x) for x in args],capture_output=True,**kw)
 if cp.returncode:
  raise RuntimeError(f'{Path(str(args[0])).name}: '+(cp.stdout+cp.stderr).decode('utf-8','replace')[-1600:])
 return cp.stdout.decode('utf-8','replace')
@contextmanager
def cluster(where):
 root=W/where
 root.mkdir(exist_ok=True)
 dbdir=root/'db'
 pwd=secrets.token_urlsafe(24)
 pfile=root/'p.txt'
 pfile.write_text(pwd,encoding='ascii')
 try:
  run([BIN/'initdb.exe','-D',dbdir,'--encoding=UTF8','--locale=Russian_Russia.1251','--username=bench','--pwfile='+str(pfile),'--auth=scram-sha-256','--no-instructions'],timeout=60)
 finally:pfile.unlink(missing_ok=True)
 os.environ.update(PGHOST='127.0.0.1',PGPORT=str(port),PGUSER='bench',PGPASSWORD=pwd,PGCLIENTENCODING='UTF8')
 proc=subprocess.Popen([str(BIN/'postgres.exe'),'-D',str(dbdir),'-h','127.0.0.1','-p',str(port)],stdout=(root/'pg.log').open('wb'),stderr=subprocess.STDOUT)
 try:
  for i in range(90):
   if proc.poll() is not None:raise RuntimeError((root/'pg.log').read_text(encoding='utf8',errors='replace')[-900:])
   try:
    con=psycopg2.connect(dbname='postgres',connect_timeout=2)
    con.autocommit=True
    with con.cursor() as c:
     c.execute('SELECT version()')
     print(c.fetchone()[0],flush=True)
     c.execute('CREATE DATABASE holdit')
    con.close()
    break
   except psycopg2.OperationalError:time.sleep(.12)
  else:raise RuntimeError('init failed')
  with psycopg2.connect(dbname='holdit') as con:
   with con.cursor() as cur:cur.execute((repo/'api_fastapi/migrations/001_init.sql').read_text(encoding='utf8'))
  con.close()
  yield root
 finally:
  if proc.poll() is None:
   run([BIN/'pg_ctl.exe','stop','-m','fast','-D',dbdir,'-w'],timeout=30)
   proc.wait(10)
@contextmanager
def server(root,db='holdit',port_api=8000,log_requests=False):
 env=dict(os.environ,PYTHONPATH=str(repo)+os.pathsep+os.environ.get('PYTHONPATH',''),PYTHONDONTWRITEBYTECODE='1',HOLDIT_JWT_SECRET=secrets.token_urlsafe(32),HOLDIT_DATABASE_URL=f"postgresql+psycopg2://bench:{os.environ['PGPASSWORD']}@127.0.0.1:{port}/{db}")
 base=f'http://127.0.0.1:{port_api}'
 log=root/(db+'_api.log')
 with socket.socket() as test:test.bind(('127.0.0.1',port_api))
 with log.open('wb') as stream:
  proc=subprocess.Popen([sys.executable,'-m','uvicorn','api_fastapi.app.main:app','--host','127.0.0.1','--port',str(port_api),'--access-log' if log_requests else '--no-access-log'],stdout=stream,stderr=subprocess.STDOUT,cwd=repo,env=env)
  try:
   with httpx.Client(base_url=base,trust_env=False,timeout=10) as c:
    for _ in range(160):
     if proc.poll() is not None:raise RuntimeError(log.read_text(encoding='utf-8',errors='replace')[-1000:])
     try:
      y=c.get('/api/health')
      assert y.json()['db']=='postgresql', y.text
      print('HTTP',y.text,flush=True)
      break
     except httpx.TransportError:time.sleep(.1)
    else:raise RuntimeError('API start timeout')
    yield c
  finally:
   if proc.poll() is None:proc.terminate()
   proc.wait(timeout=12)
