/* v7 QA: fixed/free size modes, 8 resize handles, alignment guides.
   Run: node _staging/lumen-web/qa-v7.mjs
*/
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const WORK = 'C:\\Users\\yyy18\\Desktop\\harness\\_staging\\lumen-web';
const PAGE = 'file:///C:/Users/yyy18/Desktop/harness/web/index.html';
const PORT = 9347;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function getJSON(url) {
  return new Promise((resolve, reject) => {
    http.get(url, (res) => {
      let body = '';
      res.on('data', (d) => (body += d));
      res.on('end', () => { try { resolve(JSON.parse(body)); } catch (e) { reject(e); } });
    }).on('error', reject);
  });
}
async function waitForTarget() {
  for (let i = 0; i < 100; i++) {
    try {
      const list = await getJSON(`http://127.0.0.1:${PORT}/json/list`);
      const page = list.find((t) => t.type === 'page' && t.webSocketDebuggerUrl);
      if (page) return page;
    } catch (e) { /* not up */ }
    await sleep(200);
  }
  throw new Error('DevTools target never appeared');
}
class CDP {
  constructor(url) { this.url = url; this.id = 0; this.pending = new Map(); this.logs = []; }
  async connect() {
    this.ws = new WebSocket(this.url);
    await new Promise((resolve, reject) => { this.ws.onopen = resolve; this.ws.onerror = reject; });
    this.ws.onmessage = (ev) => {
      const m = JSON.parse(ev.data);
      if (m.id) {
        const p = this.pending.get(m.id);
        if (p) { this.pending.delete(m.id); m.error ? p.reject(new Error(JSON.stringify(m.error))) : p.resolve(m.result); }
        return;
      }
      if (m.method === 'Runtime.exceptionThrown') {
        const d = m.params.exceptionDetails || {};
        this.logs.push({ kind: 'exception', text: (d.exception && d.exception.description) || d.text || 'exception' });
      }
      if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') {
        this.logs.push({ kind: 'console', text: (m.params.args || []).map((a) => a.value ?? a.description ?? '').join(' ') });
      }
    };
    await this.send('Runtime.enable');
    await this.send('Log.enable');
  }
  send(method, params = {}) {
    return new Promise((resolve, reject) => {
      const id = ++this.id;
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async eval(expression) {
    const r = await this.send('Runtime.evaluate', { expression, returnByValue: true, userGesture: true });
    if (r.exceptionDetails) {
      const d = r.exceptionDetails;
      throw new Error((d.exception && d.exception.description) || d.text || 'eval error');
    }
    return r.result ? r.result.value : undefined;
  }
  async mouse(type, x, y, modifiers = 0, buttons = 0) {
    await this.send('Input.dispatchMouseEvent', {
      type, x, y, modifiers, button: type === 'mouseMoved' ? 'none' : 'left',
      buttons, clickCount: type === 'mouseMoved' ? 0 : 1
    });
  }
  async click(x, y) {
    await this.mouse('mousePressed', x, y, 0, 1);
    await this.mouse('mouseReleased', x, y, 0, 0);
    await sleep(220);
  }
  async drag(x0, y0, dx, dy, modifiers = 0, holdCheck) {
    await this.mouse('mousePressed', x0, y0, modifiers, 1);
    for (let i = 1; i <= 8; i++) {
      await this.mouse('mouseMoved', x0 + dx * i / 8, y0 + dy * i / 8, modifiers, 1);
      await sleep(18);
    }
    const held = holdCheck ? await this.eval(holdCheck) : null;
    await this.mouse('mouseReleased', x0 + dx, y0 + dy, modifiers, 0);
    await sleep(300);
    return held;
  }
  async rect(sel) {
    return this.eval(`(() => { const el=document.querySelector(${JSON.stringify(sel)}); if(!el)return null; const r=el.getBoundingClientRect(); return {x:r.left,y:r.top,w:r.width,h:r.height,cx:r.left+r.width/2,cy:r.top+r.height/2}; })()`);
  }
  async waitFor(expr, timeout = 8000) {
    const t = Date.now();
    while (Date.now() - t < timeout) { if (await this.eval(expr)) return true; await sleep(100); }
    return false;
  }
}

const report = { checks: [], errors: [] };
function check(name, ok, detail) {
  report.checks.push({ name, ok: !!ok, detail });
  console.log((ok ? 'ok    ' : 'FAIL  ') + name + (ok ? '' : '  ' + JSON.stringify(detail)));
}

const profile = path.join(WORK, 'v7-profile-' + Date.now());
const proc = spawn(EDGE, [
  '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
  '--remote-debugging-port=' + PORT, '--user-data-dir=' + profile,
  '--window-size=1920,1032', PAGE
], { stdio: 'ignore' });

let cdp;
try {
  const target = await waitForTarget();
  cdp = new CDP(target.webSocketDebuggerUrl);
  await cdp.connect();
  await cdp.send('Page.enable');
  await cdp.waitFor('!!window.__lumen');
  await sleep(500);

  // fixed mode default
  check('fixed mode default', await cdp.eval("window.__lumen.getMode()==='fixed'"));
  check('fixed mode grip visible', await cdp.eval("getComputedStyle(document.querySelector('.card[data-key=weather] .grip')).display!=='none'"));
  check('fixed mode handles inert', await cdp.eval("getComputedStyle(document.querySelector('.card[data-key=weather] .rh')).pointerEvents==='none'"));

  // panel mode UI
  await cdp.eval('window.__lumen.openPanel(); 1');
  await sleep(220);
  check('mode switch in panel', await cdp.eval("document.querySelectorAll('[data-act^=mode-]').length===2"));
  const panel = await cdp.rect('#panel');
  console.log('DEBUG mode rects', await cdp.eval("JSON.stringify(Array.from(document.querySelectorAll('[data-act^=mode-]')).map(function(e){var r=e.getBoundingClientRect();return {act:e.dataset.act,x:r.x,y:r.y,w:r.width,h:r.height};}))"));
  check('panel includes mode control', !!panel && panel.h > 380, panel);

  // hideable add tile + edge fallback
  await cdp.eval("document.querySelector('[data-act=toggle-add]').click(); 1");
  await sleep(180);
  check('add tile can be hidden', await cdp.eval("document.querySelector('#add-tile').hidden===true"));
  check('edge fallback visible', await cdp.eval("document.querySelector('#edge-add').hidden===false"));
  await cdp.eval('window.__lumen.closePanel(); 1');
  await sleep(150);
  check('hidden add leaves region', await cdp.eval("window.__lumen.getRegions().regions.every(function(r){return r.id!=='add';})"));
  await cdp.eval("document.querySelector('#edge-add').click(); 1");
  await sleep(180);
  check('edge fallback opens panel', await cdp.eval("document.querySelector('#panel').hidden===false"));
  await cdp.eval("document.querySelector('[data-act=toggle-add]').click(); 1");
  await sleep(100);
  check('add tile can be restored', await cdp.eval("document.querySelector('#add-tile').hidden===false"));

  // lyrics UI with a known song (data injected for deterministic layout)
  await cdp.eval("window.__lumen.closePanel(); 1");
  await sleep(120);
  await cdp.eval(`window.__lumen.setMediaForTest({title:'晴天',artist:'周杰伦',status:'Playing',position:9,duration:269,album:'叶惠美'});
    window.__lumen.setLyricsForTest([{t:0,text:'故事的小黄花'},{t:4,text:'从出生那年就飘着'},{t:8,text:'童年的荡秋千'},{t:12,text:'随记忆一直晃到现在'}],true); 1`);
  await sleep(220);
  check('lyrics rendered', await cdp.eval("document.querySelectorAll('.lyric-inline .lyric-line').length>0"));
  const lyricText = await cdp.eval("document.querySelector('.lyric-inline .lyric-line.current') && document.querySelector('.lyric-inline .lyric-line.current').textContent");
  check('lyrics current line highlighted', lyricText === '童年的荡秋千', lyricText);
  const lyricShot = await cdp.send('Page.captureScreenshot', { format: 'png', fromSurface: true });
  fs.writeFileSync(path.join(WORK, 'v8-lyrics.png'), Buffer.from(lyricShot.data, 'base64'));
  await cdp.eval('window.__lumen.resetLayout(); 1');
  await sleep(180);
  await cdp.eval('window.__lumen.closePanel(); 1');
  await sleep(120);

  // fixed mode still gets smart guides on drag
  const fixedW = await cdp.rect('.card[data-key=weather]');
  const fixedB = await cdp.rect('.card[data-key=balance]');
  const fixedGuides = await cdp.drag(fixedW.cx, fixedW.cy,
    (fixedB.x + fixedW.w / 2) - fixedW.cx,
    (fixedB.y + fixedW.h / 2) - fixedW.cy, 0,
    "document.querySelectorAll('#guides .gl').length");
  console.log('DEBUG fixed drag', await cdp.eval('JSON.stringify({w:window.__lumen.getLayout().cards.weather, guides:window.__lumen.getGuides(), hit:document.elementFromPoint(' + fixedW.cx + ',' + fixedW.cy + ') && document.elementFromPoint(' + fixedW.cx + ',' + fixedW.cy + ').className})'));
  check('fixed mode guides appear', fixedGuides > 0, { fixedGuides });
  await cdp.eval('window.__lumen.resetLayout(); 1');
  await sleep(250);

  // switch to free mode
  await cdp.eval("window.__lumen.setMode('free'); 1");
  await sleep(450);
  check('free mode active', await cdp.eval("window.__lumen.getMode()==='free'"));
  check('free mode card attr', await cdp.eval("document.querySelector('.card[data-key=weather]').dataset.sizeMode==='free'"));
  check('free mode grip hidden', await cdp.eval("getComputedStyle(document.querySelector('.card[data-key=weather] .grip')).display==='none'"));
  check('free mode 8 handles', await cdp.eval("document.querySelectorAll('.card[data-key=weather] .rh').length===8"));
  check('free mode handles are visual', await cdp.eval("getComputedStyle(document.querySelector('.card[data-key=weather] .rh')).pointerEvents==='none'"));

  // free-size music card: lyrics fill the large empty body
  await cdp.eval("window.__lumen.setFreeSize('music', 360, 260); 1");
  await sleep(320);
  check('free music uses lyrics body', await cdp.eval("!!document.querySelector('.card[data-key=music] .music-free')"));
  const freeLyricCount = await cdp.eval("document.querySelectorAll('.card[data-key=music] .lyrics-free .lyric-line').length");
  check('free music fills lyrics lines', freeLyricCount >= 4, { freeLyricCount });
  const freeLyricShot = await cdp.send('Page.captureScreenshot', { format: 'png', fromSurface: true });
  fs.writeFileSync(path.join(WORK, 'v8-music-free.png'), Buffer.from(freeLyricShot.data, 'base64'));
  console.log('DEBUG resize', await cdp.eval('JSON.parse(JSON.stringify(window.__lumen.debugResize("weather")))'));
  await cdp.eval(`window.__rlog=[]; window.__hit=null;
    interact(document.querySelector('.card[data-key="weather"]'))
      .on('down',function(e){window.__rlog.push('down:'+(e.target&&e.target.className))})
      .on('resizestart',function(){window.__rlog.push('start')})
      .on('resizemove',function(){window.__rlog.push('move')})
      .on('resizeend',function(){window.__rlog.push('end')}); 1`);

  // free arbitrary size via debug (also exercises geometry/rendering)
  await cdp.eval("window.__lumen.setFreeSize('weather', 300, 180); 1");
  await sleep(350);
  const wsize = await cdp.eval('window.__lumen.getLayout()');
  check('free size preserved', wsize.cards.weather.w === 300 && wsize.cards.weather.h === 180,
    wsize.cards.weather);
  const wr = await cdp.rect('.card[data-key=weather]');
  check('free DOM size', Math.abs(wr.w - 300) < 1 && Math.abs(wr.h - 180) < 1, wr);

  // drag with guide line: drag weather toward balance's left/center
  const bal = await cdp.rect('.card[data-key=balance]');
  const wx = await cdp.rect('.card[data-key=weather]');
  const guideCount = await cdp.drag(wx.cx, wx.cy,
    (bal.x + wx.w / 2) - wx.cx, (bal.y + wx.h / 2) - wx.cy, 0,
    "document.querySelectorAll('#guides .gl').length");
  check('alignment guides appear while dragging', guideCount > 0, { guideCount });

  // 8-handle resize: drag SE corner outward
  await cdp.eval("window.__lumen.setFreeSize('weather', 240, 160); 1");
  await sleep(250);
  const beforeResize = await cdp.rect('.card[data-key=calendar]');
  const se = await cdp.rect('.card[data-key=calendar] .rh-se');
  await cdp.drag(se.cx, se.cy, 50, 30, 0);
  const afterResize = await cdp.rect('.card[data-key=calendar]');
  console.log('DEBUG resize events', await cdp.eval('window.__rlog'), 'hit', await cdp.eval('document.elementFromPoint(' + se.cx + ',' + se.cy + ') && document.elementFromPoint(' + se.cx + ',' + se.cy + ').className'));
  console.log('DEBUG stack', await cdp.eval(`JSON.stringify((() => { const se=document.querySelector('.card[data-key="weather"] .rh-se'); const r=se.getBoundingClientRect(); return {parent:se.parentElement.className, inside:se.closest('.card').dataset.key, card:se.closest('.card').getBoundingClientRect(), rect:{x:r.x,y:r.y,w:r.width,h:r.height}, stack:document.elementsFromPoint(r.left+r.width/2,r.top+r.height/2).map(function(e){var s=getComputedStyle(e);return {tag:e.tagName,cls:e.className,z:s.zIndex,pe:s.pointerEvents,pos:s.position,disp:s.display,vis:s.visibility,op:s.opacity};})}; })())`));
  console.log('DEBUG force hit', await cdp.eval(`(() => { const se=document.querySelector('.card[data-key="weather"] .rh-se'); const r=se.getBoundingClientRect(); se.style.zIndex='9999'; se.style.opacity='1'; se.style.background='red'; se.style.pointerEvents='auto'; const h=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2); return {hit:h && (h.className+' / '+h.tagName), sePE:getComputedStyle(se).pointerEvents, seRect:se.getBoundingClientRect().toJSON(), parent:se.parentElement.className}; })()`));
  console.log('DEBUG stackprops', await cdp.eval(`JSON.stringify((() => { const card=document.querySelector('.card[data-key="weather"]'); const body=card.querySelector('.card-body'); const se=card.querySelector('.rh-se'); const attrs=['zIndex','position','opacity','transform','filter','perspective','willChange','contain','isolation','mixBlendMode','backdropFilter','pointerEvents']; function st(el){var c=getComputedStyle(el),o={};attrs.forEach(function(a){o[a]=c[a]});return o;} return {children:Array.from(card.children).map(function(e){return e.className+':'+e.tagName}), body:st(body), rh:st(se)}; })())`));
  check('free resize changed size', afterResize.w > beforeResize.w + 20 && afterResize.h > beforeResize.h + 10,
    { before: beforeResize, after: afterResize });
  const shot = await cdp.send('Page.captureScreenshot', { format: 'png', fromSurface: true });
  fs.writeFileSync(path.join(WORK, 'v7-free-mode.png'), Buffer.from(shot.data, 'base64'));

  // switch back to fixed; fixed size restored from saved fixed layout
  await cdp.eval("window.__lumen.setMode('fixed'); 1");
  await sleep(450);
  const fixed = await cdp.eval('window.__lumen.getLayout()');
  check('back to fixed mode', fixed.mode === 'fixed' && await cdp.eval("window.__lumen.getMode()==='fixed'"), fixed.mode);
  const fixedSize = fixed.cards.weather;
  check('fixed size restored', (fixedSize.span[0] === 1 && fixedSize.span[1] === 2) ||
    (fixedSize.span[0] === 2 && fixedSize.span[1] === 1) || (fixedSize.span[0] === 1 && fixedSize.span[1] === 1),
    fixedSize);
  check('both layouts kept', fixed.layouts && fixed.layouts.fixed && fixed.layouts.free,
    { hasFixed: !!(fixed.layouts && fixed.layouts.fixed), hasFree: !!(fixed.layouts && fixed.layouts.free) });

  // reset returns to aligned default
  await cdp.eval('window.__lumen.resetLayout(); 1');
  await sleep(300);
  const resetPos = await cdp.eval('window.__lumen.getLayout()');
  const xset = new Set(Object.values(resetPos.cards).map((c) => c.x));
  check('reset aligned columns', xset.size <= 6, { xs: [...xset] });

  // clean free-music screenshot for docs (only music visible)
  await cdp.eval(`window.__lumen.setMode('free');
    window.__lumen.setMediaForTest({title:'晴天',artist:'周杰伦',status:'Playing',position:65,duration:269,album:'叶惠美'});
    window.__lumen.setLyricsForTest([{t:0,text:'故事的小黄花'},{t:4,text:'从出生那年就飘着'},{t:8,text:'童年的荡秋千'},{t:12,text:'随记忆一直晃到现在'},{t:16,text:'Re So So Si Do Si La'},{t:20,text:'So La Si Si Si Si La Si La So'},{t:24,text:'吹着前奏望着天空'},{t:28,text:'我想起花瓣试着掉落'},{t:32,text:'为你翘课的那一天'},{t:36,text:'花落的那一天'},{t:40,text:'教室的那一间'},{t:44,text:'我怎么看不见'}],true);
    ['weather','balance','system','volume','battery','calendar'].forEach(function(k){ if(window.__lumen.getLayout().cards[k].visible) window.__lumen.toggleCard(k); });
    window.__lumen.setAddVisible(false);
    window.__lumen.setFreeRect('music', 420, 250, 363, 262); 1`);
  await sleep(500);
  const cleanShot = await cdp.send('Page.captureScreenshot', { format: 'png', fromSurface: true });
  fs.writeFileSync(path.join(WORK, 'v8-music-free-clean.png'), Buffer.from(cleanShot.data, 'base64'));

  check('no page JS errors', cdp.logs.length === 0, cdp.logs.slice(0, 8));
} catch (e) {
  report.errors.push(String((e && e.stack) || e));
  console.error('FATAL', e);
  if (cdp) console.error('PAGE LOGS', cdp.logs);
} finally {
  try { spawnSync('taskkill', ['/PID', String(proc.pid), '/T', '/F'], { stdio: 'ignore' }); } catch (e) { /* ignore */ }
  report.passed = report.checks.filter((c) => c.ok).length;
  report.failed = report.checks.filter((c) => !c.ok).length;
  fs.writeFileSync(path.join(WORK, 'qa-v7-report.json'), JSON.stringify(report, null, 2));
  console.log(`\n== ${report.passed} passed, ${report.failed} failed ==`);
}
