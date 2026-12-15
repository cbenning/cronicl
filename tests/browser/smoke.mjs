// Drives a built cronicl in headless Chrome over the DevTools protocol and checks real behaviour.
// Usage: node smoke.mjs <chrome-binary> <base-url> <screenshot-dir>
import { spawn } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import http from 'node:http';

const [chrome, base, shots] = process.argv.slice(2);
mkdirSync(shots, { recursive: true });
const port = 9300 + Math.floor(Math.random() * 400);
// A full Chrome needs --headless; chrome-headless-shell is always headless.
const headless = /headless[-_]shell/.test(chrome) ? [] : ['--headless=new'];
const proc = spawn(chrome, [...headless, '--no-sandbox', '--disable-gpu', '--hide-scrollbars', '--window-size=1400,820',
  `--remote-debugging-port=${port}`, 'about:blank'], { stdio: 'ignore' });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const getJSON = (url) => new Promise((resolve, reject) => {
  http.get(url, (res) => { let d = ''; res.on('data', (c) => (d += c)); res.on('end', () => resolve(JSON.parse(d))); }).on('error', reject);
});

let failures = 0;
const check = (name, ok, detail = '') => {
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${ok ? '' : '  -> ' + detail}`);
  if (!ok) failures++;
};

async function main() {
  let targets;
  for (let i = 0; i < 200; i++) { // a cold Chrome on a busy runner can take several seconds
    try { targets = await getJSON(`http://127.0.0.1:${port}/json`); break; } catch { await sleep(100); }
  }
  if (!targets) throw new Error('Chrome did not start: ' + chrome);
  const page = targets.find((t) => t.type === 'page');
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  let id = 0;
  const pending = new Map();
  const errors = [];
  const loadWaiters = [];
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
    else if (m.method === 'Page.loadEventFired') loadWaiters.splice(0).forEach((r) => r());
    else if (m.method === 'Runtime.exceptionThrown') errors.push(JSON.stringify(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text));
    else if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push(m.params.args.map((a) => a.value).join(' '));
  };
  await new Promise((r) => (ws.onopen = r));
  const send = (method, params = {}) => new Promise((res) => { const i = ++id; pending.set(i, res); ws.send(JSON.stringify({ id: i, method, params })); });
  await send('Runtime.enable');
  await send('Page.enable');
  // A full Chrome's headless window can be much shorter than --window-size says; fix the viewport the checks assume.
  await send('Emulation.setDeviceMetricsOverride', { width: 1400, height: 820, deviceScaleFactor: 1, mobile: false });
  const evalOnce = (expr) => send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
  const ev = async (expr) => {
    for (let tries = 0; ; tries++) {
      const r = await evalOnce(expr);
      if (r.result) return r.result.result.value;
      // The page navigated under us (a redirect, a link): wait for the new document to finish loading, then ask again.
      if (tries > 50 || !/context/i.test(JSON.stringify(r.error))) throw new Error(JSON.stringify(r.error) + ' in ' + expr.slice(0, 120));
      for (let i = 0; i < 100; i++) { await sleep(100); const q = await evalOnce(`document.readyState`); if (q.result?.result?.value === 'complete') break; }
    }
  };
  // The viewer reacts synchronously apart from one requestAnimationFrame redraw, so two frames is "settled".
  // Waiting on that instead of a fixed delay keeps the test fast and no less strict.
  const settle = () => ev('new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))');
  const navigate = async (url) => {
    const fired = new Promise((r) => { loadWaiters.push(r); setTimeout(r, 30000); });
    await send('Page.navigate', { url });
    await fired;
    await settle();
  };
  const loaded = async (page) => {
    for (let i = 0; i < 300; i++) { // up to 30s on a slow runner
      if (await ev(`location.pathname.endsWith('/${page}/') && document.readyState === 'complete'`)) return;
      await sleep(100);
    }
    throw new Error('page did not load: ' + page);
  };
  const until = async (expr, what) => { // pages fill in after a fetch, which can take longer than two frames on a slow runner
    for (let i = 0; i < 300; i++) { // up to 30s
      if (await ev(expr)) return true;
      await sleep(100);
    }
    console.log('      (timed out waiting for ' + what + ')');
    return false;
  };
  const shot = async (name) => {
    const r = await send('Page.captureScreenshot', { format: 'png' });
    writeFileSync(`${shots}/${name}.png`, Buffer.from(r.result.data, 'base64'));
  };
  const click = (sel) => ev(`(() => { const e = document.querySelector(${JSON.stringify(sel)}); if (!e) return false; e.dispatchEvent(new MouseEvent('click', {bubbles: true})); return true; })()`);
  // Old-style test addresses ('#/tree/x', '#/focus/x', '#/timeline/x') mapped to the page and in-page hash that own them now.
  const where = (h) => {
    let m;
    if ((m = /^#\/timeline(?:\/(.*))?$/.exec(h))) return ['timeline', m[1] ? '#' + m[1] : ''];
    if ((m = /^#\/focus\/(.*)$/.exec(h))) return ['tree', '#focus/' + m[1]];
    if ((m = /^#\/tree(?:\/(.*))?$/.exec(h))) return ['tree', m[1] ? '#' + m[1] : ''];
    if ((m = /^#\/(.+)$/.exec(h))) return ['tree', '#' + m[1]];
    return ['tree', ''];
  };
  const goto = async (h) => {
    const [page, hash] = where(h);
    if ((await ev('location.pathname')).endsWith('/' + page + '/')) await ev(`location.hash = ${JSON.stringify(hash || '#')}`);
    else { await send('Page.navigate', { url: base + '/' + page + '/' + hash }); await loaded(page); }
    await settle();
  };

  await send('Page.navigate', { url: base + '/tree/' });
  await loaded('tree');
  await settle();

  // ---- tree
  const nodeCount = await ev(`document.querySelectorAll('.node').length`);
  check('tree renders nodes', nodeCount >= 5, nodeCount);
  const strokes = await ev(`(() => { const css = (sel, prop) => { const e = document.querySelector(sel); return e ? getComputedStyle(e)[prop] : null; }; return { childW: parseFloat(css('.edge.child', 'strokeWidth')), spouseW: parseFloat(css('.edge.spouse', 'strokeWidth')), edgeFx: css('.edge.child', 'vectorEffect'), nodeFx: css('.node rect', 'vectorEffect'), nodeW: parseFloat(css('.node rect', 'strokeWidth')), dotR: parseFloat((document.querySelector('.union') || {getAttribute: () => '0'}).getAttribute('r')) }; })()`);
  check('edges keep a constant on-screen width at any zoom', strokes.edgeFx === 'non-scaling-stroke' && strokes.nodeFx === 'non-scaling-stroke', JSON.stringify(strokes));
  check('parent-to-child lines are heavier than spouse links and never hairlines', strokes.childW >= 1.25 && strokes.spouseW >= 1 && strokes.childW > strokes.spouseW, JSON.stringify(strokes));
  check('box outlines are thin at rest', strokes.nodeW <= 1, String(strokes.nodeW));
  check('couple junction dots stay visible when zoomed out', strokes.dotR >= 3, JSON.stringify(strokes));
  const overflow = await ev(`(() => { const bad = []; document.querySelectorAll('.node').forEach((g) => { const r = g.querySelector('rect').getBBox(); g.querySelectorAll('text').forEach((t) => { if (!t.textContent) return; const b = t.getBBox(); if (b.x < r.x + 4 || b.x + b.width > r.x + r.width - 4) bad.push(g.dataset.id + ':' + t.textContent + ':' + Math.round(b.width) + '/' + r.width); }); }); return bad; })()`);
  check('no node text comes within 4px of its box edge', overflow.length === 0, overflow.join('; '));
  const sameRow = await ev(`(() => { const y = (id) => document.querySelector('.node[data-id="' + id + '"] rect')?.getAttribute('y'); return [y('smith-bob'), y('ellsworth-maude')]; })()`);
  check('siblings share a row', sameRow[0] && sameRow[0] === sameRow[1], JSON.stringify(sameRow));
  check('ended partnership draws a dashed spouse line', (await ev(`document.querySelectorAll('.edge.spouse.ended').length`)) >= 1);
  check('ended partnership has a hollow dot', (await ev(`document.querySelectorAll('.union.ended').length`)) >= 1);

  // ---- unconnected people are set apart
  check('people with no relatives sit in a labelled group below the tree', (await ev(`(() => { const label = [...document.querySelectorAll('#tree .group-label')].find((t) => /Not connected/.test(t.textContent)); const lone = document.querySelector('.node[data-id="lone-person"] rect'); const bob = document.querySelector('.node[data-id="smith-bob"] rect'); return !!label && !!lone && Number(lone.getAttribute('y')) > Number(bob.getAttribute('y')) + 64; })()`)) === true);

  // ---- resting state: quiet and uniform
  check('at rest every connector is one neutral colour, with no per-family rainbow', (await ev(`new Set([...document.querySelectorAll('.edge')].map((e) => getComputedStyle(e).stroke)).size === 1 && document.querySelectorAll('.edge[class*="fam-"]').length === 0`)) === true);
  check('no legend and no highlight mode when nothing is selected', (await ev(`document.getElementById('legend').hidden && !document.getElementById('tree').classList.contains('has-hl')`)) === true);

  // ---- hover only accents the node under the pointer (recolouring the whole tree on hover made panning lag)
  const centre = (id) => ev(`(() => { const r = document.querySelector('.node[data-id="${id}"] rect').getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()`);
  const restStroke = await ev(`getComputedStyle(document.querySelector('.node[data-id="smith-bob"] rect')).stroke`);
  const [bx, by] = await centre('smith-bob');
  await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: bx, y: by });
  await settle();
  const hoverStroke = await ev(`getComputedStyle(document.querySelector('.node[data-id="smith-bob"] rect')).stroke`);
  check('the hovered person is accented', hoverStroke !== restStroke, restStroke + ' -> ' + hoverStroke);
  check('hovering does not recolour the rest of the tree or open anything', (await ev(`!document.getElementById('tree').classList.contains('has-hl') && document.getElementById('legend').hidden && document.getElementById('panel').hidden && document.querySelectorAll('.node.lin, .node.dim, .node.related, .edge.hi').length === 0`)) === true);
  await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: 5, y: 5 });
  await settle();
  check('moving off restores the resting look', (await ev(`getComputedStyle(document.querySelector('.node[data-id="smith-bob"] rect')).stroke`)) === restStroke);

  // ---- panel open / close / deselect
  await click('.node[data-id="smith-bob"]');
  await settle();
  check('click opens the panel', (await ev(`!document.getElementById('panel').hidden`)) === true);
  check('panel shows the person', (await ev(`document.querySelector('#panel h2')?.textContent`)) === 'Bob Smith');
  check('panel avatar shows initials', (await ev(`document.querySelector('#panel .avatar')?.textContent`)) === 'BS');
  check('panel groups relatives as chips', (await ev(`document.querySelectorAll('#panel .chip').length`)) >= 2);
  check('panel lists siblings', /Siblings/.test(await ev(`document.getElementById('panel').textContent`)));
  check('panel has action pills', (await ev(`document.querySelectorAll('#panel .pill').length`)) >= 3);
  check('node is highlighted', (await ev(`document.querySelectorAll('.node.selected').length`)) === 1);
  check('url records the selection', (await ev(`location.hash`)) === '#smith-bob');
  check('selected person lights up connectors', (await ev(`document.querySelectorAll('.edge.hi').length`)) >= 1);
  check('relatives are marked', (await ev(`document.querySelectorAll('.node.lin, .node.related').length`)) >= 2);
  check('unrelated people and lines are faded', (await ev(`document.querySelectorAll('.node.dim').length`)) >= 1);
  // ---- default: lineage colours
  const hsvSat = (sel) => ev(`(() => { const css = getComputedStyle(document.querySelector(${JSON.stringify(sel)})).stroke; const c = document.createElement('canvas').getContext('2d', { willReadFrequently: true }); c.fillStyle = '#000'; c.fillStyle = css; c.fillRect(0, 0, 1, 1); const m = c.getImageData(0, 0, 1, 1).data; return (Math.max(m[0], m[1], m[2]) - Math.min(m[0], m[1], m[2])) / Math.max(m[0], m[1], m[2], 1); })()`);
  check('highlighted lines and outlines are slim', (await ev(`parseFloat(getComputedStyle(document.querySelector('.edge.lin')).strokeWidth) <= 1.75 && parseFloat(getComputedStyle(document.querySelector('.node.lin rect')).strokeWidth) <= 1.75`)) === true);
  const satOld = await hsvSat('.node.lin-old rect');
  const satNew = await hsvSat('.node.lin-new rect');
  check('the generation colours are muted, not saturated', satOld <= 0.62 && satNew <= 0.62, satOld.toFixed(2) + ' / ' + satNew.toFixed(2));
  check('the generation ramp is the default colouring', (await ev(`document.querySelectorAll('.node.lin-old').length >= 1 && document.querySelectorAll('.node.lin-new').length >= 1 && document.querySelectorAll('.edge.lin').length >= 1`)) === true);
  check('oldest and youngest are different colours', (await ev(`(() => { const c = (sel) => getComputedStyle(document.querySelector(sel + ' rect')).stroke; return c('.node.lin-old') !== c('.node.lin-new'); })()`)) === true);
  check('relatives off the line fade', (await ev(`document.querySelector('.node[data-id="ellsworth-maude"]').classList.contains('dim')`)) === true);
  check('the selected person keeps their own outline', (await ev(`document.querySelectorAll('.node.selected').length`)) === 1);
  check('the legend shows the ramp and its ends', (await ev(`(() => { const l = document.getElementById('legend'); return !l.hidden && !!l.querySelector('.legend-ramp') && /generations? (up|down)/.test(l.textContent); })()`)) === true);
  check('node tooltips say how many generations away someone is', (await ev(`[...document.querySelectorAll('.node.lin-old title')].some((t) => /generations? above/.test(t.textContent))`)) === true);
  check('the legend offers both colour modes', (await ev(`!!document.querySelector('#legend [data-mode="family"]') && !!document.querySelector('#legend [data-mode="lineage"]')`)) === true);
  // ---- relationship colours, one click away
  await click('#legend [data-mode="family"]');
  await settle();
  check('parents, siblings and children are told apart by role', (await ev(`document.querySelectorAll('.node.role-parent').length >= 2 && document.querySelectorAll('.node.role-sibling').length >= 1 && document.querySelectorAll('.node.lin').length === 0`)) === true);
  check('the connectors carry the same roles', (await ev(`document.querySelectorAll('.edge.role-parent').length >= 1 && document.querySelectorAll('.edge.role-sibling').length >= 1`)) === true);
  check('roles are different colours', (await ev(`(() => { const c = (sel) => getComputedStyle(document.querySelector(sel)).stroke; return c('.edge.role-parent') !== c('.edge.role-sibling'); })()`)) === true);
  check('the legend names the roles on screen', (await ev(`(() => { const l = document.getElementById('legend'); return !l.hidden && /Parents/.test(l.textContent) && /Siblings/.test(l.textContent); })()`)) === true);
  check('the chosen mode is remembered', (await ev(`localStorage.getItem('cronicl.colourMode')`)) === 'family');
  await click('#legend [data-mode="lineage"]');
  await settle();
  check('switching back restores the generation ramp', (await ev(`document.querySelectorAll('.node.lin-old').length >= 1 && document.querySelectorAll('.node.role-parent').length === 0`)) === true);
  await shot('tree-panel-open');
  await click('#panel .close');
  await settle();
  check('close button hides the panel', (await ev(`document.getElementById('panel').hidden`)) === true);
  check('close deselects the node', (await ev(`document.querySelectorAll('.node.selected').length`)) === 0);
  check('close clears the url selection', (await ev(`location.hash`)) === '');
  check('close removes all highlighting', (await ev(`document.querySelectorAll('.edge.hi, .edge.dim, .node.dim, .node.related, .node.lin').length`)) === 0);
  check('close hides the legend', (await ev(`document.getElementById('legend').hidden`)) === true);
  await click('.node[data-id="smith-john"]');
  await settle();
  await ev(`document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))`);
  await settle();
  check('Escape closes the panel', (await ev(`document.getElementById('panel').hidden`)) === true);
  await click('.node[data-id="smith-john"]');
  await settle();
  await click('#tree');
  await settle();
  check('clicking empty canvas closes the panel', (await ev(`document.getElementById('panel').hidden`)) === true);

  await goto('#/tree/smith-john');
  await settle();
  check('panel shows when the marriage ended', /divorced 1945/.test(await ev(`document.getElementById('panel').textContent`)));
  await click('#panel .close');
  await settle();

  // ---- focused tree
  await goto('#/focus/smith-amy');
  await settle();
  const focusIds = await ev(`[...document.querySelectorAll('.node')].map((n) => n.dataset.id).sort()`);
  check('focused tree shows only the line above and below', JSON.stringify(focusIds) === JSON.stringify(['brown-mary', 'jones-jane', 'smith-amy', 'smith-bob', 'smith-john']), JSON.stringify(focusIds));
  check('focused tree leaves siblings out', !focusIds.includes('smith-tom'));
  check('focus bar names the person', /Focused on Amy Smith/.test(await ev(`document.getElementById('focus-bar').textContent`)));
  check('focus person is marked', (await ev(`document.querySelectorAll('.node.focus').length`)) === 1);
  check('"This person\'s line" is current in a focused tree', (await ev(`document.querySelector('#modes a[data-mode="line"]').getAttribute('aria-current')`)) === 'page');
  await shot('tree-focus');
  await click('.node[data-id="smith-bob"]');
  await settle();
  check('selecting inside the focus keeps the focus url', (await ev(`location.hash`)) === '#focus/smith-amy');
  check('selecting inside the focus highlights', (await ev(`document.querySelectorAll('.edge.hi').length`)) >= 1);
  await click('#panel .close');
  await settle();
  check('deselecting in a focused tree returns to the whole tree', (await ev(`location.hash.replace('#', '')`)) === '' && (await ev(`document.getElementById('focus-bar').hidden`)) === true && (await ev(`document.querySelectorAll('.node').length`)) > 5);
  check('"Everyone" is current again, not "This person\'s line"', (await ev(`document.querySelector('#modes a[data-mode="all"]').getAttribute('aria-current')`)) === 'page' && (await ev(`document.querySelector('#modes a[data-mode="line"]').hasAttribute('aria-current')`)) === false);
  await goto('#/focus/smith-amy');
  await settle();
  await ev(`(() => { const s = document.getElementById('search'); s.value = 'tom'; s.dispatchEvent(new Event('input')); })()`);
  await settle();
  await ev(`document.querySelector('#results [role="option"]').click()`);
  await settle();
  check('searching for someone outside the focus refocuses', (await ev(`location.hash`)) === '#focus/smith-tom');
  await ev(`document.querySelector('#focus-bar a.back').click()`);
  await settle();
  check('"Show full tree" returns to the full tree on that person', (await ev(`location.hash`)) === '#smith-tom');
  check('full tree is back and the bar is gone', (await ev(`document.querySelectorAll('.node').length`)) > 5 && (await ev(`document.getElementById('focus-bar').hidden`)) === true);
  await goto('#/tree');
  await click('.node[data-id="smith-bob"]');
  await settle();
  await ev(`document.querySelector('#panel a[href$="#focus/smith-bob"]').click()`);
  await settle();
  check('panel "Their line" action focuses the person', (await ev(`location.hash`)) === '#focus/smith-bob' && (await ev(`document.querySelectorAll('.node.focus').length`)) === 1);
  await ev(`document.querySelector('#focus-bar a.back').click()`);
  await settle();

  // ---- timeline
  await goto('#/timeline');
  check('the timeline page shows the timeline and really hides the tree', (await ev(`getComputedStyle(document.getElementById('timeline')).display !== 'none' && getComputedStyle(document.getElementById('tree')).display === 'none'`)) === true);
  check('the relationship legend never shows over the timeline', (await ev(`document.getElementById('legend').hidden`)) === true);
  check('the site nav marks Timeline current', (await ev(`document.querySelector('.site-bar nav a[aria-current="page"]').textContent`)) === 'Timeline');
  const tl = await ev(`(() => { const now = new Date().getFullYear(); const labels = [...document.querySelectorAll('#timeline-axis .tick-label')].map((t) => Number(t.textContent)); const r = (sel) => { const e = document.querySelector(sel); return e ? e.getBoundingClientRect() : null; }; const bob = r('.span-row[data-id="smith-bob"] .bar'); const kid = r('.span-row[data-id="kid-now"] .bar'); const old = r('.span-row[data-id="old-open"] .bar'); const svg = r('#timeline-svg'); return { rows: document.querySelectorAll('.span-row').length, pills: document.querySelectorAll('.ev').length, maxLabel: Math.max.apply(null, labels), now, bobW: bob && bob.width, kidRight: kid && kid.right, oldW: old && old.width, svgRight: svg.right, living: !!document.querySelector('.span-row[data-id="kid-now"] .bar.open-living'), unknown: !!document.querySelector('.span-row[data-id="old-open"] .bar.open-unknown'), loneRow: !!document.querySelector('.span-row[data-id="lone-person"]') }; })()`);
  check('one lifespan row per dated person, and no event pills', tl.rows >= 5 && tl.pills === 0 && !tl.loneRow, JSON.stringify(tl));
  check('the axis does not run past next year', tl.maxLabel <= tl.now + 1, JSON.stringify(tl));
  check('a living person\'s bar runs to today; an unknown end is a short fading stub', tl.living && tl.unknown && tl.kidRight > tl.svgRight - 80 && tl.oldW < tl.bobW, JSON.stringify(tl));
  check('timeline header says family', (await ev(`document.querySelector('#timeline-head h2')?.textContent`)) === 'Family timeline');
  await shot('timeline-family');

  // ---- moving along the timeline
  const mouse = (type, x, y, extra = {}) => send('Input.dispatchMouseEvent', { type, x, y, ...extra });
  const readout = () => ev(`document.getElementById('tl-range').textContent`);
  const yearsInView = async () => Number(/·\s+(\d+) years/.exec(await readout())?.[1]);
  const r0 = await readout();
  check('timeline shows a position indicator', /years in view/.test(r0), r0);
  check('timeline has pan and zoom buttons', (await ev(`['tl-left','tl-right','tl-zoom-in','tl-zoom-out','tl-fit'].every((i) => !!document.getElementById(i))`)) === true);
  // the whole axis is on screen at first, so there is nothing to pan until the view is zoomed in
  await click('#tl-zoom-in'); await click('#tl-zoom-in'); await click('#tl-zoom-in');
  await mouse('mouseMoved', 700, 650);
  await mouse('mousePressed', 700, 650, { button: 'left', clickCount: 1 });
  await mouse('mouseMoved', 500, 650, { buttons: 1 });
  await mouse('mouseReleased', 500, 650, { button: 'left', clickCount: 1 });
  const r1 = await readout();
  check('dragging pans the timeline', r1 !== r0, `${r0} -> ${r1}`);
  await mouse('mouseMoved', 200, 650);
  await mouse('mouseMoved', 100, 650);
  check('the drag really releases', (await readout()) === r1);
  await mouse('mouseWheel', 700, 400, { deltaX: 200, deltaY: 0 });
  const r2 = await readout();
  check('sideways wheel pans', r2 !== r1, `${r1} -> ${r2}`);
  await mouse('mouseWheel', 700, 400, { deltaX: 0, deltaY: 200, modifiers: 8 });
  const r3 = await readout();
  check('Shift+wheel pans', r3 !== r2, `${r2} -> ${r3}`);
  const before = await yearsInView();
  await mouse('mouseWheel', 700, 400, { deltaX: 0, deltaY: -300 });
  await mouse('mouseWheel', 700, 400, { deltaX: 0, deltaY: -30, modifiers: 2 });
  check('Ctrl+wheel zooms in', (await yearsInView()) < before);
  await click('#tl-right');
  const r4 = await readout();
  check('right button moves along the timeline', r4 !== (await (async () => { await click('#tl-left'); await click('#tl-left'); return readout(); })()));
  const z0 = await yearsInView();
  await click('#tl-zoom-in');
  check('zoom-in button zooms in', (await yearsInView()) < z0);
  await click('#tl-zoom-out');
  await click('#tl-zoom-out');
  check('zoom-out button zooms out', (await yearsInView()) > z0);
  const thumbPct = await ev(`parseFloat(document.querySelector('#timeline-scroll .thumb').style.width)`);
  check('scrollbar thumb reflects the visible part', thumbPct > 0 && thumbPct <= 100, thumbPct);
  const k0 = await readout();
  await ev(`document.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowLeft', bubbles: true}))`);
  check('arrow keys move along the timeline', (await readout()) !== k0);
  await click('#tl-fit');
  check('Fit restores the overview', (await readout()) === r0);
  await mouse('mousePressed', 80, 770, { button: 'left', clickCount: 1 });
  await mouse('mouseReleased', 80, 770, { button: 'left', clickCount: 1 });
  const geom = await ev(`(() => { const r = document.getElementById('timeline-scroll').getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; })()`);
  check('scrollbar is on screen', geom[2] > 100 && geom[1] > 0, JSON.stringify(geom));
  await click('#timeline-svg .span-row');
  await settle();
  check('clicking a person\'s row opens the panel', (await ev(`!document.getElementById('panel').hidden`)) === true);
  await click('#panel .close');
  await settle();
  check('panel closes in the timeline too', (await ev(`document.getElementById('panel').hidden`)) === true);

  // ---- vertical scrolling is the browser's own
  await send('Emulation.setDeviceMetricsOverride', { width: 1400, height: 330, deviceScaleFactor: 1, mobile: false });
  await goto('#/timeline');
  const nat = await ev(`(() => { const box = document.getElementById('timeline-rows'); const svg = document.getElementById('timeline-svg'); const fire = (init) => { const e = new WheelEvent('wheel', Object.assign({ bubbles: true, cancelable: true }, init)); box.dispatchEvent(e); return e.defaultPrevented; }; return { overflow: getComputedStyle(box).overflowY, scrollable: box.scrollHeight > box.clientHeight, svgH: svg.getBoundingClientRect().height, rows: window.croniclViewer ? 0 : 0, plainPrevented: fire({ deltaY: 60 }), ctrlPrevented: fire({ deltaY: 60, ctrlKey: true }), shiftPrevented: fire({ deltaY: 60, shiftKey: true }) }; })()`);
  check('the rows scroll natively: a plain wheel is left to the browser, zoom and sideways are ours', nat.overflow === 'auto' && nat.scrollable && !nat.plainPrevented && nat.ctrlPrevented && nat.shiftPrevented, JSON.stringify(nat));
  await ev(`document.getElementById('timeline-rows').scrollTop = 100000`);
  let last;
  for (let i = 0; i < 30; i++) { await sleep(100); last = await ev(`(() => { const box = document.getElementById('timeline-rows'); const rows = [...document.querySelectorAll('.span-row')]; const b = box.getBoundingClientRect(); return { drawn: rows.length, visible: rows.some((r) => { const q = r.getBoundingClientRect(); return q.bottom > b.top && q.top < b.bottom; }), scrollTop: box.scrollTop, scrollHeight: box.scrollHeight, clientHeight: box.clientHeight, box: [b.top, b.bottom], first: rows[0] && [rows[0].getBoundingClientRect().top, rows[0].getBoundingClientRect().bottom, rows[0].getAttribute('transform')], inner: window.innerHeight }; })()`); if (last.visible) break; } // rows are redrawn on the next animation frame
  check('scrolling to the bottom draws the last rows', last.visible, JSON.stringify(last));
  await send('Emulation.setDeviceMetricsOverride', { width: 1400, height: 820, deviceScaleFactor: 1, mobile: false });

  // ---- a person's route in the timeline
  await goto('#/timeline/smith-bob');
  const sel = await ev(`(() => { const row = document.querySelector('.span-row.selected'); const b = row && row.getBoundingClientRect(); const s = document.getElementById('timeline-rows').getBoundingClientRect(); return { id: row && row.dataset.id, inView: !!b && b.top >= s.top && b.bottom <= s.bottom, dim: document.querySelectorAll('.span-row.dim').length, related: document.querySelectorAll('.span-row.related').length, panel: !document.getElementById('panel').hidden }; })()`);
  check('a person route selects their row, scrolls it into view and dims strangers', sel.id === 'smith-bob' && sel.inView && sel.dim >= 1 && sel.related >= 1 && sel.panel, JSON.stringify(sel));
  await goto('#/timeline/lone-person');
  check('an undated person opens the panel and the undated list', (await ev(`!document.getElementById('panel').hidden && document.getElementById('undated').open`)) === true);
  check('timeline colours come from tokens', (await ev(`getComputedStyle(document.documentElement).getPropertyValue('--ev-birth').trim().length > 0`)) === true);
  await shot('timeline-person');
  await goto('#/timeline/nobody-here');
  check('unknown person is reported, not crashed', /No such person/.test(await ev(`document.getElementById('timeline-head').textContent`)));

  // ---- navigation back and legacy route
  await goto('#/smith-bob');
  check('legacy #/<id> opens the tree selection', (await ev(`getComputedStyle(document.getElementById('tree')).display !== 'none' && getComputedStyle(document.getElementById('timeline')).display === 'none' && !!document.querySelector('.node.selected')`)) === true);

  // ---- search
  await goto('#/tree');
  await ev(`(() => { const s = document.getElementById('search'); s.value = 'tom'; s.dispatchEvent(new Event('input')); })()`);
  await settle();
  check('search lists matches', (await ev(`document.querySelectorAll('#results li').length`)) >= 1);

  // ---- opening view
  await navigate('about:blank');
  await navigate(base + '/tree.html');
  const home = 'smith-bob';
  check('no home person unless the owner chose one, so the Home button is hidden', (await ev(`document.querySelector('meta[name="cronicl-home"]').content`)) === '' && (await ev(`document.querySelector('#tree-controls [data-act="home"]').hidden`)) === true);
  check('with no route and nobody chosen the viewer opens the overall tree', (await ev('location.hash')) === '', await ev('location.hash'));
  check('"Everyone" is current on the overall tree', (await ev(`document.querySelector('#modes a[aria-current="page"]').textContent`)) === 'Everyone');
  await goto('#/focus/' + home);
  check('"This person\'s line" is current in a focused tree', (await ev(`document.querySelector('#modes a[aria-current="page"]').textContent`)) === 'This person\'s line');
  const openH = await ev(`document.querySelector('.node rect').getBoundingClientRect().height`);
  check('nodes open at a readable size', openH >= 64 * 0.6, openH);
  await goto('#/tree');
  for (let i = 0; i < 12; i++) await ev(`document.getElementById('tree').dispatchEvent(new WheelEvent('wheel', { deltaY: 600, clientX: 600, clientY: 400, bubbles: true, cancelable: true }))`);
  await settle(); // the wheel redraws on the next frame
  check('the tree can be zoomed far out', (await ev(`document.querySelector('.node rect').getBoundingClientRect().height`)) < 64 * 0.35);
  await goto('#/tree/smith-bob');
  const selH = await ev(`document.querySelector('.node.selected rect').getBoundingClientRect().height`);
  check('selecting a person from far out zooms in to them', Math.abs(selH - 64) < 1, selH);

  // ---- controls
  await goto('#/tree');
  const h0 = await ev(`document.querySelector('.node rect').getBoundingClientRect().height`);
  await click('#tree-controls [data-act="zoom-in"]');
  const h1 = await ev(`document.querySelector('.node rect').getBoundingClientRect().height`);
  check('the + button zooms in by one step', Math.abs(h1 / h0 - 1.4) < 0.02 || h1 === 64 * 3, h0 + ' -> ' + h1);
  await goto('#/tree/smith-bob');
  const p0 = await ev(`document.querySelector('.node.selected rect').getBoundingClientRect().height`);
  await ev(`(() => { const t = document.getElementById('tree'); const pe = (type, id, x, target) => (target || t).dispatchEvent(new PointerEvent(type, { pointerId: id, clientX: x, clientY: 400, bubbles: true })); pe('pointerdown', 1, 500); pe('pointerdown', 2, 600); pe('pointermove', 2, 800, window); pe('pointerup', 1, 500, window); pe('pointerup', 2, 800, window); })()`);
  await settle();
  const p1 = await ev(`document.querySelector('.node.selected rect').getBoundingClientRect().height`);
  check('two pointers moving apart zoom in, and the panel stays open', p1 > p0 * 1.5 && (await ev(`!document.getElementById('panel').hidden`)) === true, p0 + ' -> ' + p1);
  await ev(`document.dispatchEvent(new KeyboardEvent('keydown', { key: '0', bubbles: true }))`);
  check('the 0 key fits the tree', (await ev(`document.querySelector('.node.selected rect').getBoundingClientRect().height`)) < p1);
  check('controls are hidden on the timeline', (await goto('#/timeline'), await ev(`document.getElementById('tree-controls').hidden`)) === true);

  // ---- level of detail
  await goto('#/tree');
  for (let i = 0; i < 12; i++) await ev(`document.getElementById('tree').dispatchEvent(new WheelEvent('wheel', { deltaY: 600, clientX: 600, clientY: 400, bubbles: true, cancelable: true }))`);
  await settle(); // the wheel redraws on the next frame
  check('far out, names give way to family labels', (await ev(`(() => { const t = document.getElementById('tree'); const name = document.querySelector('.node text'); const label = document.querySelector('.group-label.island'); return t.classList.contains('lod-far') && getComputedStyle(name).display === 'none' && !!label && getComputedStyle(label).display !== 'none'; })()`)) === true);
  await click('#tree-controls [data-act="fit"]');
  check('island labels are hidden when names are readable', (await ev(`(() => { const l = document.querySelector('.group-label.island'); return document.getElementById('tree').classList.contains('lod-near') && (!l || getComputedStyle(l).display === 'none'); })()`)) === true);

  // ---- focus extras
  await goto('#/focus/smith-bob');
  const badge = await ev(`(() => { const b = document.querySelector('.node .more'); return b ? b.textContent : null; })()`);
  check('a focused tree marks nodes with relatives it leaves out', /^\+\d+$/.test(badge || ''), badge);
  check('the focus node and a selected node share one accent', (await ev(`(() => { const f = getComputedStyle(document.querySelector('.node.focus rect')).stroke; document.querySelector('.node:not(.focus)').dispatchEvent(new MouseEvent('click', { bubbles: true })); return f === getComputedStyle(document.querySelector('.node.selected rect')).stroke; })()`)) === true);
  check('the legend counts generations in words', /generations? (up|down)/.test(await ev(`document.getElementById('legend').textContent`)));
  check('the legend ends sit on one line with space between them', (await ev(`(() => { const s = [...document.querySelectorAll('#legend .legend-ends span')]; const r = s.map((e) => e.getBoundingClientRect()); return s.length > 1 && r.every((b, i) => b.height < 24 && (i === 0 || b.left - r[i - 1].right >= 8)); })()`)) === true);

  // ---- routing, selection and input (#42)
  const tf = () => ev(`document.querySelector('#tree > g').getAttribute('transform')`);
  const KEYS = { Enter: 13, Escape: 27, ' ': 32, ArrowLeft: 37, ArrowUp: 38, ArrowRight: 39, ArrowDown: 40, '0': 48 };
  const key = async (k) => {
    await send('Input.dispatchKeyEvent', { type: 'rawKeyDown', key: k, code: k, windowsVirtualKeyCode: KEYS[k], nativeVirtualKeyCode: KEYS[k] });
    if (k === '0') await send('Input.dispatchKeyEvent', { type: 'char', key: k, text: k });
    await send('Input.dispatchKeyEvent', { type: 'keyUp', key: k, code: k, windowsVirtualKeyCode: KEYS[k], nativeVirtualKeyCode: KEYS[k] });
    await settle();
  };
  const zoomOut = async () => {
    for (let i = 0; i < 12; i++) await ev(`document.getElementById('tree').dispatchEvent(new WheelEvent('wheel', { deltaY: 600, clientX: 600, clientY: 400, bubbles: true, cancelable: true }))`);
    await settle();
  };
  const offCentre = `(() => { const n = document.querySelector('.node.selected rect').getBoundingClientRect(); const t = document.getElementById('tree').getBoundingClientRect(); return Math.abs((n.left + n.width / 2) - (t.left + t.width / 2)); })()`;

  await navigate('about:blank');
  await navigate(base + '/tree/#%E0%A4%A');
  check('a broken escape in a tree address still shows the tree', await until(`document.querySelectorAll('.node').length > 5 && !document.querySelector('.error')`, 'the tree'));
  await navigate('about:blank');
  await navigate(base + '/timeline/#%');
  check('a broken escape in a timeline address is reported as naming nobody, not left blank', await until(`/No such person: %/.test(document.getElementById('timeline-head').textContent)`, 'the report'), await ev(`document.getElementById('timeline-head').textContent`));
  await goto('#/timeline/constructor');
  check('an id that every object inherits is nobody', /No such person/.test(await ev(`document.getElementById('timeline-head').textContent`)));
  await goto('#/timeline/smith-bob');
  await goto('#/timeline');
  check('leaving a person\'s timeline address closes their panel and clears the row', (await ev(`document.getElementById('panel').hidden && !document.querySelector('.span-row.selected') && !document.querySelector('.span-row.dim')`)) === true);

  await goto('#/tree');
  await ev(`location.hash = '#focus'`);
  await settle();
  check('"#focus" with nobody named is the whole tree', (await ev(`document.getElementById('focus-bar').hidden && document.querySelector('#modes a[aria-current="page"]').dataset.mode === 'all' && document.querySelectorAll('.node').length > 5 && !document.querySelector('.node.focus')`)) === true);

  await goto('#/tree');
  await zoomOut();
  await goto('#/tree/smith-john');
  check('a person selected from far out is centred in the part of the tree the panel leaves', (await ev(offCentre)) < 2, await ev(offCentre));

  await goto('#/tree');
  await zoomOut();
  const [jx, jy] = await centre('smith-john');
  await mouse('mousePressed', jx, jy, { button: 'left', buttons: 1, clickCount: 1 });
  await mouse('mouseReleased', jx, jy, { button: 'left', clickCount: 1 });
  check('a click from far out opens the panel at once', (await ev(`!document.getElementById('panel').hidden`)) === true);
  await sleep(700);
  await settle();
  const late = await ev(`(() => { const r = document.querySelector('.node.selected rect'); return r ? r.getBoundingClientRect().height : 0; })()`);
  check('then, once a double-click can no longer come, it zooms in on the person and centres them', Math.abs(late - 64) < 1 && (await ev(offCentre)) < 2, late + ' / ' + (await ev(offCentre)));

  await goto('#/tree');
  await zoomOut();
  const [tx0, ty0] = await centre('smith-tom');
  for (const n of [1, 2]) {
    await mouse('mousePressed', tx0, ty0, { button: 'left', buttons: 1, clickCount: n });
    await mouse('mouseReleased', tx0, ty0, { button: 'left', clickCount: n });
  }
  check('double-clicking a person while zoomed out opens their line', await until(`location.hash === '#focus/smith-tom' && document.querySelectorAll('.node.focus').length === 1`, 'the focused tree'), await ev('location.hash'));

  await goto('#/tree');
  const corner = await ev(`(() => { const r = document.getElementById('tree').getBoundingClientRect(); return [r.left + 8, r.top + 8]; })()`);
  const rest = await tf();
  await mouse('mousePressed', corner[0], corner[1], { button: 'right', buttons: 2, clickCount: 1 });
  await mouse('mouseMoved', corner[0] + 120, corner[1] + 80, { buttons: 2 });
  await mouse('mouseReleased', corner[0] + 120, corner[1] + 80, { button: 'right', clickCount: 1 });
  await settle();
  check('a right-button drag does not pan the tree', (await tf()) === rest, rest + ' -> ' + (await tf()));
  await mouse('mousePressed', corner[0], corner[1], { button: 'left', buttons: 1, clickCount: 1 });
  // the button was released outside the window, so the pointerup never came
  await ev(`window.dispatchEvent(new PointerEvent('pointermove', { pointerId: 1, pointerType: 'mouse', isPrimary: true, buttons: 0, clientX: ${corner[0] + 150}, clientY: ${corner[1] + 90} }))`);
  await settle();
  const afterLost = await tf();
  await mouse('mouseReleased', corner[0], corner[1], { button: 'left', clickCount: 1 });
  check('a mouse move with no button held ends a drag whose release was lost', afterLost === rest, rest + ' -> ' + afterLost);

  await goto('#/tree/ellsworth-maude');
  await until(`!!document.querySelector('#panel .bio a')`, 'the bio');
  check('links in a bio lead where they do on the person page', /\/p\/smith-bob\/$/.test(await ev(`document.querySelector('#panel .bio a').href`)), await ev(`document.querySelector('#panel .bio a').href`));
  await click('#panel .close');
  await settle();

  // ---- what a third-party review of the above found
  const rectCentre = (sel) => ev(`(() => { const r = document.querySelector(${JSON.stringify(sel)}).getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()`);
  const realClick = async (sel) => {
    const [x, y] = await rectCentre(sel);
    await mouse('mousePressed', x, y, { button: 'left', buttons: 1, clickCount: 1 });
    await mouse('mouseReleased', x, y, { button: 'left', clickCount: 1 });
  };

  await goto('#/focus/constructor');
  await settle();
  const afterInherited = await ev(`document.querySelectorAll('.node').length`);
  await goto('#/tree');
  check('an inherited property name in a focus address is nobody, and the tree still draws', afterInherited > 0 && (await ev(`document.querySelectorAll('.node').length`)) > 5, afterInherited);

  await goto('#/tree');
  await zoomOut();
  const [fx, fy] = await centre('smith-john');
  await mouse('mousePressed', fx, fy, { button: 'left', buttons: 1, clickCount: 1 });
  await mouse('mouseReleased', fx, fy, { button: 'left', clickCount: 1 });
  await key('0');
  const fitted = await tf();
  await sleep(700);
  check('a zoom waiting out the double-click time is dropped when the view is moved by something else', (await tf()) === fitted, fitted + ' -> ' + (await tf()));
  await click('#panel .close');
  await settle();

  await goto('#/tree');
  await ev(`document.querySelector('.node[data-id="smith-bob"]').focus()`);
  await key('Enter');
  await until(`document.querySelector('#panel h2') && document.querySelector('#panel h2').textContent === 'Bob Smith'`, 'the panel');
  await goto('#/tree');
  await realClick('.node[data-id="smith-john"]');
  await until(`document.querySelector('#panel h2') && document.querySelector('#panel h2').textContent === 'John Smith'`, 'the panel');
  await realClick('#panel .close');
  await settle();
  check('closing a panel that was not opened from the keyboard does not send focus to an earlier person', (await ev(`document.activeElement.getAttribute('data-id') !== 'smith-bob'`)) === true, await ev(`document.activeElement.outerHTML.slice(0, 80)`));

  await goto('#/tree');
  let hidden = null;
  for (let i = 0; i < 8 && hidden === null; i++) { // zoom in until a person is drawn past the edge
    await ev(`document.getElementById('tree').dispatchEvent(new WheelEvent('wheel', { deltaY: -200, clientX: 300, clientY: 300, bubbles: true, cancelable: true }))`);
    await settle();
    hidden = await ev(`(() => { const t = document.getElementById('tree').getBoundingClientRect(); const n = [...document.querySelectorAll('.node')].find((g) => { const r = g.getBoundingClientRect(); return r.right < t.left || r.left > t.right || r.bottom < t.top || r.top > t.bottom; }); if (!n) return null; n.focus(); return n.getAttribute('data-id'); })()`);
  }
  await settle();
  check('tabbing to a person off the edge brings them into view', hidden !== null && (await ev(`(() => { const t = document.getElementById('tree').getBoundingClientRect(); const r = document.querySelector('.node[data-id="${hidden}"]').getBoundingClientRect(); return r.left >= t.left && r.right <= t.right && r.top >= t.top && r.bottom <= t.bottom; })()`)) === true, hidden);
  await goto('#/tree');

  await goto('#/timeline/smith-bob');
  await goto('#/timeline/constructor');
  check('a timeline address that names nobody closes the panel and clears the row', (await ev(`document.getElementById('panel').hidden && !document.querySelector('.span-row.selected')`)) === true);
  await goto('#/timeline');
  await ev(`(() => { const s = document.getElementById('search'); s.focus(); s.value = 'smith bob'; s.dispatchEvent(new Event('input')); })()`);
  await realClick('#results [role="option"]');
  await until(`document.querySelector('#panel h2')`, 'the panel');
  check('picking someone from the search with the mouse does not move focus into the panel', (await ev(`document.activeElement.tagName !== 'H2'`)) === true, await ev(`document.activeElement.outerHTML.slice(0, 80)`));
  await goto('#/tree');

  // ---- keyboard and screen readers (#43)
  await goto('#/tree');
  check('the tree is a group of buttons, not one image', (await ev(`(() => { const t = document.getElementById('tree'); const n = [...document.querySelectorAll('.node')]; return t.getAttribute('role') !== 'img' && n.length > 5 && n.every((g) => g.getAttribute('tabindex') === '0' && g.getAttribute('role') === 'button' && /\\S/.test(g.getAttribute('aria-label') || '')); })()`)) === true);
  await ev(`document.querySelector('.node[data-id="smith-bob"]').focus()`);
  await key('Enter');
  await until(`document.querySelector('#panel h2') && document.querySelector('#panel h2').textContent === 'Bob Smith'`, 'the panel');
  check('Enter on a person opens their panel and moves focus to its heading', (await ev(`!document.getElementById('panel').hidden && document.activeElement === document.querySelector('#panel h2')`)) === true, await ev(`document.activeElement.outerHTML.slice(0, 80)`));
  await key('Escape');
  check('Escape closes the panel and puts focus back on the person', (await ev(`document.getElementById('panel').hidden && document.activeElement.getAttribute('data-id') === 'smith-bob'`)) === true, await ev(`document.activeElement.outerHTML.slice(0, 80)`));
  await ev(`document.querySelector('.node[data-id="smith-john"]').focus()`);
  await key(' ');
  check('Space on a person selects them too', (await until(`!!document.querySelector('.node.selected[data-id="smith-john"]')`, 'selection')) === true);
  await click('#panel .close');
  await settle();
  await ev(`document.getElementById('tree').focus()`);
  const pan0 = await tf();
  await key('ArrowLeft');
  const pan1 = await tf();
  await key('ArrowUp');
  check('arrow keys pan the tree when it has focus', pan1 !== pan0 && (await tf()) !== pan1, [pan0, pan1].join(' -> '));

  await ev(`(() => { const s = document.getElementById('search'); s.focus(); s.value = 'smith bob'; s.dispatchEvent(new Event('input')); })()`);
  check('search matches every word, in any order', /Bob Smith/.test(await ev(`document.getElementById('results').textContent`)), await ev(`document.getElementById('results').textContent`));
  check('search is a combobox over a listbox of options', (await ev(`(() => { const s = document.getElementById('search'); const r = document.getElementById('results'); const o = [...r.children]; return s.getAttribute('role') === 'combobox' && s.getAttribute('aria-expanded') === 'true' && s.getAttribute('aria-controls') === 'results' && r.getAttribute('role') === 'listbox' && o.length >= 1 && o.every((li) => li.getAttribute('role') === 'option' && !!li.id); })()`)) === true);
  await key('ArrowDown');
  check('the arrow keys move through the results', (await ev(`(() => { const s = document.getElementById('search'); const first = document.querySelector('#results [role="option"]'); return s.getAttribute('aria-activedescendant') === first.id && first.getAttribute('aria-selected') === 'true' && document.activeElement === s; })()`)) === true);
  await key('Enter');
  await until(`document.querySelector('#panel h2') && document.querySelector('#panel h2').textContent === 'Bob Smith'`, 'the panel');
  check('Enter opens the chosen person and moves focus to the panel heading', (await ev(`location.hash === '#smith-bob' && document.getElementById('results').hidden && document.getElementById('search').getAttribute('aria-expanded') === 'false' && document.activeElement === document.querySelector('#panel h2')`)) === true, await ev(`location.hash + ' ' + document.activeElement.outerHTML.slice(0, 60)`));
  await key('Escape');
  check('closing the panel returns focus to the search', (await ev(`document.getElementById('panel').hidden && document.activeElement === document.getElementById('search')`)) === true);
  await ev(`(() => { const s = document.getElementById('search'); s.value = 'smith'; s.dispatchEvent(new Event('input')); })()`);
  await goto('#/tree/smith-john');
  await ev(`document.getElementById('search').focus()`);
  await key('Escape');
  check('Escape in the search closes the results and nothing else', (await ev(`document.getElementById('results').hidden && !document.getElementById('panel').hidden`)) === true);
  await ev(`(() => { const s = document.getElementById('search'); s.value = 'smith'; s.dispatchEvent(new Event('input')); })()`);
  await ev(`document.getElementById('tree').focus()`);
  check('leaving the search closes the results', (await ev(`document.getElementById('results').hidden`)) === true);
  await click('#panel .close');
  await settle();

  await goto('#/timeline/smith-bob');
  await click('#tl-zoom-in'); await click('#tl-zoom-in'); await click('#tl-zoom-in');
  await until(`!!document.querySelector('#panel .pill')`, 'the panel');
  const t0 = await readout();
  await ev(`document.querySelector('#panel .pill').focus()`);
  await key('ArrowLeft');
  check('arrow keys in the panel are left to the panel', (await readout()) === t0, t0 + ' -> ' + (await readout()));
  await ev(`document.activeElement.blur()`);
  await key('ArrowLeft');
  check('arrow keys with nothing focused still move the timeline', (await readout()) !== t0);
  check('the Fit button names the key that really fits', /\(0\)/.test(await ev(`document.getElementById('tl-fit').title`)), await ev(`document.getElementById('tl-fit').title`));
  const zoomedIn = await yearsInView();
  await key('0');
  check('the 0 key fits the timeline', (await yearsInView()) > zoomedIn);

  // ---- contrast: box outlines stand out from the box by 3:1 in both themes
  const outlineContrast = `(() => { const rgb = (css) => { const c = document.createElement('canvas').getContext('2d', { willReadFrequently: true }); c.fillStyle = '#000'; c.fillStyle = css; c.fillRect(0, 0, 1, 1); return [...c.getImageData(0, 0, 1, 1).data].slice(0, 3); }; const lum = (css) => { const m = rgb(css).map((v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }); return 0.2126 * m[0] + 0.7152 * m[1] + 0.0722 * m[2]; }; const cs = getComputedStyle(document.querySelector('.node:not(.selected):not(.dim) rect')); const a = lum(cs.stroke), b = lum(cs.fill); return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05); })()`;
  await goto('#/tree');
  await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: 5, y: 5 });
  const lightRatio = await ev(outlineContrast);
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'dark' }] });
  await settle();
  const darkRatio = await ev(outlineContrast);
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  check('box outlines have 3:1 contrast with the box, light and dark', lightRatio >= 3 && darkRatio >= 3, lightRatio.toFixed(2) + ' / ' + darkRatio.toFixed(2));

  check('no script errors', errors.length === 0, errors.join(' | '));

  // ---- full person page (static, no JS)
  await send('Emulation.setDeviceMetricsOverride', { width: 390, height: 800, deviceScaleFactor: 1, mobile: false });
  await navigate(base + '/p/smith-bob/');
  check('person page has the name and avatar', (await ev(`document.querySelector('.hero h1')?.textContent`)) === 'Bob Smith' && (await ev(`document.querySelector('.hero .avatar')?.textContent`)) === 'BS');
  check('person page lists life events', (await ev(`document.querySelectorAll('.events li').length`)) >= 2);
  check('person page has no horizontal overflow at 390px', (await ev(`document.documentElement.scrollWidth <= window.innerWidth`)) === true);
  await send('Emulation.clearDeviceMetricsOverride');
  check('relative chips link to their pages', (await ev(`[...document.querySelectorAll('.chip')].every((a) => /^\\.\\.\\/[a-z0-9-]+\\/$/.test(a.getAttribute('href')))`)) === true);
  check('the person page leads with a sentence', /^Born /.test(await ev("document.querySelector('.summary').textContent")));
  check('person page has no horizontal overflow at 1280px', (await ev(`document.documentElement.scrollWidth <= window.innerWidth`)) === true);
  const nodeHref = await ev(`(() => { const a = document.querySelector('.family a.chip'); return a ? a.getAttribute('href') : null; })()`);
  check('a family chip links to a relative page', /^\.\.\/[a-z0-9-]+\/$/.test(nodeHref || ''), nodeHref);
  await navigate(base + '/p/' + (nodeHref || '../smith-bob/').replace(/^\.\.\//, ''));
  check('the relative page opens with its own name', (await ev(`document.querySelector('.hero h1')?.textContent`)) !== 'Bob Smith' && !!(await ev(`document.querySelector('.hero h1')?.textContent`)));

  await navigate(base + '/index.html#/tree/smith-bob');
  check('an old index.html viewer link ends on the tree page', /\/tree\/#smith-bob$/.test(await ev('location.href')), await ev('location.href'));
  for (const [old, now] of [['/tree.html#/timeline/smith-bob', /\/timeline\/#smith-bob$/], ['/tree.html#/focus/smith-bob', /\/tree\/#focus\/smith-bob$/], ['/tree.html#/tree', /\/tree\/$/], ['/tree.html', /\/tree\/$/]]) {
    await navigate(base + old);
    check('the old address ' + old + ' is forwarded', now.test(await ev('location.href')), await ev('location.href'));
  }

  await navigate(base + '/people/index.html?q=' + encodeURIComponent('bob <b>"'));
  check('the people index filters by ?q= as plain text', (await ev(`(() => { const shown = [...document.querySelectorAll('[data-person]')].filter((li) => !li.hidden); return shown.length >= 0 && !document.querySelector('b:not([class])') && document.querySelector('.site-search input').value === 'bob <b>"'; })()`)) === true);
  await navigate(base + '/people/index.html?q=bob');
  check('filtering leaves only matching people and hides empty groups', (await ev(`(() => { const shown = [...document.querySelectorAll('[data-person]')].filter((li) => !li.hidden); return shown.length >= 1 && shown.every((li) => /bob/i.test(li.dataset.text)) && [...document.querySelectorAll('[data-group]')].every((g) => g.hidden === !g.querySelector('[data-person]:not([hidden])')); })()`)) === true);

  await navigate(base + '/p/smith-bob/');
  check('a person page says nothing about kinship until the visitor says who they are', (await ev(`document.querySelector('.kin').textContent`)) === '' && (await ev(`document.querySelector('.kin').hidden`)) === true);
  await click('#set-me');
  check('"This is me" is remembered and the line turns to "This is you"', (await ev(`localStorage.getItem('cronicl.me')`)) === 'smith-bob' && (await ev(`document.querySelector('.kin').textContent`)) === 'This is you');
  await navigate(base + '/tree/');
  check('the tree page still opens on everyone, and Home goes to me', (await ev('location.hash')) === '' && (await click('#tree-controls [data-act="home"]'), await settle(), await ev('location.hash')) === '#focus/smith-bob', await ev('location.hash'));
  await ev(`document.querySelector('.node:not(.focus)').dispatchEvent(new MouseEvent('click', { bubbles: true }))`); await settle();
  check('the panel carries a kinship line', /^Your /.test(await ev(`(document.querySelector('#panel .kin') || {}).textContent || ''`)), await ev(`(document.querySelector('#panel .kin') || {}).textContent`));
  await ev(`localStorage.removeItem('cronicl.me')`);

  await navigate(base + '/relate/index.html?a=smith-amy&b=smith-john');
  check('the relate page answers for the two people in the link', /grandfather\.$/.test(await ev(`document.getElementById('relate-answer').textContent`)), await ev(`document.getElementById('relate-answer').textContent`));

  // ---- look
  await navigate(base + '/p/smith-bob/');
  const look = await ev(`(() => { const css = getComputedStyle(document.documentElement); const h1 = getComputedStyle(document.querySelector('.hero h1')).fontFamily; return { bg: css.getPropertyValue('--bg').trim(), text: css.getPropertyValue('--text').trim(), h1, body: getComputedStyle(document.body).fontFamily, column: document.querySelector('main.person').getBoundingClientRect().width, overflow: document.documentElement.scrollWidth > window.innerWidth }; })()`);
  check('warm neutral tokens are in place', look.bg === '#faf8f5' && look.text === '#211e1a', JSON.stringify(look));
  check('names are set in the serif stack and the interface in the system stack', /Palatino|Iowan|Georgia/.test(look.h1) && /system-ui/.test(look.body), JSON.stringify(look));
  check('the person page is one column no wider than 60rem and never scrolls sideways', look.column <= 60 * 16 + 1 && !look.overflow, JSON.stringify(look));
  await ev(`(() => { const a = document.createElement('article'); a.className = 'bio'; a.textContent = 'https://example.org/' + 'a'.repeat(200); document.querySelector('.hero').after(a); })()`);
  check('a long unbroken URL in a biography wraps', (await ev(`document.documentElement.scrollWidth <= window.innerWidth && document.querySelector('.bio').getBoundingClientRect().width <= 46 * 16 + 1`)) === true);
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'dark' }] });
  check('dark tokens are in place', (await ev(`getComputedStyle(document.documentElement).getPropertyValue('--bg').trim()`)) === '#171614');
  await shot('person-page-dark');
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  await shot('person-page-light');

  await navigate(base + '/tree/#smith-bob');
  check('the panel fills in', await until(`!!document.querySelector('#panel .summary')`, 'the panel'));
  check('the panel shows the life summary and no separate places line', (await ev(`(() => { const s = document.querySelector('#panel .summary'); return !!s && /^Born /.test(s.textContent) && !document.querySelector('#panel .places'); })()`)) === true);

  await navigate(base + '/p/ellsworth-maude/');
  check('the page hero shows the portrait in the avatar box', (await ev(`(() => { const i = document.querySelector('.hero img.avatar'); const b = i && i.getBoundingClientRect(); return !!i && i.naturalWidth > 0 && b.width === 112 && b.height === 112; })()`)) === true);
  await navigate(base + '/tree/#ellsworth-maude');
  // the panel's details arrive by fetch after the page has loaded: wait for them rather than for a fixed time
  check('the panel and the tree node show the portrait', await until(`!!document.querySelector('#panel img.avatar') && !!document.querySelector('.node[data-id="ellsworth-maude"] image') && !document.querySelector('.node[data-id="smith-bob"] image')`, 'the portraits'));
  await ev(`window.__imgs = null; Promise.all([...document.querySelectorAll('#panel img.avatar'), ...document.querySelectorAll('.node image')].map((el) => new Promise((res) => { const i = new Image(); i.onload = () => res(true); i.onerror = () => res(false); i.src = el.href ? el.href.baseVal : el.src; }))).then((r) => { window.__imgs = r; })`);
  await settle();
  check('the portraits in the panel and on the tree load from the tree page', (await ev(`window.__imgs && window.__imgs.length >= 2 && window.__imgs.every(Boolean)`)) === true, await ev(`JSON.stringify(window.__imgs)`));

  await goto('#/timeline/ellsworth-maude');
  check('a dated fact is a tick on its own lifespan bar', (await ev(`(() => { const m = document.querySelector('.span-row[data-id="ellsworth-maude"] .mark.fact title'); return !!m && /worked as Teacher/.test(m.textContent) && document.querySelectorAll('.span-row[data-id="ellsworth-maude"] .mark.fact').length === 1; })()`)) === true);
  check('the panel lists the person\'s own events', /worked as Teacher/.test(await ev(`document.getElementById('panel').textContent`)));

  // ---- opening on the timeline, then the whole tree
  await navigate('about:blank');
  await navigate(base + '/timeline/');
  await goto('#/tree');
  const afterTimeline = await ev(`document.querySelector('#tree > g').getAttribute('transform')`);
  await navigate('about:blank');
  await navigate(base + '/tree/');
  const direct = await ev(`document.querySelector('#tree > g').getAttribute('transform')`);
  check('the tree opens the same after the timeline as when opened directly', afterTimeline === direct, afterTimeline + ' vs ' + direct);

  // ---- a long date stays on one line in the person page's timeline, and the dates line up
  await navigate(base + '/p/long-date/');
  const whens = await ev(`(() => { const list = [...document.querySelectorAll('.events .when')]; const line = parseFloat(getComputedStyle(list[0]).lineHeight) || 24; return { count: list.length, wrapped: list.filter((w) => w.getBoundingClientRect().height > line * 1.5).length, lefts: [...new Set(document.querySelectorAll('.events .what') && [...document.querySelectorAll('.events .what')].map((w) => Math.round(w.getBoundingClientRect().left)))].length }; })()`);
  check('long dates do not wrap and the event text lines up', whens.count >= 2 && whens.wrapped === 0 && whens.lefts === 1, JSON.stringify(whens));

  // ---- the surname pills on the home page wrap as whole pills, never split or overlapping
  await navigate(base + '/index.html');
  const pills = await ev(`(() => { const box = document.querySelector('.surnames .surname-pills'); if (!box) return null; const list = [...box.querySelectorAll('a.pill')]; const rects = list.map((a) => a.getBoundingClientRect()); let overlap = 0; for (let i = 0; i < rects.length; i++) for (let j = i + 1; j < rects.length; j++) { const a = rects[i], b = rects[j]; if (a.left < b.right - 0.5 && b.left < a.right - 0.5 && a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5) overlap++; } return { display: getComputedStyle(box).display, count: list.length, split: list.filter((a) => a.getClientRects().length !== 1).length, overlap }; })()`);
  check('the surname pills are laid out as whole, separate pills', pills && pills.display === 'flex' && pills.count >= 1 && pills.split === 0 && pills.overlap === 0, JSON.stringify(pills));

  // ---- site pages lay out as one column
  const barShape = [];
  for (const path of ['/index.html', '/people/index.html', '/tree/', '/timeline/', '/p/smith-bob/', '/relate/index.html']) {
    await navigate(base + path);
    barShape.push(await ev(`JSON.stringify(['.site-bar', '.site-title', '.site-bar nav', '.site-search'].map((q) => { const r = document.querySelector(q).getBoundingClientRect(); return [q, Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)]; }))`));
  }
  check('the top bar is the same on every page', new Set(barShape).size === 1, barShape.join('\n'));
  for (const path of ['/index.html', '/people/index.html', '/places/index.html', '/relate/index.html']) {
    await navigate(base + path);
    const col = await ev(`(() => { const m = document.querySelector('main'); const kids = [...m.children].filter((c) => !c.hidden && c.getBoundingClientRect().height > 0); const tops = kids.map((c) => c.getBoundingClientRect().top); const input = document.querySelector('main input[type="search"]'); return { stacked: tops.every((t, i) => i === 0 || t >= tops[i - 1]) && new Set(kids.map((c) => Math.round(c.getBoundingClientRect().left))).size === 1, inputH: input ? input.getBoundingClientRect().height : 0 }; })()`);
    const align = await ev(`(() => { const t = document.querySelector('.site-title').getBoundingClientRect().left; const c = document.querySelector('main').firstElementChild.getBoundingClientRect().left; const nav = document.querySelector('.site-bar nav').getBoundingClientRect().left; return { t, c, nav }; })()`);
    check('the header lines up with the page content on ' + path, Math.abs(align.t - align.c) < 2 && align.nav < 700, JSON.stringify(align));
    check('the ' + path + ' page is one stacked column with a normal search box', col.stacked && col.inputH < 60, JSON.stringify(col));
  }

  // ---- phone
  await send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await navigate(base + '/tree/#ellsworth-maude');
  const phone = await ev(`(() => { const p = document.getElementById('panel').getBoundingClientRect(); const h = document.querySelector('#panel h2').getBoundingClientRect(); const s = document.getElementById('search').getBoundingClientRect(); return { panelW: p.width, panelBottom: p.bottom, panelH: p.height, titleW: h.width, searchRight: s.right, pageW: document.documentElement.scrollWidth }; })()`);
  check('phone: the panel is a full-width bottom sheet', phone.panelW === 390 && Math.round(phone.panelBottom) === 844 && phone.panelH <= 844 * 0.6 + 1, JSON.stringify(phone));
  check('phone: the panel title has room to read', phone.titleW >= 200, JSON.stringify(phone));
  check('phone: nothing is wider than the screen', phone.searchRight <= 390 && phone.pageW <= 390, JSON.stringify(phone));
  check('phone: the selected person is above the bottom sheet', (await ev(`(() => { const n = document.querySelector('.node.selected rect').getBoundingClientRect(); const p = document.getElementById('panel').getBoundingClientRect(); return n.bottom <= p.top && n.top >= 0; })()`)) === true);
  await ev(`document.querySelector('#panel h2').textContent = 'W'.repeat(40)`);
  check('phone: a long unbroken name wraps inside the sheet', (await ev(`document.documentElement.scrollWidth <= 390 && document.getElementById('panel').scrollWidth <= 390`)) === true);
  await shot('phone-panel');
  await send('Emulation.setDeviceMetricsOverride', { width: 1400, height: 820, deviceScaleFactor: 1, mobile: false });

  ws.close();
}

try { await main(); } catch (e) { console.log('FAIL  harness error -> ' + e.stack); failures++; }
proc.kill();
process.exit(failures ? 1 : 0);
