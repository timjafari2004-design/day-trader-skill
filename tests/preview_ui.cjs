/* Independent temporary databases. Never reads a user's account or prints codes.
 * node tests/preview_ui.cjs
 * TEST_WEBKIT=1 PLAYWRIGHT_BROWSERS_PATH=... runs WebKit as well.
 * Optional AXE_CORE_PATH=/path/to/axe.min.js enables WCAG 2.1 AA checks.
 */
const {chromium,webkit,devices}=require('playwright');
const {spawn}=require('node:child_process');
const {mkdtempSync,readFileSync,rmSync,mkdirSync}=require('node:fs');
const {tmpdir}=require('node:os');const path=require('node:path');const assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),port=Number(process.env.DAYTRADER_PREVIEW_TEST_PORT||3138),base=`http://127.0.0.1:${port}`;
const engines=process.env.TEST_WEBKIT?['chromium','webkit']:['chromium'];
async function audit(page,name){if(!process.env.AXE_CORE_PATH)return;await page.evaluate(readFileSync(process.env.AXE_CORE_PATH,'utf8'));const r=await page.evaluate(async()=>axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21a','wcag21aa']}}));assert.deepEqual(r.violations.map(v=>({id:v.id,nodes:v.nodes.map(n=>n.target)})),[],name);}
async function run(engine){
 const directory=mkdtempSync(path.join(tmpdir(),'daytrader-preview-ui-'));
 const server=spawn('python3',['-m','daytrader.server','--port',String(port),'--data-dir',directory,'--demo','--require-auth'],{cwd:root,stdio:['ignore','pipe','pipe']});let browser;
 try{
  let ready=false;for(let i=0;i<100;i++){try{if((await fetch(base+'/api/dashboard')).status===401){ready=true;break;}}catch{}await new Promise(r=>setTimeout(r,100));}assert.ok(ready,'Server did not start');
  const code=readFileSync(path.join(directory,'auth','access-code.txt'),'utf8').trim();
  browser=await(engine==='webkit'?webkit:chromium).launch(engine==='webkit'?{headless:true}:{executablePath:process.env.CHROMIUM_PATH||'/usr/bin/chromium',headless:true,args:['--no-sandbox']});
  const context=await browser.newContext({...devices['iPhone 13'],locale:'de-DE',reducedMotion:'reduce'}),page=await context.newPage(),errors=[],external=[];
  page.on('pageerror',e=>errors.push(e.message));page.on('request',r=>{if(!r.url().startsWith(base)&&!r.url().startsWith('data:'))external.push(r.url());});
  await page.goto(base);await page.waitForURL('**/login');await audit(page,engine+' login');
  assert.equal((await page.request.get(base+'/api/export')).status(),401);
  async function login(){await page.locator('#access-code').fill(code);await page.locator('#login-form button').tap();await page.waitForURL(base+'/');await page.locator('#loading').waitFor({state:'hidden'});}
  await login();assert.match(await page.locator('#depot-metrics').innerText(),/500,00/);
  assert.equal(await page.locator('#source-depot').isVisible(),false);assert.equal(await page.locator('#proposal-form input[name=bid]').isEditable(),false);
  assert.ok(parseFloat(await page.locator('input[name=quantity]').first().evaluate(e=>getComputedStyle(e).fontSize))>=16);
  // Every original skill is runnable using fully fictional USD data.
  await page.locator('[data-page=analysen]').tap();assert.equal(await page.locator('.run-skill').count(),11);
  for(let i=0;i<11;i++){const response=page.waitForResponse(r=>r.url().endsWith('/api/skills/run'));await page.locator('.run-skill').nth(i).tap();const result=await(await response).json();assert.equal(result.synthetic,true);assert.equal(result.currency,'USD');await page.waitForFunction(title=>document.querySelector('#skill-output h2')?.textContent===title,result.title);}
  // Persistent settings and the emergency stop are usable by touch.
  await page.locator('[data-page=operations]').tap();assert.equal(await page.locator('input[name=ai_enabled]').isDisabled(),true);
  await page.locator('input[name="risk.max_position_eur"]').fill('200');await page.locator('input[name="risk.max_loss_eur"]').fill('10');
  assert.deepEqual(await page.locator('#operations-form').evaluate(form=>[...form.elements].filter(e=>e.willValidate&&!e.validity.valid).map(e=>({name:e.name,message:e.validationMessage}))),[]);
  await page.locator('#operations-form button[type=submit]').tap();await page.locator('#settings-feedback.success').waitFor();
  await page.locator('#emergency-stop').tap();await page.locator('#emergency-banner').waitFor({state:'visible'});
  assert.equal(await page.locator('#proposal-form button[type=submit]').isDisabled(),true);
  page.once('dialog',d=>d.accept());await page.locator('#emergency-stop').tap();await page.locator('#emergency-banner').waitFor({state:'hidden'});
  await page.locator('[data-page=depot]').tap();
  async function propose(side,reason){await page.locator('select[name=side]').selectOption(side);await page.locator('input[name=quantity]').first().fill('5');await page.locator('textarea[name=reason]').fill(reason);const response=page.waitForResponse(r=>r.url().endsWith('/api/proposals'));await page.locator('#proposal-form button[type=submit]').tap();const r=await(await response).json();assert.ok(r.id,JSON.stringify(r));await page.locator(`.fill-proposal[data-id="${r.id}"]`).waitFor();return r.id;}
  async function fill(id){await page.locator(`.fill-proposal[data-id="${id}"]`).tap();const response=page.waitForResponse(r=>r.url().endsWith('/api/paper/fill'));await page.locator('#fill-confirm').tap();assert.equal((await response).status(),200);await page.locator('#fill-dialog').waitFor({state:'hidden'});await page.waitForFunction(id=>!document.querySelector(`.fill-proposal[data-id="${id}"]`),id);}
  async function step(){const old=await page.locator('#demo-step').innerText();await page.locator('#advance-demo').tap();await page.waitForFunction(old=>document.querySelector('#demo-step').textContent!==old,old);}
  await fill(await propose('buy','Fiktiver Einstieg nach Risikoprüfung.'));await step();await page.locator('.quick-sell').tap();assert.equal(await page.locator('input[name=stop]').isDisabled(),true);await fill(await propose('sell','Ersten virtuellen Gewinn realisieren.'));
  await page.locator('[data-page=performance]').tap();assert.match(await page.locator('#performance-metrics').innerText(),/1,50/);assert.equal(await page.locator('#trade-history tbody tr').count(),2);
  await page.locator('[data-page=depot]').tap();await fill(await propose('buy','Zweiter fiktiver Testtrade.'));await step();await step();await step();await fill(await propose('sell','Virtuellen Verlust begrenzen.'));
  const reject=await propose('buy','Diesen Vorschlag bewusst verwerfen.');await page.locator(`.decline-proposal[data-id="${reject}"]`).tap();await page.waitForFunction(id=>!document.querySelector(`.decline-proposal[data-id="${id}"]`),reject);
  const expire=await propose('buy','Vor Kurswechsel prüfen.');await step();assert.equal(await page.locator(`.fill-proposal[data-id="${expire}"]`).count(),0);
  await page.locator('[data-page=simulation]').tap();await page.locator('#simulation-form button[type=submit]').tap();await page.locator('.quantile-chart').waitFor();
  for(const name of ['depot','analysen','simulation','performance','import','operations']){await page.locator(`[data-page=${name}]`).tap();const r=await page.evaluate(()=>({w:document.documentElement.scrollWidth,v:innerWidth}));assert.ok(r.w<=r.v,engine+' '+name+' overflow');await audit(page,engine+' '+name);}
  await page.locator('[data-page=import]').tap();assert.equal(await page.locator('#local-import-workspace').isVisible(),false);assert.match(await page.locator('#decisions').innerText(),/Vorschlag abgelehnt/);
  const count=await page.locator('.decision-entry').count();await page.reload();await page.locator('#loading').waitFor({state:'hidden'});assert.equal(await page.locator('.decision-entry').count(),count);assert.match(await page.locator('#depot-metrics').innerText(),/493,50/);
  await page.locator('[data-page=operations]').tap();assert.equal(await page.locator('input[name="risk.max_position_eur"]').inputValue(),'200.00');
  mkdirSync(path.join(root,'docs','screenshots'),{recursive:true});await page.locator('[data-page=depot]').tap();await page.screenshot({path:path.join(root,'docs','screenshots',`preview-${engine}-iphone.png`),animations:'disabled'});
  assert.equal((await page.request.get(base+'/api/export')).status(),200);await page.locator('#logout').tap();await page.waitForURL('**/login');assert.equal((await page.request.get(base+'/api/dashboard')).status(),401);await login();assert.match(await page.locator('#depot-metrics').innerText(),/493,50/);
  assert.deepEqual(errors,[],engine+' JS errors');assert.deepEqual(external,[],engine+' external requests');
  console.log(engine+': iPhone touch; auth; 11 skill runs; settings+Not-Aus; paper profit/loss; decline/expiry; journal persistence; six pages; simulation; export; logout/relogin passed.');
 }finally{if(browser)await browser.close();server.kill('SIGTERM');await new Promise(r=>server.once('exit',r));rmSync(directory,{recursive:true,force:true});}
}
(async()=>{for(const engine of engines)await run(engine);})().catch(e=>{console.error(e);process.exitCode=1;});
