// Real extension service worker and popup. No network routing, mock or token injection.
const { chromium } = require('playwright');
const path = require('node:path');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { once } = require('node:events');
const cli = require('node:readline').createInterface({input:process.stdin});
const ext = path.join(process.env.HOLDIT_REPO, 'extension');
const site = 'http://127.0.0.1:8000';
const email = i => 'reader' + i + '@example.org';
const out = name => path.join(__dirname, name);
const shot = (page, name) => page.locator('.popup-shell').screenshot({path:out(name+'.png')});

async function signal(action) {
  console.log(action);
  await once(cli, 'line');
}

async function main() {
  const ctx = await chromium.launchPersistentContext('', {
    channel:'msedge', headless:true, viewport:{width:380,height:840}, deviceScaleFactor:1.75,
    args:['--disable-extensions-except='+ext,'--load-extension='+ext,'--disable-background-networking','--no-first-run']
  });
  const result = {edge: ctx.browser().version(), popup:[], web:[]};
  const page = await ctx.newPage();
  page.setDefaultTimeout(9500);
  page.on('pageerror', err => console.error(err.message));
  try {
    const sw=ctx.serviceWorkers()[0]||await ctx.waitForEvent('serviceworker',{timeout:15000});
    const url=sw.url().replace('background.js','popup.html');
    const text = sel => page.locator(sel).innerText();
    const wait = (sel,s) => page.locator(sel).filter({hasText:s}).waitFor();
    async function record(step) {
      result.popup.push({step, account: await text('#who'), queue: await text('#queue-count'),
                         message:await text('#popup-status')});
    }
    async function signIn(i) {
      await page.fill('#email',email(i));
      await page.fill('#password', process.env['PASS'+i]);
      await page.click('#login');
      await wait('#who',email(i));
      await page.locator('#save-btn:enabled').waitFor();
    }
    async function submit(title) {
      await page.fill('#clip-title', title);
      await page.fill('#clip-url','https://example.org/holdit/library');
      await page.fill('#clip-content','Расширение передаёт статью в личную библиотеку.');
      await page.fill('#clip-tags','проверка, чтение');
      await page.click('#save-btn');
    }
    await page.goto(url);
    await page.locator('#login:enabled').waitFor();
    await shot(page,'login');
    await signIn(1);
    await submit('Клиппер онлайн');
    await wait('#popup-status','Сохранено на сервер');
    await record('save');
    await shot(page,'online');
    await signal('STOP');
    await submit('Клиппер без сети');
    await wait('#popup-status','Запись в очереди');
    await record('offline');
    await shot(page,'offline');
    await signal('START');
    await page.click('#flush-btn');
    await wait('#popup-status','Сеанс истёк');
    await record('expired');
    await signIn(2);
    assert.equal(await text('#queue-count'),'Очередь: 0');
    assert.equal(await page.inputValue('#clip-content'),'');
    await record('another account');
    await page.click('#logout');
    await signIn(1);
    await wait('#popup-status','Сохранено на сервер');
    await record('delivered after sign in');
    await shot(page,'redelivered');
    await page.click('#logout');
    await page.locator('#login:enabled').waitFor();
    console.log('POPUP_OK');

    const web = await ctx.newPage();
    web.setDefaultTimeout(12000);
    web.on('pageerror', err => console.error(err.message));
    await web.goto(site+'/app/index.html');
    async function webUser(i) {
      await web.fill('#auth-email',email(i));
      await web.fill('#auth-password',process.env['PASS'+i]);
      await web.click('#auth-login');
      await web.locator('#account-status').filter({hasText:email(i)}).waitFor();
    }
    async function snapshot(step) {
      await web.waitForLoadState('networkidle');
      const list = await web.locator('#article-list').innerText();
      const names = ['Клиппер онлайн','Клиппер без сети','Черновик первого'];
      const row = {step, visible:names.filter(n=>list.includes(n)),
        queue:await web.locator('#sync-status').innerText(),
        privateInCache:await web.evaluate(async()=>{
          let count=0;
          for(const k of await caches.keys()) {
            for(const req of await (await caches.open(k)).keys())
              if(new URL(req.url).pathname.includes('/api/')) count++;
          }
          return count;
        })};
      result.web.push(row);
      assert.equal(row.privateInCache,0);
      return row.visible.length;
    }
    async function logout() {
      await web.click('#auth-logout');
      await web.locator('#auth-login:visible').waitFor();
    }
    await webUser(1);
    await web.locator('#article-list').filter({hasText:'Клиппер онлайн'}).waitFor();
    assert.equal(await snapshot('owner'),2);
    await web.click('#toggle-offline');
    await web.fill('#input-url','https://example.org/own');
    await web.fill('#input-title','Черновик первого');
    await web.fill('#input-html','Текст личной заметки А.');
    await web.click('#save-submit');
    await web.locator('#article-list').filter({hasText:'Черновик первого'}).waitFor();
    assert.equal(await snapshot('pending'),3);
    await logout();
    assert.equal(await snapshot('guest'),0);
    await webUser(2);
    assert.equal(await snapshot('second'),0);
    await ctx.setOffline(true);
    await web.reload({waitUntil:'domcontentloaded'});
    await web.locator('#sync-status').filter({hasText:'Офлайн'}).waitFor();
    assert.equal(await snapshot('second offline'),0);
    await ctx.setOffline(false);
    await web.waitForLoadState('networkidle');
    await logout();
    await webUser(1);
    await web.locator('#article-list').filter({hasText:'Черновик первого'}).waitFor();
    assert.equal(await snapshot('owner returns'),3);
    await ctx.setOffline(true);
    await web.reload({waitUntil:'domcontentloaded'});
    await web.locator('#article-list').filter({hasText:'Черновик первого'}).waitFor();
    assert.equal(await snapshot('offline reload'),3);
    await ctx.setOffline(false);
    fs.writeFileSync(out('browser.json'),JSON.stringify(result,null,2));
    console.log('WEB_OK');
  } catch(e) {
    console.error(JSON.stringify(result),e.message);
    for(const t of ctx.pages()) {
      if(!t.isClosed()) console.error((await t.locator('body').innerText({timeout:1500}).catch(()=>'' )).slice(0,480));
    }
    throw e;
  } finally { await ctx.close(); cli.close(); }
}
main().catch(e=>{console.error(e.message);process.exitCode=1; cli.close();});
