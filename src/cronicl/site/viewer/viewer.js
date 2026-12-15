(function (root) {
  'use strict';

  var CELL = 256;

  // ------------------------------------------------------------------ pure helpers

  function boundsOf(points) {
    var minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    points.forEach(function (p) {
      if (p[0] < minX) minX = p[0];
      if (p[0] > maxX) maxX = p[0];
      if (p[1] < minY) minY = p[1];
      if (p[1] > maxY) maxY = p[1];
    });
    return { x: minX, y: minY, w: maxX - minX, h: maxY - minY };
  }

  function buildGrid(items, cell) {
    var cells = new Map();
    items.forEach(function (item) {
      var x0 = Math.floor(item.x / cell), x1 = Math.floor((item.x + item.w) / cell);
      var y0 = Math.floor(item.y / cell), y1 = Math.floor((item.y + item.h) / cell);
      for (var cx = x0; cx <= x1; cx++) {
        for (var cy = y0; cy <= y1; cy++) {
          var key = cx + ',' + cy;
          if (!cells.has(key)) cells.set(key, []);
          cells.get(key).push(item.id);
        }
      }
    });
    return { cell: cell, cells: cells };
  }

  function queryGrid(grid, view) {
    var ids = new Set();
    var x0 = Math.floor(view.x / grid.cell), x1 = Math.floor((view.x + view.w) / grid.cell);
    var y0 = Math.floor(view.y / grid.cell), y1 = Math.floor((view.y + view.h) / grid.cell);
    for (var cx = x0; cx <= x1; cx++) {
      for (var cy = y0; cy <= y1; cy++) {
        var list = grid.cells.get(cx + ',' + cy);
        if (list) list.forEach(function (id) { ids.add(id); });
      }
    }
    return ids;
  }

  function ellipsize(text, maxWidth, measure) {
    var s = text;
    while (s.length > 1 && measure(s + '…') > maxWidth) s = s.slice(0, -1);
    return s.replace(/\s+$/, '') + '…';
  }

  // Break a name into at most maxLines lines that fit maxWidth; end with an ellipsis if it cannot.
  function wrapName(text, maxWidth, measure, maxLines) {
    maxLines = maxLines || 2;
    var words = String(text).split(/\s+/).filter(Boolean);
    if (!words.length) return { lines: [''], truncated: false };
    var lines = [];
    var current = '';
    words.forEach(function (word) {
      var candidate = current ? current + ' ' + word : word;
      if (current && measure(candidate) > maxWidth) {
        lines.push(current);
        current = word;
      } else {
        current = candidate;
      }
    });
    lines.push(current);
    var truncated = false;
    if (lines.length > maxLines) {
      truncated = true;
      var kept = lines.slice(0, maxLines);
      kept[maxLines - 1] = kept[maxLines - 1] + ' ' + lines.slice(maxLines).join(' ');
      lines = kept;
    }
    lines = lines.map(function (line, i) {
      if (truncated && i === lines.length - 1) return ellipsize(line, maxWidth, measure);
      if (measure(line) > maxWidth) {
        truncated = true;
        return ellipsize(line, maxWidth, measure);
      }
      return line;
    });
    return { lines: lines, truncated: truncated };
  }

  // An address typed or pasted by hand can hold a broken escape ("%E0%A4%A"): keep it as written, so it simply
  // names nobody, instead of throwing.
  function decodePart(part) {
    try { return decodeURIComponent(part); } catch (e) { return part; }
  }

  // The in-page address of each page's view. The tree page: nothing is everyone, `#<id>` selects a person and
  // `#focus/<id>` shows one person's line (`#focus` alone is everyone). The timeline page: `#<id>` is that
  // person's row. Old single-page forms (`#/tree/<id>`, `#/focus/<id>`, `#/timeline/<id>`) still parse.
  function parseRoute(hash, page) {
    var parts = String(hash || '').replace(/^#\/?/, '').split('/').filter(Boolean).map(decodePart);
    var bare = page === 'timeline' ? 'timeline' : 'tree';
    if (!parts.length) return { view: bare, id: null };
    if (parts[0] === 'focus' && !parts[1]) return { view: 'tree', id: null };
    if (parts[0] === 'tree' || parts[0] === 'timeline' || parts[0] === 'focus') {
      return { view: parts[0], id: parts[1] || null };
    }
    return { view: bare, id: parts[0] };
  }

  function routeHash(view, id) {
    if (view === 'focus') return '#focus' + (id ? '/' + encodeURIComponent(id) : '');
    return '#' + (id ? encodeURIComponent(id) : '');
  }

  // The address of a view, from any page; `root` is the path back to the site root ("", "../", "../../").
  function pageUrl(root, view, id) {
    var page = view === 'timeline' ? 'timeline/' : 'tree/';
    return root + page + (id || view === 'focus' ? routeHash(view, id) : '');
  }

  function yearPosition(ev) {
    if (ev.month) return ev.year + (ev.month - 1) / 12 + ((ev.day || 1) - 1) / 372;
    return ev.year + 0.5;
  }

  // What to light up for `id`, each part tagged with its relationship to them: parent, partner, child or sibling.
  // Returns Maps: people (id -> role, never `id` itself), edges (layout edge index -> role) and unions (id -> role).
  function relatedFor(layout, id) {
    var people = new Map(), edges = new Map(), unions = new Map();
    var members = {};
    (layout.unions || []).forEach(function (u) { members[u.id] = u.members || []; });
    var own = new Set();
    var birth = null;
    layout.edges.forEach(function (e) {
      if (e.kind === 'spouse' && e.from === id) own.add(e.to);
      if (e.kind === 'child' && e.to === id) birth = e.from;
    });
    (layout.unions || []).forEach(function (u) {
      if ((u.members || []).length === 1 && u.members[0] === id) own.add(u.id); // a lone parent has no spouse edge
    });
    function put(map, key, role) { if (!map.has(key)) map.set(key, role); }
    var parents = new Set();
    if (birth) {
      unions.set(birth, 'parent');
      (members[birth] || []).forEach(function (p) {
        if (p !== id) { put(people, p, 'parent'); parents.add(p); }
      });
    }
    // the unions that give this person half-siblings: other unions of their parents
    var halfUnions = new Set();
    Object.keys(members).forEach(function (uid) {
      if (uid !== birth && !own.has(uid) && members[uid].some(function (m) { return parents.has(m); })) halfUnions.add(uid);
    });
    own.forEach(function (uid) {
      put(unions, uid, 'partner');
      (members[uid] || []).forEach(function (m) { if (m !== id) put(people, m, 'partner'); });
    });
    layout.edges.forEach(function (e, i) {
      if (e.kind === 'spouse') {
        if (e.to === birth) put(edges, i, 'parent');
        else if (own.has(e.to)) put(edges, i, 'partner');
      } else if (e.kind === 'child') {
        if (e.from === birth) {
          if (e.to === id) put(edges, i, 'parent');
          else { put(edges, i, 'sibling'); put(people, e.to, 'sibling'); }
        } else if (own.has(e.from)) {
          put(edges, i, 'child');
          put(people, e.to, 'child');
        } else if (halfUnions.has(e.from) && e.to !== id) {
          put(edges, i, 'sibling');
          put(people, e.to, 'sibling');
        }
      }
    });
    people.delete(id);
    return { people: people, edges: edges, unions: unions };
  }

  var LEGEND = [
    { role: 'parent', label: 'Parents' },
    { role: 'partner', label: 'Partners' },
    { role: 'child', label: 'Children' },
    { role: 'sibling', label: 'Siblings' }
  ];

  // The legend rows for a highlight: only roles that actually occur, with how many people have them.
  function legendFor(related) {
    if (!related) return [];
    var counts = {};
    related.people.forEach(function (role) { counts[role] = (counts[role] || 0) + 1; });
    return LEGEND.filter(function (row) { return counts[row.role]; }).map(function (row) {
      return { role: row.role, label: row.label, count: counts[row.role] };
    });
  }

  // Everyone on the selected person's own line, numbered by generation: ancestors negative, descendants positive.
  // Partners of the person and of their descendants are listed with the generation of the person they married.
  // Returns people (id -> {d, partner}, never `id` itself), edges (layout edge index -> d), unions (id -> d)
  // and the deepest generation up and down, which the colour ramp is spread over.
  function lineageFor(layout, id) {
    var members = {}, birthOf = {}, kidsOf = {}, ownOf = {};
    (layout.unions || []).forEach(function (u) { members[u.id] = u.members || []; });
    layout.edges.forEach(function (e) {
      if (e.kind === 'child') {
        birthOf[e.to] = e.from;
        (kidsOf[e.from] = kidsOf[e.from] || []).push(e.to);
      } else if (e.kind === 'spouse') {
        (ownOf[e.from] = ownOf[e.from] || []).push(e.to);
      }
    });
    (layout.unions || []).forEach(function (u) {
      if ((u.members || []).length === 1) (ownOf[u.members[0]] = ownOf[u.members[0]] || []).push(u.id);
    });
    var gen = new Map([[id, 0]]);
    var partners = new Map();
    var queue = [id];
    while (queue.length) {
      var child = queue.shift();
      var birth = birthOf[child];
      if (!birth) continue;
      (members[birth] || []).forEach(function (m) {
        if (!gen.has(m)) { gen.set(m, gen.get(child) - 1); queue.push(m); }
      });
    }
    var descendants = new Set([id]);
    var ownLineal = new Set();
    queue = [id];
    while (queue.length) {
      var x = queue.shift();
      (ownOf[x] || []).forEach(function (u) {
        ownLineal.add(u);
        (members[u] || []).forEach(function (m) {
          if (m !== x && !gen.has(m) && !partners.has(m)) partners.set(m, gen.get(x));
        });
        (kidsOf[u] || []).forEach(function (c) {
          if (!gen.has(c)) { gen.set(c, gen.get(x) + 1); descendants.add(c); queue.push(c); }
        });
      });
    }
    var unions = new Map();
    ownLineal.forEach(function (u) {
      var owner = (members[u] || []).filter(function (m) { return descendants.has(m); })[0];
      if (owner !== undefined) unions.set(u, gen.get(owner));
    });
    gen.forEach(function (d, person) {
      var u = birthOf[person];
      if (u && !unions.has(u)) unions.set(u, d - 1);
    });
    var edges = new Map();
    layout.edges.forEach(function (e, i) {
      if (e.kind === 'spouse' && unions.has(e.to)) {
        if (gen.has(e.from)) edges.set(i, gen.get(e.from));
        else if (partners.has(e.from)) edges.set(i, partners.get(e.from));
      } else if (e.kind === 'child' && unions.has(e.from) && gen.has(e.to)) {
        edges.set(i, gen.get(e.to));
      }
    });
    var people = new Map();
    var up = 0, down = 0;
    gen.forEach(function (d, person) {
      if (person === id) return;
      people.set(person, { d: d, partner: false });
      if (d < 0) up = Math.max(up, -d);
      else down = Math.max(down, d);
    });
    partners.forEach(function (d, person) { people.set(person, { d: d, partner: true }); });
    return { people: people, edges: edges, unions: unions, up: up, down: down };
  }

  // Where a generation sits on the ramp. Each side is stretched over its own depth, so the oldest ancestor is
  // always the full "old" colour and the youngest descendant the full "new" one, however many generations exist.
  function lineageShade(d, up, down) {
    if (d < 0) return { side: 'old', pct: Math.round(100 * Math.min(1, -d / Math.max(up, 1))) };
    if (d > 0) return { side: 'new', pct: Math.round(100 * Math.min(1, d / Math.max(down, 1))) };
    return { side: 'mid', pct: 0 };
  }

  function generationLabel(d) {
    if (d === 0) return 'same generation';
    var n = Math.abs(d);
    return n + (n === 1 ? ' generation ' : ' generations ') + (d < 0 ? 'above' : 'below');
  }

  var READABLE_SCALE = 0.6;
  var FAR_SCALE = 0.35;
  var MIN_SCALE = 0.05;
  var MAX_SCALE = 3;
  var ZOOM_STEP = 1.4;

  // Where the tree opens: the whole layout when that stays readable, otherwise scale 1 centred on the target.
  function initialView(bounds, size, target) {
    var fit = Math.min(size.w / bounds.w, size.h / bounds.h, 1);
    if (!isFinite(fit) || fit <= 0) fit = 1;
    if (fit >= READABLE_SCALE) {
      return { scale: fit, tx: (size.w - bounds.w * fit) / 2, ty: Math.max(0, (size.h - bounds.h * fit) / 2) };
    }
    if (target) {
      return { scale: 1, tx: size.w / 2 - (target.x + target.w / 2), ty: size.h / 2 - (target.y + target.h / 2) };
    }
    return { scale: 1, tx: size.w / 2 - bounds.w / 2, ty: 0 };
  }

  // The whole layout in view, as far out as the zoom range allows.
  function fitView(bounds, size) {
    var fit = Math.max(MIN_SCALE, Math.min(size.w / bounds.w, size.h / bounds.h, 1));
    if (!isFinite(fit) || fit <= 0) fit = 1;
    return { scale: fit, tx: (size.w - bounds.w * fit) / 2, ty: Math.max(0, (size.h - bounds.h * fit) / 2) };
  }

  function lodFor(scale) {
    if (scale >= READABLE_SCALE) return 'near';
    if (scale >= FAR_SCALE) return 'mid';
    return 'far';
  }

  // Zoom by `factor` keeping the point (px, py) under the pointer still.
  function zoomAt(view, factor, px, py) {
    var next = Math.min(MAX_SCALE, Math.max(MIN_SCALE, view.scale * factor));
    var k = next / view.scale;
    return { scale: next, tx: px - (px - view.tx) * k, ty: py - (py - view.ty) * k };
  }

  function legendEnds(up, down) {
    function words(n, dir) { return n > 0 ? n + (n === 1 ? ' generation ' : ' generations ') + dir : ''; }
    return { old: words(up, 'up'), young: words(down, 'down') };
  }

  var ROW_H = 30;
  var BAR_H = 8;
  var UNKNOWN_FADE_YEARS = 8;
  var ROW_OVERSCAN = 5;

  // The bar for one person: from birth to death, to today when living, or a short fading stub when the end is
  // unknown. Null when there is no birth date.
  function spanBar(span, nowYear) {
    if (span.start === null || span.start === undefined) return null;
    if (span.end !== null && span.end !== undefined) return { from: span.start, to: span.end, fade: false };
    if (span.open === 'living') return { from: span.start, to: nowYear, fade: false };
    return { from: span.start, to: Math.min(span.start + UNKNOWN_FADE_YEARS, nowYear), fade: true };
  }

  // Pixel position and width of a bar; never negative and never thinner than 2px.
  function barRect(bar, originYear, pxPerYear) {
    return { x: (bar.from - originYear) * pxPerYear, w: Math.max(2, (bar.to - bar.from) * pxPerYear) };
  }

  // The time axis starts on a decade before the earliest year and ends next year, never in the far future.
  function axisBounds(minYear, nowYear) {
    var min = minYear === null || minYear === undefined ? Math.floor(nowYear) - 100 : Math.floor((minYear - 5) / 10) * 10;
    return { min: min, max: Math.floor(nowYear) + 1 };
  }

  // Which rows exist in the DOM: those in view plus a few above and below. `last` is exclusive.
  function rowWindow(scrollTop, viewHeight, rowHeight, count) {
    var first = Math.max(0, Math.floor(scrollTop / rowHeight) - ROW_OVERSCAN);
    var last = Math.min(count, Math.ceil((scrollTop + viewHeight) / rowHeight) + ROW_OVERSCAN);
    return { first: first, last: last };
  }

  // A wheel event's distance in pixels: some browsers report lines (a notch is 3) or pages, not pixels.
  function wheelPixels(delta, mode, pageHeight) {
    if (mode === 1) return delta * 40;
    if (mode === 2) return delta * pageHeight;
    return delta;
  }

  // Where a tree node's text goes: centred across the box, or to the right of a 40px portrait when there is one.
  function nodeTextBox(n, hasImage) {
    if (hasImage) return { x: n.x + 54, anchor: 'start', width: n.w - 54 - 8 };
    return { x: n.x + n.w / 2, anchor: 'middle', width: n.w - 20 };
  }

  function visibleRange(tx, pxPerYear, originYear, width) {
    return { from: originYear + (0 - tx) / pxPerYear, to: originYear + (width - tx) / pxPerYear };
  }

  // Scrollbar thumb as fractions of the track: where the visible years sit within all years.
  function thumbGeometry(total, visible) {
    var span = Math.max(total.max - total.min, 1e-6);
    var width = Math.min(1, Math.max(0.03, (visible.to - visible.from) / span));
    var left = Math.min(1 - width, Math.max(0, (visible.from - total.min) / span));
    return { left: left, width: width };
  }

  function relationNote(rel) {
    if (rel.note) return rel.note;
    if (rel.type !== 'half') return '';
    var via = (rel.via || []).map(function (p) { return p.name; }).join(' & ');
    return via ? 'half-sibling via ' + via : 'half-sibling';
  }

  // Ids come from addresses, so "constructor" must not find what every plain object inherits.
  function hasOwn(obj, key) {
    return obj !== null && obj !== undefined && Object.prototype.hasOwnProperty.call(obj, key);
  }

  // Every word of the query in the text, any order, ignoring case: the fallback when site.js is not loaded.
  function plainMatches(query, text) {
    var hay = String(text).toLowerCase();
    return String(query).toLowerCase().split(/\s+/).filter(Boolean).every(function (w) { return hay.indexOf(w) !== -1; });
  }

  // The people whose name matches a search, with the People page's matcher (`croniclSite.matches`) when given.
  function searchPeople(index, query, matches, limit) {
    if (!index || !String(query || '').trim()) return [];
    var match = matches || plainMatches;
    return index.filter(function (p) { return match(query, p.name); }).slice(0, limit || 10);
  }

  // A link in a bio, read the way the person's own page reads it: `base` is that page's absolute address.
  function resolveRef(ref, base) {
    if (!ref) return ref;
    try { return new URL(ref, base).href; } catch (e) { return ref; }
  }

  // How far an arrow key moves the tree: the content moves against the arrow, so the view travels with it.
  var ARROWS = { ArrowLeft: [1, 0], ArrowRight: [-1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] };
  function arrowPan(key, step) {
    if (!hasOwn(ARROWS, key)) return null;
    return { dx: ARROWS[key][0] * step || 0, dy: ARROWS[key][1] * step || 0 };
  }

  // The next highlighted search result for an arrow key; -1 is none, and the ends wrap round.
  function stepActive(index, delta, count) {
    if (!count) return -1;
    if (index < 0) return delta > 0 ? 0 : count - 1;
    return (((index + delta) % count) + count) % count;
  }

  // What a tree node says, as its tooltip and to a screen reader.
  function nodeLabel(info, linEntry) {
    return info.name + (info.years ? ' (' + info.years + ')' : '') +
      (linEntry ? ' · ' + generationLabel(linEntry.d) + (linEntry.partner ? ' (partner)' : '') : '');
  }

  // A view's keyboard shortcuts apply when focus is inside it or nowhere in particular, never in the panel or search.
  function ownsKeys(target, container, doc) {
    if (!target || target === doc || target === doc.body || target === doc.documentElement) return true;
    return !!container && container.contains(target);
  }

  // ------------------------------------------------------------------ browser app

  function init() {
    var NS = 'http://www.w3.org/2000/svg';
    var $ = function (id) { return document.getElementById(id); };
    var treeSvg = $('tree');
    var tlSection = $('timeline');
    var tlSvg = $('timeline-svg');
    var tlHead = $('timeline-head');
    var undated = $('undated');
    var panel = $('panel');
    var search = $('search');
    var results = $('results');
    var PAGE = document.body.getAttribute('data-page') === 'timeline' ? 'timeline' : 'tree';
    var ROOT = (document.querySelector('meta[name="cronicl-root"]') || {}).content || '';
    var modeLinks = Array.prototype.slice.call(document.querySelectorAll('#modes a'));
    var focusBar = $('focus-bar');
    var legendEl = $('legend');
    var controls = $('tree-controls');
    var metaHome = (document.querySelector('meta[name="cronicl-home"]') || {}).content || null;
    var ME_KEY = 'cronicl.me';
    function savedMe() {
      try { return root.localStorage.getItem(ME_KEY) || null; } catch (e) { return null; }
    }
    // The person the viewer said is them, else the site's home person.
    var home = savedMe() || metaHome;

    var canvas = document.createElement('canvas').getContext('2d');
    function measureWith(font) {
      return function (text) {
        canvas.font = font;
        return canvas.measureText(text).width;
      };
    }
    var measureName = measureWith('13px system-ui, sans-serif');
    var measureLabel = measureWith('12px system-ui, sans-serif');
    var measureLabelBold = measureWith('600 12px system-ui, sans-serif');

    function svgEl(name, attrs) {
      var el = document.createElementNS(NS, name);
      Object.keys(attrs || {}).forEach(function (k) { el.setAttribute(k, attrs[k]); });
      return el;
    }

    function savedColourMode() {
      // the generation ramp is the default; the relationship roles are one click away
      try { return localStorage.getItem('cronicl.colourMode') === 'family' ? 'family' : 'lineage'; } catch (e) { return 'lineage'; }
    }
    var state = {
      view: 'tree', selected: null, layout: null, index: null, timeline: null,
      colourMode: savedColourMode()
    };
    var people = new Map();
    // Keyboard focus: where it goes back to when the panel closes, and a request to move it into the next panel shown.
    var panelReturn = null;
    var wantFocus = null;

    // ---------------------------------------------------------------- navigation

    function go(view, id) {
      var next = routeHash(view, id);
      if ((location.hash || '#') === next) route();
      else location.hash = next;
    }

    // `hidden` is only a real attribute on HTML elements; SVG needs it set explicitly.
    function setHidden(el, hidden) {
      if (hidden) el.setAttribute('hidden', '');
      else el.removeAttribute('hidden');
    }

    function showView(view) {
      state.view = view;
      var treeLike = view === 'tree' || view === 'focus';
      setHidden(treeSvg, !treeLike);
      setHidden(tlSection, view !== 'timeline');
      if (!treeLike || view !== 'focus') setHidden(focusBar, true);
      if (!treeLike) legendEl.hidden = true;
      controls.hidden = !treeLike;
      modeLinks.forEach(function (a) {
        var active = a.getAttribute('data-mode') === (view === 'focus' ? 'line' : 'all');
        if (active) a.setAttribute('aria-current', 'page');
        else a.removeAttribute('aria-current');
      });
    }

    // "This person's line" leads to the selected person's focused tree, else the home person's; "Everyone" to the whole tree.
    function updateTreeTab(id) {
      modeLinks.forEach(function (a) {
        a.setAttribute('href', a.getAttribute('data-mode') === 'line' ? routeHash('focus', id) : routeHash('tree', null));
      });
    }

    function route() {
      var r = parseRoute(location.hash, PAGE);
      // an old single-page address names a view that lives on the other page
      if ((PAGE === 'timeline') !== (r.view === 'timeline')) {
        location.replace(pageUrl(ROOT, r.view, r.id));
        return;
      }
      showView(r.view);
      updateTreeTab(r.id || state.selected || home);
      if (r.view === 'focus' && r.id) {
        tree.ensure();
        tree.showFocus(r.id);
      } else if (r.view === 'tree' || r.view === 'focus') {
        tree.ensure();
        tree.showFull();
        if (r.id) tree.select(r.id, true, true);
        else tree.clearSelection();
      } else {
        timeline.show(r.id);
      }
      wantFocus = null; // only for the panel this route opened, if it opened one
    }

    // ---------------------------------------------------------------- side panel

    function link(href, text) {
      var a = document.createElement('a');
      a.href = href;
      a.textContent = text;
      return a;
    }

    function relativeGroup(title, list, view) {
      if (!list || !list.length) return null;
      var wrap = document.createElement('section');
      wrap.className = 'rel-group';
      var h = document.createElement('h3');
      h.textContent = title;
      var ul = document.createElement('ul');
      ul.className = 'chips';
      list.forEach(function (rel) {
        var li = document.createElement('li');
        var a = link(routeHash(view, rel.id), '');
        a.className = 'chip';
        var name = document.createElement('span');
        name.className = 'chip-name';
        name.textContent = rel.name;
        a.appendChild(name);
        function line(cls, text) {
          if (!text) return;
          var s = document.createElement('span');
          s.className = cls;
          s.textContent = text;
          a.appendChild(s);
        }
        line('chip-years', rel.years);
        line('chip-note', relationNote(rel));
        (rel.partnerships || []).forEach(function (part) { line('partnership', part.text); });
        li.appendChild(a);
        ul.appendChild(li);
      });
      wrap.appendChild(h);
      wrap.appendChild(ul);
      return wrap;
    }

    // Nobody is selected and no panel is shown; whatever focus it was to go back to is forgotten.
    function hidePanel() {
      state.selected = null;
      panelReturn = null;
      panel.hidden = true;
      panel.textContent = '';
    }

    function closePanel() {
      var hadFocus = panel.contains(document.activeElement);
      var back = panelReturn;
      hidePanel();
      tree.refresh();
      timeline.refresh();
      // deselecting leaves a person's line for the whole tree, and drops a selected person from a tree address
      if (state.view === 'focus' || (state.view === 'tree' && parseRoute(location.hash, PAGE).id)) go('tree', null);
      if (back && hadFocus) back();
    }

    // The kinship line in the panel: how this person relates to the viewer ("Your grandmother").
    var kinData = null;
    function fillKin(line, id) {
      var kin = root.croniclKin, site = root.croniclSite;
      if (!kin || !site) return;
      if (!kinData) {
        kinData = fetch(ROOT + 'kin.json').then(function (r) { return r.json(); }).then(function (d) { return d.people; })
          .catch(function () { return null; });
      }
      kinData.then(function (kinPeople) {
        if (!kinPeople) return;
        var store = null;
        try { store = root.localStorage; } catch (e) { store = null; }
        var who = site.viewerId(store, kinPeople, metaHome);
        if (!who.id) return;
        var text = kin.phrase(kin.kinship(kinPeople, who.id, id), kinPeople[who.id].name, who.mine);
        line.textContent = text;
        line.hidden = !text;
      });
    }

    function showPanel(id) {
      state.selected = id;
      panel.hidden = false;
      panel.textContent = '';
      var head = document.createElement('div');
      head.className = 'panel-head';
      var avatar = document.createElement('div');
      avatar.className = 'avatar avatar-sm';
      avatar.setAttribute('aria-hidden', 'true');
      var titleBox = document.createElement('div');
      titleBox.className = 'panel-title';
      var title = document.createElement('h2');
      title.tabIndex = -1;
      title.textContent = (people.get(id) || { name: id }).name;
      titleBox.appendChild(title);
      var close = document.createElement('button');
      close.type = 'button';
      close.className = 'close';
      close.setAttribute('aria-label', 'Close');
      close.textContent = '×';
      close.addEventListener('click', closePanel);
      head.appendChild(avatar);
      head.appendChild(titleBox);
      head.appendChild(close);
      panel.appendChild(head);
      var body = document.createElement('div');
      body.textContent = 'Loading…';
      panel.appendChild(body);
      if (wantFocus) {
        // chosen from the keyboard: carry focus into the panel, and back to where it came from when it closes
        panelReturn = wantFocus;
        wantFocus = null;
        title.focus();
      }
      fetch(ROOT + 'data/people/' + id + '.json')
        .then(function (r) { return r.json(); })
        .then(function (p) {
          if (state.selected !== id) return;
          body.textContent = '';
          title.textContent = p.name;
          if (p.image) {
            var photo = document.createElement('img');
            photo.className = 'avatar avatar-sm';
            photo.src = ROOT + p.image.src;
            photo.alt = p.image.alt;
            avatar.replaceWith(photo);
          } else {
            avatar.textContent = p.initials || '';
          }
          function para(cls, text) {
            if (!text) return;
            var el = document.createElement('p');
            el.className = cls;
            el.textContent = text;
            titleBox.appendChild(el);
          }
          para('years', p.years);
          var kinLine = document.createElement('p');
          kinLine.className = 'kin';
          kinLine.hidden = true;
          titleBox.appendChild(kinLine);
          fillKin(kinLine, id);
          para('summary', p.summary);
          var pills = document.createElement('div');
          pills.className = 'pills';
          function pill(href, text) {
            var a = link(href, text);
            a.className = 'pill';
            pills.appendChild(a);
          }
          if (PAGE === 'timeline') pill(pageUrl(ROOT, 'tree', id), 'Show in tree');
          pill(pageUrl(ROOT, 'focus', id), 'Their line');
          if (PAGE !== 'timeline') pill(pageUrl(ROOT, 'timeline', id), 'Timeline');
          pill(ROOT + 'p/' + id + '/', 'Page');
          body.appendChild(pills);
          if (p.bodyHtml) {
            var bio = document.createElement('div');
            bio.className = 'bio';
            // The bio was written for the person's own page: read its links from there. Its images name files from the
            // site root (media/ada.jpg), whatever page shows them. A template is inert, so nothing loads from the
            // wrong address first.
            var parsed = document.createElement('template');
            parsed.innerHTML = p.bodyHtml;
            var pageBase = new URL(ROOT + 'p/' + id + '/', location.href).href;
            var rootBase = new URL(ROOT, location.href).href;
            Array.prototype.forEach.call(parsed.content.querySelectorAll('[href]'), function (el) {
              el.setAttribute('href', resolveRef(el.getAttribute('href'), pageBase));
            });
            Array.prototype.forEach.call(parsed.content.querySelectorAll('img[src]'), function (img) {
              img.setAttribute('src', resolveRef(img.getAttribute('src'), rootBase));
            });
            bio.appendChild(parsed.content);
            body.appendChild(bio);
            var more = link(ROOT + 'p/' + id + '/', 'Read more');
            more.className = 'read-more';
            body.appendChild(more);
          }
          if (p.facts && p.facts.length) {
            var factSection = document.createElement('section');
            factSection.className = 'rel-group panel-facts';
            var factHead = document.createElement('h3');
            factHead.textContent = 'Facts';
            factSection.appendChild(factHead);
            var factList = document.createElement('ul');
            p.facts.forEach(function (fact) {
              var li = document.createElement('li');
              li.textContent = fact.label + (fact.text ? ': ' + fact.text : '');
              factList.appendChild(li);
            });
            factSection.appendChild(factList);
            body.appendChild(factSection);
          }
          var own = (p.events || []).filter(function (e) { return e.role === 'self'; });
          if (own.length) {
            var evSection = document.createElement('section');
            evSection.className = 'rel-group panel-events';
            var evHead = document.createElement('h3');
            evHead.textContent = 'Events';
            evSection.appendChild(evHead);
            var evList = document.createElement('ul');
            own.forEach(function (e) {
              var li = document.createElement('li');
              li.textContent = (e.when ? e.when + ' · ' : '') + e.text + (e.place ? ' in ' + e.place : '');
              evList.appendChild(li);
            });
            evSection.appendChild(evList);
            body.appendChild(evSection);
          }
          [
            ['Parents', p.parents], ['Birth parents', p.birth_parents], ['Partners', p.spouses], ['Siblings', p.siblings], ['Children', p.children], ['Children raised by others', p.raised_elsewhere]
          ].forEach(function (pair) {
            var section = relativeGroup(pair[0], pair[1], state.view);
            if (section) body.appendChild(section);
          });
        })
        .catch(function () {
          body.textContent = 'Could not load this person.';
        });
    }

    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && !panel.hidden) closePanel();
    });

    // ---------------------------------------------------------------- tree view

    var tree = (function () {
      var NODE_PAD = 10;
      var viewport = svgEl('g');
      var edgeLayer = svgEl('g');
      var nodeLayer = svgEl('g');
      viewport.appendChild(edgeLayer);
      viewport.appendChild(nodeLayer);
      treeSvg.appendChild(viewport);
      var grid = null;
      var nodes = new Map();
      var live = new Map();
      var unionIndex = new Map();
      var endedUnions = new Set();
      var tx = 0, ty = 0, scale = 1;
      var drag = null;
      var moved = false;
      var loading = null;
      var hl = null;
      var lin = null;
      var fullLayout = null;
      var focusId = null;
      var focusCache = Object.create(null); // keyed by person id: an id like `constructor` is nobody, not a property every object has
      // highlighted connectors are drawn after the plain ones, parents last so their line is never hidden
      var roleLayers = {};
      ['sibling', 'partner', 'child', 'parent'].forEach(function (role) {
        roleLayers[role] = svgEl('g');
        viewport.insertBefore(roleLayers[role], nodeLayer);
      });
      var linLayer = svgEl('g'); // lineage-coloured connectors
      viewport.insertBefore(linLayer, nodeLayer);

      // put an element on the generation ramp: a side class plus how far along that side it sits
      function shade(el, d) {
        var sh = lineageShade(d, lin.up, lin.down);
        el.classList.add('lin-' + sh.side);
        el.style.setProperty('--p', sh.pct);
      }

      function makeNode(id) {
        var n = nodes.get(id);
        var info = people.get(id) || { name: id, years: '' };
        var mark = '';
        var linEntry = null;
        if (id === state.selected) mark = ' selected';
        else if (lin) {
          linEntry = lin.people.get(id);
          if (linEntry) mark = ' lin' + (linEntry.partner ? ' lin-partner' : '');
          else mark = ' dim';
        } else if (hl) {
          var role = hl.people.get(id);
          if (role) mark = ' related role-' + role;
          else mark = ' dim';
        }
        if (id === focusId) mark += ' focus';
        var label = nodeLabel(info, linEntry);
        var g = svgEl('g', { 'class': 'node' + mark, 'data-id': id, tabindex: 0, role: 'button', 'aria-label': label });
        if (linEntry) shade(g, linEntry.d);
        g.appendChild(svgEl('rect', { x: n.x, y: n.y, width: n.w, height: n.h, rx: 6 }));
        var box = nodeTextBox(n, !!info.image);
        if (info.image) {
          var clip = svgEl('clipPath', { id: 'clip-' + id });
          clip.appendChild(svgEl('circle', { cx: n.x + 28, cy: n.y + 32, r: 20 }));
          g.appendChild(clip);
          g.appendChild(svgEl('image', {
            href: ROOT + info.image, x: n.x + 8, y: n.y + 12, width: 40, height: 40,
            'clip-path': 'url(#clip-' + id + ')', preserveAspectRatio: 'xMidYMid slice'
          }));
        }
        var wrapped = wrapName(info.name, box.width, measureName, 2);
        var tip = svgEl('title');
        tip.textContent = label;
        g.appendChild(tip);
        var top = wrapped.lines.length > 1 ? n.y + 20 : n.y + 26;
        wrapped.lines.forEach(function (line, i) {
          var t = svgEl('text', { x: box.x, y: top + i * 16, 'text-anchor': box.anchor, 'class': 'name' });
          t.textContent = line;
          g.appendChild(t);
        });
        var years = svgEl('text', {
          x: box.x,
          y: n.y + n.h - 10,
          'text-anchor': box.anchor,
          'class': 'years'
        });
        years.textContent = info.years;
        g.appendChild(years);
        var more = state.layout.hidden && state.layout.hidden[id];
        if (more) {
          var badge = svgEl('text', { x: n.x + n.w - 6, y: n.y + 14, 'text-anchor': 'end', 'class': 'more' });
          badge.textContent = '+' + more;
          g.appendChild(badge);
        }
        g.addEventListener('focus', function () { reveal(id); });
        g.addEventListener('click', function (e) {
          e.stopPropagation();
          // the second click of a double-click is the dblclick's business
          if (!moved && !(e.detail > 1)) select(id, false, false, true);
        });
        g.addEventListener('dblclick', function (e) {
          e.stopPropagation();
          clearTimeout(zoomTimer);
          go('focus', id);
        });
        return g;
      }

      function make(key) {
        var kind = key.slice(0, 2), ref = key.slice(2);
        if (kind === 'n:') {
          var g = makeNode(ref);
          nodeLayer.appendChild(g);
          return g;
        }
        if (kind === 'u:') {
          var u = unionIndex.get(ref);
          var linUnion = lin ? lin.unions.get(ref) : undefined;
          var dot = svgEl('circle', {
            cx: u.x, cy: u.y, r: dotRadius(),
            'class': 'union' + (endedUnions.has(ref) ? ' ended' : '') +
              (lin ? (linUnion !== undefined ? ' lin' : ' dim')
                : hl ? (hl.unions.has(ref) ? ' hi role-' + hl.unions.get(ref) : ' dim')
                : '')
          });
          if (linUnion !== undefined) shade(dot, linUnion);
          nodeLayer.appendChild(dot);
          return dot;
        }
        if (kind === 'l:') {
          var label = state.layout.labels[Number(ref)];
          var kind = label.kind || 'loners';
          var text = svgEl('text', { x: label.x, y: label.y, 'class': 'group-label ' + kind, 'font-size': labelSize() * (kind === 'island' ? 1.4 : 1) });
          if (kind === 'island') text.setAttribute('text-anchor', 'middle');
          text.textContent = label.text;
          nodeLayer.appendChild(text);
          return text;
        }
        var edge = state.layout.edges[Number(ref)];
        var role = hl ? hl.edges.get(Number(ref)) : null;
        var linEdge = lin ? lin.edges.get(Number(ref)) : undefined;
        var line = svgEl('polyline', {
          points: edge.points.map(function (p) { return p.join(','); }).join(' '),
          'class': 'edge ' + edge.kind + (edge.adopted ? ' adopted' : '') + (edge.kind === 'spouse' && endedUnions.has(edge.to) ? ' ended' : '') +
            (lin ? (linEdge !== undefined ? ' hi lin' : ' dim')
              : hl ? (role ? ' hi role-' + role : ' dim')
              : ''),
          fill: 'none'
        });
        if (linEdge !== undefined) shade(line, linEdge);
        (linEdge !== undefined ? linLayer : role ? roleLayers[role] : edgeLayer).appendChild(line);
        return line;
      }

      // Junction dots are geometry, so they would shrink with the zoom: size them from the current scale instead.
      function dotRadius() { return Math.min(9, Math.max(3, 4 / scale)); }
      // group labels are text in layout units too: keep them readable when the tree is fitted
      function labelSize() { return Math.min(64, Math.max(14, 13 / scale)); }

      // The tree's box on screen, measured once rather than on every pointer move; a resize forgets it.
      var box = null;
      function svgBox() { return box || (box = treeSvg.getBoundingClientRect()); }
      function remeasure() { box = null; return svgBox(); }

      function render() {
        if (!grid) return;
        var r = svgBox();
        var margin = 200;
        var view = {
          x: -tx / scale - margin,
          y: -ty / scale - margin,
          w: r.width / scale + 2 * margin,
          h: r.height / scale + 2 * margin
        };
        var want = queryGrid(grid, view);
        live.forEach(function (el, key) {
          if (!want.has(key)) {
            // a focused person panned out of view hands focus to the tree, so the arrow keys keep working
            if (el === document.activeElement) treeSvg.focus({ preventScroll: true });
            el.remove();
            live.delete(key);
          }
        });
        want.forEach(function (key) {
          if (!live.has(key)) live.set(key, make(key));
        });
        viewport.setAttribute('transform', 'translate(' + tx + ' ' + ty + ') scale(' + scale + ')');
        ['near', 'mid', 'far'].forEach(function (lod) { treeSvg.classList.toggle('lod-' + lod, lod === lodFor(scale)); });
        var radius = dotRadius();
        var size = labelSize();
        live.forEach(function (el, key) {
          if (key.slice(0, 2) === 'u:') el.setAttribute('r', radius);
          else if (key.slice(0, 2) === 'l:') el.setAttribute('font-size', size * (el.classList.contains('island') ? 1.4 : 1));
        });
      }

      function setColourMode(mode) {
        state.colourMode = mode;
        try { localStorage.setItem('cronicl.colourMode', mode); } catch (e) { /* private mode: remember for this visit only */ }
        rebuild();
      }

      function renderLegend() {
        legendEl.textContent = '';
        legendEl.hidden = !(lin || hl) || !(state.view === 'tree' || state.view === 'focus');
        if (legendEl.hidden) return;
        // the mode can be switched only while a person stays selected: hovering moves off the legend and ends
        if (state.selected) {
          var modes = document.createElement('div');
          modes.className = 'legend-modes';
          [['family', 'Family'], ['lineage', 'Lineage']].forEach(function (pair) {
            var b = document.createElement('button');
            b.type = 'button';
            b.setAttribute('data-mode', pair[0]);
            b.setAttribute('aria-pressed', String(state.colourMode === pair[0]));
            b.textContent = pair[1];
            b.addEventListener('click', function () { setColourMode(pair[0]); });
            modes.appendChild(b);
          });
          legendEl.appendChild(modes);
        }
        if (lin) {
          if (!lin.people.size) {
            var none = document.createElement('div');
            none.textContent = 'No ancestors or descendants recorded';
            legendEl.appendChild(none);
            return;
          }
          var ramp = document.createElement('div');
          ramp.className = 'legend-ramp';
          legendEl.appendChild(ramp);
          var ends = document.createElement('div');
          ends.className = 'legend-ends';
          var legendWords = legendEnds(lin.up, lin.down);
          [legendWords.old, 'Selected', legendWords.young].forEach(function (text) {
            var span = document.createElement('span');
            span.textContent = text;
            ends.appendChild(span);
          });
          legendEl.appendChild(ends);
          return;
        }
        legendFor(hl).forEach(function (row) {
          var item = document.createElement('div');
          item.className = 'legend-item';
          var swatch = document.createElement('span');
          swatch.className = 'legend-swatch role-' + row.role;
          item.appendChild(swatch);
          item.appendChild(document.createTextNode(row.label + ' · ' + row.count));
          legendEl.appendChild(item);
        });
      }

      // Pan and pinch move faster than the screen redraws: draw once per frame.
      var frame = 0;
      function renderSoon() {
        if (frame) return;
        frame = requestAnimationFrame(function () {
          frame = 0;
          render();
        });
      }

      function rebuild() {
        // every node is drawn again: keep keyboard focus on the same person
        var active = document.activeElement;
        var focusedId = active && active.classList && active.classList.contains('node') && treeSvg.contains(active) ? active.getAttribute('data-id') : null;
        var target = state.selected;
        var known = target && state.layout && nodes.has(target);
        lin = known && state.colourMode === 'lineage' ? lineageFor(state.layout, target) : null;
        hl = known && !lin ? relatedFor(state.layout, target) : null;
        treeSvg.classList.toggle('has-hl', !!(hl || lin));
        renderLegend();
        live.forEach(function (el) { el.remove(); });
        live.clear();
        render();
        if (focusedId !== null) (live.get('n:' + focusedId) || treeSvg).focus({ preventScroll: true });
      }

      function nodeEl(id) { return live.get('n:' + id) || null; }

      // Tabbing to a person who is off the edge pans just far enough to show them: a focus ring nobody can see is no focus.
      function reveal(id) {
        var n = nodes.get(id);
        if (!n) return;
        var r = svgBox(), pad = 24;
        var left = n.x * scale + tx, right = (n.x + n.w) * scale + tx, top = n.y * scale + ty, bottom = (n.y + n.h) * scale + ty;
        var dx = left < pad ? pad - left : right > r.width - pad ? r.width - pad - right : 0;
        var dy = top < pad ? pad - top : bottom > r.height - pad ? r.height - pad - bottom : 0;
        if (!dx && !dy) return;
        tx += dx;
        ty += dy;
        renderSoon();
      }

      function fit() {
        var r = remeasure();
        var b = state.layout.bounds;
        scale = Math.max(MIN_SCALE, Math.min(r.width / b.w, r.height / b.h, 1));
        if (!isFinite(scale) || scale <= 0) scale = 1;
        tx = (r.width - b.w * scale) / 2;
        ty = Math.max(0, (r.height - b.h * scale) / 2);
      }

      function centerOn(id) {
        var n = nodes.get(id);
        if (!n) return;
        var r = remeasure();
        // on a phone the person's sheet covers the bottom 60% of the screen: centre in what is left above it
        var visible = window.matchMedia && window.matchMedia('(max-width: 40rem)').matches ? Math.max(80, window.innerHeight * 0.4 - r.top) : r.height;
        tx = r.width / 2 - (n.x + n.w / 2) * scale;
        ty = visible / 2 - (n.y + n.h / 2) * scale;
      }

      // How long a second click may take to make a double-click.
      var DBLCLICK_MS = 500; // the usual system setting is 500ms
      var zoomTimer = 0;

      // `fromClick`: a click may be the first half of a double-click, so zooming in on the person waits until the
      // second click can no longer come; zooming at once would move them from under it.
      function select(id, center, fromRoute, fromClick) {
        if (!nodes.has(id)) return;
        clearTimeout(zoomTimer);
        state.selected = id;
        if (!fromRoute && !focusId) {
          var target = routeHash('tree', id);
          if (location.hash !== target) history.replaceState(null, '', target);
        }
        updateTreeTab(id);
        // the panel narrows the tree, so it is shown before anything measures where the middle is
        showPanel(id);
        if (scale < READABLE_SCALE) {
          if (fromClick) {
            zoomTimer = setTimeout(function () {
              if (state.selected !== id || !nodes.has(id) || scale >= READABLE_SCALE) return;
              scale = 1;
              centerOn(id);
              rebuild();
            }, DBLCLICK_MS);
          } else {
            scale = 1;
            center = true;
          }
        }
        if (center) centerOn(id);
        rebuild();
      }

      function clearSelection() {
        if (state.selected === null && panel.hidden) return;
        hidePanel();
        rebuild();
      }

      // Swap the drawn layout (the full tree or one person's focused tree) and rebuild the spatial index.
      function useLayout(layout) {
        state.layout = layout;
        nodes = new Map();
        unionIndex = new Map();
        endedUnions = new Set();
        var boxes = [];
        layout.nodes.forEach(function (n) {
          nodes.set(n.id, n);
          boxes.push({ id: 'n:' + n.id, x: n.x, y: n.y, w: n.w, h: n.h });
        });
        layout.unions.forEach(function (u) {
          unionIndex.set(u.id, u);
          if (u.ended) endedUnions.add(u.id);
          boxes.push({ id: 'u:' + u.id, x: u.x - 4, y: u.y - 4, w: 8, h: 8 });
        });
        layout.edges.forEach(function (e, i) {
          var b = boundsOf(e.points);
          boxes.push({ id: 'e:' + i, x: b.x, y: b.y, w: b.w, h: b.h });
        });
        (layout.labels || []).forEach(function (l, i) {
          if (l.kind === 'island') boxes.push({ id: 'l:' + i, x: l.x - 160, y: l.y - 40, w: 320, h: 80 });
          else boxes.push({ id: 'l:' + i, x: l.x, y: l.y - 16, w: 320, h: 24 });
        });
        grid = buildGrid(boxes, CELL);
        applyOpeningView();
        rebuild();
      }

      // The opening view needs the tree's real size; while the tree is hidden (the page opened on the timeline)
      // that is zero, so it is worked out again the first time the tree is shown.
      var viewPending = false;
      function applyOpeningView() {
        var size = remeasure();
        viewPending = size.width === 0 || size.height === 0;
        if (viewPending) return;
        var target = nodes.get(focusId || state.selected || '') || null;
        var view = target ? initialView(state.layout.bounds, { w: size.width, h: size.height }, target)
          : fitView(state.layout.bounds, { w: size.width, h: size.height });
        scale = view.scale;
        tx = view.tx;
        ty = view.ty;
      }

      function showFull() {
        focusId = null;
        setHidden(focusBar, true);
        if (fullLayout && state.layout !== fullLayout) {
          state.selected = null;
          useLayout(fullLayout);
        }
      }

      function showFocusBar(id) {
        focusBar.textContent = '';
        var text = document.createElement('span');
        var who = people.get(id);
        text.textContent = 'Focused on ' + (who ? who.name : id) + ' — ancestors and descendants only';
        var back = link(routeHash('tree', id), 'Show full tree');
        back.className = 'back';
        focusBar.appendChild(text);
        focusBar.appendChild(back);
        setHidden(focusBar, false);
      }

      function showFocus(id) {
        if (!fullLayout) return; // ensure() will call route() again once the data is loaded
        focusId = id;
        function apply(layout) {
          if (focusId !== id) return;
          hidePanel();
          useLayout(layout);
          showFocusBar(id);
        }
        if (focusCache[id]) {
          apply(focusCache[id]);
          return;
        }
        fetch(ROOT + 'focus/' + encodeURIComponent(id) + '.json')
          .then(function (r) {
            if (!r.ok) throw new Error('missing');
            return r.json();
          })
          .then(function (layout) {
            focusCache[id] = layout;
            apply(layout);
          })
          .catch(function () {
            focusId = null;
            if (id === savedMe()) {
              // "me" names someone who is no longer in the site: forget it and use the site's home person
              try { root.localStorage.removeItem(ME_KEY); } catch (e) { /* nothing to forget */ }
              home = metaHome;
              if (home && home !== id) {
                go('focus', home);
                return;
              }
            }
            go('tree', null);
          });
      }

      function has(id) { return nodes.has(id); }

      function ensure() {
        if (state.layout) {
          if (viewPending) applyOpeningView();
          rebuild();
          return;
        }
        if (loading) return;
        loading = Promise.all([
          fetch(ROOT + 'layout.json').then(function (r) { return r.json(); }),
          fetch(ROOT + 'index.json').then(function (r) { return r.json(); })
        ]).then(function (loaded) {
          fullLayout = loaded[0];
          state.index = loaded[1];
          state.index.forEach(function (p) { people.set(p.id, p); });
          return true;
        }, function () {
          loading = null; // the next visit to the tree asks again
          if (!loadError) {
            loadError = document.createElement('p');
            loadError.className = 'error';
            loadError.textContent = 'Could not load the tree data.';
            treeSvg.insertAdjacentElement('afterend', loadError);
          }
          return false;
        }).then(function (ok) {
          // outside the handler above, so a fault in drawing is never reported as the data failing to load
          if (!ok) return;
          if (loadError) {
            loadError.remove();
            loadError = null;
          }
          useLayout(fullLayout);
          route();
        });
      }
      var loadError = null;

      // Active pointers on the tree: one pans, two pinch.
      var pointers = new Map();
      var pinchDist = 0;

      function spread() {
        var pts = Array.from(pointers.values());
        return { dist: Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y), x: (pts[0].x + pts[1].x) / 2, y: (pts[0].y + pts[1].y) / 2 };
      }

      function applyView(v, soon) {
        scale = v.scale;
        tx = v.tx;
        ty = v.ty;
        if (soon) renderSoon();
        else render();
      }

      function zoomBy(factor) {
        var r = svgBox();
        applyView(zoomAt({ scale: scale, tx: tx, ty: ty }, factor, r.width / 2, r.height / 2));
      }

      treeSvg.addEventListener('pointerdown', function (e) {
        if (e.pointerType === 'mouse' && e.button !== 0) return; // right and middle buttons are not a pan
        clearTimeout(zoomTimer);
        if (!pointers.size) remeasure();
        pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
        moved = false;
        if (pointers.size === 1) {
          drag = { x: e.clientX, y: e.clientY, tx: tx, ty: ty };
        } else if (pointers.size === 2) {
          drag = null;
          pinchDist = spread().dist;
        }
      });
      window.addEventListener('pointermove', function (e) {
        if (!pointers.has(e.pointerId)) return;
        if (e.pointerType === 'mouse' && e.buttons === 0) {
          releasePointer(e); // the button came up outside the window and the pointerup never arrived
          return;
        }
        pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
        if (pointers.size >= 2) {
          var s = spread();
          var r = svgBox();
          if (pinchDist > 0 && s.dist > 0) {
            applyView(zoomAt({ scale: scale, tx: tx, ty: ty }, s.dist / pinchDist, s.x - r.left, s.y - r.top), true);
          }
          pinchDist = s.dist;
          moved = true;
          return;
        }
        if (!drag) return;
        var dx = e.clientX - drag.x, dy = e.clientY - drag.y;
        if (Math.abs(dx) + Math.abs(dy) > 4) moved = true;
        tx = drag.tx + dx;
        ty = drag.ty + dy;
        renderSoon();
      });
      function releasePointer(e) {
        if (!pointers.has(e.pointerId)) return;
        pointers.delete(e.pointerId);
        pinchDist = 0;
        if (pointers.size === 1) {
          var rest = Array.from(pointers.values())[0];
          drag = { x: rest.x, y: rest.y, tx: tx, ty: ty };
        } else {
          drag = null;
        }
        setTimeout(function () { moved = false; }, 0);
      }
      window.addEventListener('pointerup', releasePointer);
      window.addEventListener('pointercancel', releasePointer);
      treeSvg.addEventListener('click', function () {
        if (!moved && !panel.hidden) closePanel();
      });
      treeSvg.addEventListener('wheel', function (e) {
        e.preventDefault();
        clearTimeout(zoomTimer);
        var r = svgBox();
        applyView(zoomAt({ scale: scale, tx: tx, ty: ty }, Math.exp(-wheelPixels(e.deltaY, e.deltaMode, r.height) * 0.0015), e.clientX - r.left, e.clientY - r.top), true);
      }, { passive: false });
      // Enter or Space on a person selects them; the arrow keys pan while the tree has focus.
      treeSvg.addEventListener('keydown', function (e) {
        if (e.ctrlKey || e.metaKey || e.altKey) return;
        var node = e.target && e.target.closest ? e.target.closest('.node') : null;
        if (node && (e.key === 'Enter' || e.key === ' ')) {
          e.preventDefault();
          var id = node.getAttribute('data-id');
          wantFocus = function () { (nodeEl(id) || treeSvg).focus(); };
          select(id, false, false);
          return;
        }
        var pan = arrowPan(e.key, 80);
        if (!pan) return;
        e.preventDefault();
        clearTimeout(zoomTimer);
        tx += pan.dx;
        ty += pan.dy;
        renderSoon();
      });
      controls.addEventListener('click', function (e) {
        var act = e.target && e.target.getAttribute && e.target.getAttribute('data-act');
        if (act) clearTimeout(zoomTimer);
        if (act === 'zoom-in') zoomBy(ZOOM_STEP);
        else if (act === 'zoom-out') zoomBy(1 / ZOOM_STEP);
        else if (act === 'fit') {
          fit();
          render();
        } else if (act === 'home' && home) go('focus', home);
      });
      if (!home) controls.querySelector('[data-act="home"]').hidden = true;
      document.addEventListener('keydown', function (e) {
        if (state.view !== 'tree' && state.view !== 'focus') return;
        if (e.ctrlKey || e.metaKey || e.altKey) return;
        if (e.target && /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName || '')) return;
        if (/^[-+=0]$/.test(e.key)) clearTimeout(zoomTimer);
        if (e.key === '+' || e.key === '=') zoomBy(ZOOM_STEP);
        else if (e.key === '-') zoomBy(1 / ZOOM_STEP);
        else if (e.key === '0') {
          fit();
          render();
        }
      });
      window.addEventListener('resize', function () {
        box = null;
        if (state.view === 'tree' || state.view === 'focus') render();
      });
      // the panel and the focus bar change the tree's size without resizing the window
      if (root.ResizeObserver) {
        new root.ResizeObserver(function () {
          box = null;
          renderSoon();
        }).observe(treeSvg);
      }

      return {
        ensure: ensure,
        select: select,
        clearSelection: clearSelection,
        showFocus: showFocus,
        showFull: showFull,
        has: has,
        nodeEl: nodeEl,
        refresh: function () { if (state.layout) rebuild(); }
      };
    })();

    // ---------------------------------------------------------------- timeline view

    var timeline = (function () {
      var AXIS_H = 34;
      var PAD = 40;
      var focus = null;
      var pxPerYear = 14;
      var tx = PAD;
      // Vertical scrolling is the browser's own (a scrolling box around a tall SVG), so it never waits on this script.
      var bodyEl = $('timeline-body');
      var axisSvg = $('timeline-axis');
      var rowsBox = $('timeline-rows');
      var bounds = { min: 0, max: 1 };
      var nowYear = 0;
      var rowIndex = new Map();
      var marks = new Map(); // person id -> partnership events that belong on their bar
      var ready = false;
      var drag = null;
      var moved = false;
      var loading = null;
      var defs = svgEl('defs');
      [['tl-fade', 'var(--muted)'], ['tl-fade-accent', 'var(--accent)']].forEach(function (pair) {
        var grad = svgEl('linearGradient', { id: pair[0], x1: 0, x2: 1, y1: 0, y2: 0 });
        grad.appendChild(svgEl('stop', { offset: 0, style: 'stop-color:' + pair[1] + ';stop-opacity:1' }));
        grad.appendChild(svgEl('stop', { offset: 1, style: 'stop-color:' + pair[1] + ';stop-opacity:0' }));
        defs.appendChild(grad);
      });
      var gridLayer = svgEl('g');
      var rowLayer = svgEl('g');
      var axisLayer = svgEl('g');
      tlSvg.appendChild(defs);
      tlSvg.appendChild(gridLayer);
      tlSvg.appendChild(rowLayer);
      axisSvg.appendChild(axisLayer);
      var emptyEl = document.createElement('p');
      emptyEl.id = 'timeline-empty';
      emptyEl.textContent = 'No dated events yet.';
      emptyEl.hidden = true;
      tlSection.insertBefore(emptyEl, bodyEl);

      function viewWidth() { return rowsBox.clientWidth; }
      function viewHeight() { return rowsBox.clientHeight; }
      function rows() { return state.timeline ? state.timeline.rows : []; }
      function xOfYear(year) { return (year - bounds.min) * pxPerYear + tx; }

      function clampView() {
        var minTx = Math.min(PAD, viewWidth() - (bounds.max - bounds.min) * pxPerYear - PAD);
        tx = Math.min(PAD, Math.max(minTx, tx));
      }

      function totalRange() { return { min: bounds.min, max: bounds.max }; }

      function ticks() {
        var steps = [1, 2, 5, 10, 20, 50, 100, 200, 500];
        var step = steps[steps.length - 1];
        for (var i = 0; i < steps.length; i++) {
          if (steps[i] * pxPerYear >= 70) { step = steps[i]; break; }
        }
        var out = [];
        for (var y = Math.ceil(bounds.min / step) * step; y <= bounds.max; y += step) out.push(y);
        return out;
      }

      function relatedSet(id) {
        var info = state.timeline.people[id];
        var set = new Set();
        if (!info) return set;
        [info.parents, info.spouses, info.children, info.siblings].forEach(function (list) {
          (list || []).forEach(function (pid) { set.add(pid); });
        });
        return set;
      }

      function drawRow(index, id, related) {
        var info = state.timeline.people[id];
        var span = info.span;
        var cls = 'span-row';
        if (id === state.selected) cls += ' selected';
        else if (state.selected) cls += related.has(id) ? ' related' : ' dim';
        var g = svgEl('g', { 'class': cls, 'data-id': id, transform: 'translate(0 ' + (index * ROW_H) + ')' });
        var bar = spanBar(span, nowYear);
        var startX = null;
        if (bar) {
          var rect = barRect(bar, bounds.min, pxPerYear);
          startX = rect.x + tx;
          var kind = span.open === 'living' ? ' open-living' : span.open === 'unknown' ? ' open-unknown' : '';
          g.appendChild(svgEl('rect', { x: startX, y: 15, width: rect.w, height: BAR_H, rx: 4, 'class': 'bar' + kind }));
          g.appendChild(svgEl('circle', { cx: startX + 2, cy: 15 + BAR_H / 2, r: 4, 'class': 'cap birth' }));
          if (span.end !== null) {
            g.appendChild(svgEl('circle', { cx: startX + rect.w - 2, cy: 15 + BAR_H / 2, r: 4, 'class': 'cap death' }));
          }
        } else if (span.end !== null) {
          startX = xOfYear(span.end);
          g.appendChild(svgEl('circle', { cx: startX, cy: 15 + BAR_H / 2, r: 4, 'class': 'cap death' }));
        }
        (marks.get(id) || []).forEach(function (ev) {
          var x = xOfYear(yearPosition(ev)), y = 15 + BAR_H / 2;
          var isFact = ev.type === 'fact';
          // a fact is a thin tick; a partnership start or end is a diamond
          var d = isFact ? 'M' + (x - 1) + ' ' + (y - 6) + 'h2v12h-2z' : 'M' + x + ' ' + (y - 4) + 'l4 4l-4 4l-4 -4z';
          var mark = svgEl('path', { d: d, 'class': 'mark ' + (isFact ? 'fact' : ev.type === 'divorce' ? 'end' : 'partner') });
          var tip = svgEl('title');
          tip.textContent = ev.text + ' · ' + ev.year;
          mark.appendChild(tip);
          g.appendChild(mark);
        });
        var label = svgEl('text', { x: Math.max(startX === null ? 8 : startX, 8), y: 11, 'class': 'label' });
        label.textContent = info.name;
        var meta = people.get(id);
        if (meta && meta.years) {
          var years = svgEl('tspan', { dx: 6, 'class': 'years' });
          years.textContent = meta.years;
          label.appendChild(years);
        }
        g.appendChild(label);
        g.addEventListener('click', function (e) {
          e.stopPropagation();
          if (!moved) selectRow(id);
        });
        rowLayer.appendChild(g);
      }

      // What the drawn rows depend on besides vertical scroll; when it is unchanged, scrolling moves the layer.
      var drawnKey = '';
      var drawnFirst = -1, drawnLast = -1;

      function render() {
        if (!ready) return;
        var width = viewWidth(), height = viewHeight();
        clampView();
        var list0 = rows();
        tlSvg.setAttribute('height', Math.max(list0.length * ROW_H, 1));
        // draw a screenful of rows above and below what is visible, so a fast flick never shows a blank
        var win0 = rowWindow(rowsBox.scrollTop - height / 2, height * 2, ROW_H, list0.length);
        var key = [tx, pxPerYear, width, height, state.selected, nowYear, list0.length].join('|');
        if (key === drawnKey && win0.first === drawnFirst && win0.last === drawnLast) return;
        drawnKey = key;
        drawnFirst = win0.first;
        drawnLast = win0.last;
        gridLayer.textContent = '';
        rowLayer.textContent = '';
        axisLayer.textContent = '';
        axisLayer.appendChild(svgEl('rect', { x: 0, y: 0, width: width, height: AXIS_H, 'class': 'axis-bg' }));
        ticks().forEach(function (year) {
          var x = xOfYear(year);
          if (x < -40 || x > width + 40) return;
          gridLayer.appendChild(svgEl('line', { x1: x, x2: x, y1: 0, y2: list0.length * ROW_H, 'class': 'tick' }));
          var label = svgEl('text', { x: x + 4, y: AXIS_H - 12, 'class': 'tick-label' });
          label.textContent = String(year);
          axisLayer.appendChild(label);
        });
        var list = rows();
        var win = win0;
        var related = state.selected ? relatedSet(state.selected) : new Set();
        for (var i = win.first; i < win.last; i++) drawRow(i, list[i], related);
        updateControls();
      }

      // Wheel, drag and key events can arrive faster than the screen redraws: draw once per frame.
      var frame = 0;
      function renderSoon() {
        if (frame) return;
        frame = requestAnimationFrame(function () {
          frame = 0;
          render();
        });
      }

      function panBy(dx) {
        tx += dx;
        render();
      }

      function zoomBy(factor, anchorX) {
        var anchor = anchorX === undefined ? viewWidth() / 2 : anchorX;
        var yearAt = (anchor - tx) / pxPerYear + bounds.min;
        pxPerYear = Math.min(200, Math.max(1, pxPerYear * factor));
        tx = anchor - (yearAt - bounds.min) * pxPerYear;
        render();
      }

      function centerOnYear(year) {
        tx = viewWidth() / 2 - (year - bounds.min) * pxPerYear;
        render();
      }

      function fit() {
        pxPerYear = Math.min(60, Math.max(1, (viewWidth() - 2 * PAD) / Math.max(1, bounds.max - bounds.min)));
        tx = PAD;
      }

      function updateControls() {
        var readout = $('tl-range');
        var scroll = $('timeline-scroll');
        if (!readout || !scroll || !rows().length) return;
        var vis = visibleRange(tx, pxPerYear, bounds.min, viewWidth());
        readout.textContent = Math.round(vis.from) + ' – ' + Math.round(vis.to) +
          '  ·  ' + Math.round(vis.to - vis.from) + ' years in view';
        var geo = thumbGeometry(totalRange(), vis);
        var thumb = scroll.firstChild;
        thumb.style.left = (geo.left * 100) + '%';
        thumb.style.width = (geo.width * 100) + '%';
      }

      function button(id, label, title, handler) {
        var b = document.createElement('button');
        b.type = 'button';
        b.id = id;
        b.textContent = label;
        b.title = title;
        b.setAttribute('aria-label', title);
        b.addEventListener('click', handler);
        return b;
      }

      function header() {
        tlHead.textContent = '';
        var h = document.createElement('h2');
        h.textContent = 'Family timeline';
        tlHead.appendChild(h);
        var controls = document.createElement('span');
        controls.className = 'tl-controls';
        controls.appendChild(button('tl-left', '◀', 'Earlier (←)', function () { panBy(viewWidth() * 0.25); }));
        controls.appendChild(button('tl-right', '▶', 'Later (→)', function () { panBy(-viewWidth() * 0.25); }));
        controls.appendChild(button('tl-zoom-out', '−', 'Zoom out (-)', function () { zoomBy(1 / 1.4); }));
        controls.appendChild(button('tl-zoom-in', '+', 'Zoom in (+)', function () { zoomBy(1.4); }));
        controls.appendChild(button('tl-fit', 'Fit', 'Fit everything (0)', function () {
          fit();
          render();
        }));
        var readout = document.createElement('span');
        readout.id = 'tl-range';
        readout.className = 'hint';
        controls.appendChild(readout);
        tlHead.appendChild(controls);
        undated.hidden = !state.timeline.undated.length;
        if (!undated.hidden) {
          undated.textContent = '';
          var summary = document.createElement('summary');
          summary.textContent = state.timeline.undated.length + ' people have no dated events';
          undated.appendChild(summary);
          var ul = document.createElement('ul');
          state.timeline.undated.forEach(function (pid) {
            var li = document.createElement('li');
            li.appendChild(link(routeHash('timeline', pid), state.timeline.people[pid].name));
            ul.appendChild(li);
          });
          undated.appendChild(ul);
        }
      }

      function scrollToRow(index) {
        var top = index * ROW_H, view = viewHeight();
        if (top >= rowsBox.scrollTop && top + ROW_H <= rowsBox.scrollTop + view) return;
        rowsBox.scrollTop = Math.max(0, top - (view - ROW_H) / 2);
      }

      function selectRow(id) {
        history.replaceState(null, '', routeHash('timeline', id));
        showPanel(id);
        render();
      }

      function prepare() {
        var d = new Date();
        nowYear = yearPosition({ year: d.getFullYear(), month: d.getMonth() + 1, day: d.getDate() });
        bounds = axisBounds(state.timeline.range.min, nowYear);
        drawnKey = '';
        rowIndex = new Map();
        rows().forEach(function (id, i) { rowIndex.set(id, i); });
        marks = new Map();
        state.timeline.events.forEach(function (ev) {
          if (ev.type !== 'marriage' && ev.type !== 'partnership' && ev.type !== 'divorce' && ev.type !== 'fact') return;
          ev.people.forEach(function (pid) {
            if (!marks.has(pid)) marks.set(pid, []);
            marks.get(pid).push(ev);
          });
        });
      }

      function show(id) {
        focus = id;
        if (!id) {
          // an address naming nobody: nobody is selected
          hidePanel();
        }
        if (!state.timeline) {
          if (loading) return;
          loading = Promise.all([
            fetch(ROOT + 'timeline.json').then(function (r) { return r.json(); }),
            state.index ? Promise.resolve(state.index) : fetch(ROOT + 'index.json').then(function (r) { return r.json(); })
          ]).then(function (loaded) {
            state.timeline = loaded[0];
            if (!state.index) {
              state.index = loaded[1];
              state.index.forEach(function (p) { people.set(p.id, p); });
            }
            return true;
          }, function () {
            tlHead.textContent = 'Could not load the timeline data.';
            return false;
          }).then(function (ok) {
            loading = null;
            if (ok) show(focus); // outside the handler above, so a fault in drawing is not reported as a failed load
          });
          return;
        }
        if (focus && !hasOwn(state.timeline.people, focus)) {
          tlHead.textContent = 'No such person: ' + focus;
          ready = false;
          hidePanel();
          drawnKey = ''; // the rows of whoever was shown before are gone, not left selected
          gridLayer.textContent = '';
          rowLayer.textContent = '';
          return;
        }
        prepare();
        header();
        var empty = !rows().length;
        emptyEl.hidden = !empty;
        bodyEl.hidden = empty;
        $('timeline-scroll').hidden = empty;
        tlHead.querySelector('.tl-controls').hidden = empty;
        ready = !empty;
        if (empty) {
          if (focus) showPanel(focus);
          return;
        }
        if (!shown) {
          fit();
          shown = true;
        }
        if (focus) {
          state.selected = focus;
          var at = rowIndex.get(focus);
          if (at !== undefined) scrollToRow(at);
          else undated.open = true;
          showPanel(focus);
        }
        render();
      }
      var shown = false;

      function refresh() {
        if (state.view === 'timeline' && state.timeline) render();
      }

      rowsBox.addEventListener('pointerdown', function (e) {
        if (e.offsetX >= rowsBox.clientWidth && e.target === rowsBox) return; // the scrollbar is the browser's
        drag = { x: e.clientX, y: e.clientY, tx: tx, top: rowsBox.scrollTop };
        moved = false;
      });
      rowsBox.addEventListener('scroll', renderSoon, { passive: true });
      window.addEventListener('pointermove', function (e) {
        if (!drag || state.view !== 'timeline') return;
        var dx = e.clientX - drag.x, dy = e.clientY - drag.y;
        if (Math.abs(dx) + Math.abs(dy) > 4) moved = true;
        tx = drag.tx + dx;
        if (e.pointerType === 'mouse') rowsBox.scrollTop = drag.top - dy; // touch scrolls natively
        renderSoon();
      });
      function endDrag() {
        drag = null;
        setTimeout(function () { moved = false; }, 0);
      }
      window.addEventListener('pointerup', endDrag);
      window.addEventListener('pointercancel', endDrag);
      rowsBox.addEventListener('click', function () {
        if (!moved && !panel.hidden) closePanel();
      });
      // Only zoom and sideways movement are ours; a plain vertical wheel is left to the browser to scroll the rows.
      bodyEl.addEventListener('wheel', function (e) {
        var dy = wheelPixels(e.deltaY, e.deltaMode, viewHeight());
        var dx = wheelPixels(e.deltaX, e.deltaMode, viewWidth());
        var px = e.clientX - rowsBox.getBoundingClientRect().left;
        if (e.ctrlKey || e.metaKey) {
          e.preventDefault();
          zoomBy(Math.exp(-dy * 0.01), px); // pinch / Ctrl+wheel
        } else if (e.shiftKey || Math.abs(dx) > Math.abs(dy)) {
          e.preventDefault();
          panBy(-(dx || dy)); // sideways swipe / Shift+wheel
        }
      }, { passive: false });

      document.addEventListener('keydown', function (e) {
        if (state.view !== 'timeline' || e.altKey || e.ctrlKey || e.metaKey) return;
        // not while the panel, the search or the site header has focus: their own keys come first
        if (!ownsKeys(e.target, tlSection, document)) return;
        var handled = true;
        if (e.key === 'ArrowLeft') panBy(viewWidth() * 0.2);
        else if (e.key === 'ArrowRight') panBy(-viewWidth() * 0.2);
        else if (e.key === 'ArrowUp') rowsBox.scrollTop -= ROW_H * 3;
        else if (e.key === 'ArrowDown') rowsBox.scrollTop += ROW_H * 3;
        else if (e.key === '+' || e.key === '=') zoomBy(1.4);
        else if (e.key === '-' || e.key === '_') zoomBy(1 / 1.4);
        else if (e.key === 'Home') centerOnYear(bounds.min + (viewWidth() / 2) / pxPerYear);
        else if (e.key === 'End') centerOnYear(bounds.max - (viewWidth() / 2) / pxPerYear);
        else if (e.key === '0') {
          fit();
          render();
        } else handled = false;
        if (handled) e.preventDefault();
      });

      // scrollbar: click or drag the track to move along the timeline
      var scrollEl = $('timeline-scroll');
      var scrollDrag = false;
      function scrollTo(e) {
        var rect = scrollEl.getBoundingClientRect();
        var frac = Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width));
        centerOnYear(bounds.min + frac * (bounds.max - bounds.min));
      }
      scrollEl.addEventListener('pointerdown', function (e) {
        scrollDrag = true;
        scrollTo(e);
      });
      window.addEventListener('pointermove', function (e) { if (scrollDrag) scrollTo(e); });
      window.addEventListener('pointerup', function () { scrollDrag = false; });
      window.addEventListener('resize', function () { refresh(); });

      return { show: show, refresh: refresh };
    })();

    // ---------------------------------------------------------------- search

    // The search is a combobox: the list is its listbox, the arrow keys move through it and Enter picks.
    var shownPeople = [];
    var activeResult = -1;

    function setActive(i) {
      activeResult = i;
      Array.prototype.forEach.call(results.children, function (li, j) { li.setAttribute('aria-selected', String(j === i)); });
      var li = i >= 0 ? results.children[i] : null;
      if (li) {
        search.setAttribute('aria-activedescendant', li.id);
        if (li.scrollIntoView) li.scrollIntoView({ block: 'nearest' });
      } else {
        search.removeAttribute('aria-activedescendant');
      }
    }

    function closeResults() {
      results.hidden = true;
      search.setAttribute('aria-expanded', 'false');
      setActive(-1);
    }

    // `fromKeyboard`: only a pick made with the keyboard carries focus into the panel; a click leaves it where it is
    function pick(p, fromKeyboard) {
      closeResults();
      search.value = '';
      if (fromKeyboard) wantFocus = function () { search.focus(); };
      if (state.view === 'focus' && tree.has(p.id)) tree.select(p.id, true, false);
      else go(state.view, p.id);
    }

    function showResults(query) {
      results.textContent = '';
      shownPeople = searchPeople(state.index, query, root.croniclSite && root.croniclSite.matches, 10);
      shownPeople.forEach(function (p, i) {
        var li = document.createElement('li');
        li.id = 'result-' + i;
        li.setAttribute('role', 'option');
        li.setAttribute('aria-selected', 'false');
        li.textContent = p.name + (p.years ? ' (' + p.years + ')' : '');
        // keep focus in the search box, so it does not blur and close the list before the click lands
        li.addEventListener('mousedown', function (e) { e.preventDefault(); });
        li.addEventListener('click', function (e) { pick(p, e.detail === 0); }); // detail 0: a screen reader's activation, not a pointer
        results.appendChild(li);
      });
      activeResult = -1;
      search.removeAttribute('aria-activedescendant');
      results.hidden = !shownPeople.length;
      search.setAttribute('aria-expanded', String(!results.hidden));
    }
    search.addEventListener('input', function () { showResults(search.value); });
    search.addEventListener('keydown', function (e) {
      var open = !results.hidden && shownPeople.length > 0;
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        if (!open) return;
        e.preventDefault();
        setActive(stepActive(activeResult, e.key === 'ArrowDown' ? 1 : -1, shownPeople.length));
      } else if (e.key === 'Enter') {
        if (!open || e.isComposing) return; // Enter that ends an input-method composition is not a pick
        e.preventDefault();
        pick(shownPeople[activeResult >= 0 ? activeResult : 0], true);
      } else if (e.key === 'Escape') {
        if (!open) return;
        e.preventDefault();
        e.stopPropagation(); // close the list, not the panel
        closeResults();
      }
    });
    search.addEventListener('blur', closeResults);
    search.addEventListener('focus', function () {
      if (!state.index && PAGE === 'tree') tree.ensure();
    });

    window.addEventListener('hashchange', route);
    if (PAGE === 'timeline') route();
    else tree.ensure();
  }

  var api = {
    buildGrid: buildGrid,
    queryGrid: queryGrid,
    boundsOf: boundsOf,
    wrapName: wrapName,
    parseRoute: parseRoute,
    pageUrl: pageUrl,
    visibleRange: visibleRange,
    spanBar: spanBar,
    barRect: barRect,
    axisBounds: axisBounds,
    rowWindow: rowWindow,
    nodeTextBox: nodeTextBox,
    wheelPixels: wheelPixels,
    initialView: initialView,
    lodFor: lodFor,
    zoomAt: zoomAt,
    legendEnds: legendEnds,
    thumbGeometry: thumbGeometry,
    routeHash: routeHash,
    yearPosition: yearPosition,
    relatedFor: relatedFor,
    relationNote: relationNote,
    legendFor: legendFor,
    lineageFor: lineageFor,
    lineageShade: lineageShade,
    generationLabel: generationLabel,
    hasOwn: hasOwn,
    searchPeople: searchPeople,
    resolveRef: resolveRef,
    arrowPan: arrowPan,
    stepActive: stepActive,
    nodeLabel: nodeLabel,
    ownsKeys: ownsKeys
  };
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  } else if (typeof document !== 'undefined') {
    root.croniclViewer = api;
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
  }
})(typeof window !== 'undefined' ? window : this);
