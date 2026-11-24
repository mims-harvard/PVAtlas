/* One episode of PVAtlas.

   Four panels on a rail -- the case, the rules it fixes, the nine actions,
   what the chosen one returns -- and the answer underneath. Every piece of
   text sits inside a panel; nothing floats on the background.

   The motion is deliberate and slow: the rail flows, and the diagram walks
   through the nine actions by itself. The moment the reader takes over, by
   clicking or by tabbing to a chip, the walk stops for good and the diagram
   is theirs. prefers-reduced-motion turns all of it off.

   Nothing here is a live query. The record lines are shapes, not documents:
   they carry a reference identifier and a year, which is what the mechanism
   is about, and no document text.                                          */
(function () {
  var host = document.getElementById('hero-svg');
  if (!host) return;

  var NS = 'http://www.w3.org/2000/svg';
  function s(tag, a, p) {
    var e = document.createElementNS(NS, tag);
    for (var k in a) if (a[k] != null) e.setAttribute(k, a[k]);
    (p || host).appendChild(e);
    return e;
  }
  function txt(x, y, str, cls, p, extra) {
    var t = s('text', Object.assign({ x: x, y: y, class: cls }, extra || {}), p);
    t.textContent = str;
    return t;
  }

  var IND = '#4F46E5', SKY = '#0EA5E9', VIO = '#8B5CF6', TEA = '#14B8A6';

  /* Record lines are kept short enough to sit inside the panel with the
     "dated after the case" tag beside them. */
  var ACTIONS = [
    { n: 'PV guideline',       c: IND, ref: '[G_…]', basis: 'publication year of the guideline',
      keep: ['[G_…] seriousness criteria · 1994', '[G_…] causality criteria · 2005'],
      drop: '[G_…] revision · 2022' },
    { n: 'Clinical guideline', c: IND, ref: '[G_…]', basis: 'publication year of the guideline',
      keep: ['[G_…] disease management · 2019', '[G_…] treatment pathway · 2016'],
      drop: '[G_…] update · 2023' },
    { n: 'Drug label',         c: SKY, ref: '[L_…]', basis: 'effective date of the version',
      keep: ['[L_…] adverse reactions · 2020-11', '[L_…] warnings · 2020-11'],
      drop: '[L_…] revision · 2023-05' },
    { n: 'Pharmacology',       c: SKY, ref: '[L_…] [K_…]', basis: 'nothing — one graph snapshot',
      keep: ['[K_…] target', '[K_…] pathway'], drop: null },
    { n: 'Adverse effects',    c: SKY, ref: '[K_…]', basis: 'nothing — one graph snapshot',
      keep: ['[K_…] drug–event association', '[K_…] association'], drop: null },
    { n: 'Interactions',       c: SKY, ref: '[K_…]', basis: 'the label passage only',
      keep: ['[K_…] drug–drug relation', '[L_…] interactions · 2020-11'], drop: null },
    { n: 'Class safety',       c: SKY, ref: '[K_…]', basis: 'nothing — one graph snapshot',
      keep: ['[K_…] same event, other class drugs', '[K_…] class node'], drop: null },
    { n: 'FAERS',              c: VIO, ref: '[F_…]', basis: 'receipt date of the report',
      keep: ['[F_…] reports to 2021-03-04', '[F_…] the four counts'],
      drop: '[F_…] reports received later' },
    { n: 'MedDRA',             c: TEA, ref: '[M_…]', basis: 'a dictionary at one version',
      keep: ['[M_…] term → HLT → HLGT → SOC'], drop: null }
  ];

  /* ── the grid ────────────────────────────────────────────────────── */
  var PT = 44, PH = 216;                      /* panel top and height */
  var P1 = { x: 12,  w: 186 }, P2 = { x: 214, w: 206 },
      P3 = { x: 448, w: 390 }, P4 = { x: 866, w: 302 };
  var ANS = { x: 12, y: PT + PH + 22, w: 1156, h: 58 };
  var RAIL = PT + 86;

  var defs = s('defs', {});
  var mk = s('marker', { id: 'hero-ah', viewBox: '0 0 8 8', refX: 7, refY: 4,
                         markerWidth: 6, markerHeight: 6, orient: 'auto',
                         markerUnits: 'userSpaceOnUse' }, defs);
  s('path', { d: 'M0.5,1 L7,4 L0.5,7 Z', fill: '#CBD5E1' }, mk);

  function panel(p, title, colour) {
    var g = s('g', {});
    s('rect', { class: 'h-panel', x: p.x, y: PT, width: p.w, height: PH, rx: 13 }, g);
    s('rect', { class: 'h-panel-h', x: p.x, y: PT, width: p.w, height: 30,
                rx: 13, style: 'fill:' + colour }, g);
    s('rect', { class: 'h-panel-h', x: p.x, y: PT + 16, width: p.w, height: 14,
                style: 'fill:' + colour }, g);
    s('path', { class: 'h-panel-rule', d: 'M' + p.x + ',' + (PT + 30) + ' h' + p.w }, g);
    txt(p.x + 14, PT + 20, title, 'h-t h-t-panel', g, { fill: colour });
    return g;
  }
  panel(P1, 'THE EPISODE', VIO);
  panel(P2, 'RULES OF THE EPISODE', VIO);
  panel(P3, 'NINE QUERY ACTIONS', '#64748B');
  var p4g = panel(P4, 'WHAT COMES BACK', '#64748B');

  /* ── the rail between the panels ─────────────────────────────────── */
  [[P1.x + P1.w, P2.x], [P2.x + P2.w, P3.x], [P3.x + P3.w, P4.x]].forEach(function (seg) {
    s('path', { class: 'h-rail-bg', d: 'M' + (seg[0] + 3) + ',' + RAIL + ' H' + (seg[1] - 9) });
    s('path', { class: 'h-rail', 'marker-end': 'url(#hero-ah)',
                d: 'M' + (seg[0] + 3) + ',' + RAIL + ' H' + (seg[1] - 9) });
  });

  /* ── panel 1: the episode is opened ──────────────────────────────── */
  txt(P1.x + 14, PT + 56, 'An episode opens', 'h-t h-t-head');
  txt(P1.x + 14, PT + 80, 'region  United States', 'h-t h-t-body');
  txt(P1.x + 14, PT + 100, 'date    4 March 2021', 'h-t h-t-body');
  txt(P1.x + 14, PT + 130, 'two values, set once', 'h-t h-t-dim');
  txt(P1.x + 14, PT + 148, 'by the caller', 'h-t h-t-dim');
  txt(P1.x + 14, PT + 188, 'every answer below', 'h-t h-t-foot');
  txt(P1.x + 14, PT + 202, 'is bounded by them', 'h-t h-t-foot');

  /* ── panel 2: the two rules ──────────────────────────────────────── */
  var gates = [[PT + 50, 'date ≤ 2021-03-04'], [PT + 98, 'region US + global']]
    .map(function (p) {
      var g = s('g', {});
      var r = s('rect', { class: 'h-gate', x: P2.x + 14, y: p[0], width: P2.w - 28,
                          height: 36, rx: 18 }, g);
      txt(P2.x + P2.w / 2, p[0] + 23, p[1], 'h-t h-t-gate', g, { 'text-anchor': 'middle' });
      return r;
    });
  txt(P2.x + 14, PT + 174, 'Set by the environment,', 'h-t h-t-foot');
  txt(P2.x + 14, PT + 188, 'not by the agent. No action', 'h-t h-t-foot');
  txt(P2.x + 14, PT + 202, 'takes a date of its own.', 'h-t h-t-foot');

  /* ── panel 3: the nine actions ───────────────────────────────────── */
  var CW = 118, CH = 36, CGX = 8, CGY = 9, CX = P3.x + 13, CY = PT + 44;
  var chips = ACTIONS.map(function (a, i) {
    var x = CX + (i % 3) * (CW + CGX), y = CY + Math.floor(i / 3) * (CH + CGY);
    var g = s('g', { class: 'h-chip-g', tabindex: 0, role: 'button', 'aria-pressed': 'false',
                     'aria-label': 'Show what the ' + a.n + ' action returns' });
    var r = s('rect', { class: 'h-chip', x: x, y: y, width: CW, height: CH, rx: 9 }, g);
    var bar = s('rect', { class: 'h-chip-bar', x: x + 2, y: y + 9, width: 3, height: CH - 18,
                          rx: 1.5, opacity: 0 }, g);
    var t = txt(x + CW / 2 + 2, y + 22, a.n, 'h-t h-t-chip', g, { 'text-anchor': 'middle' });
    function take() { stopWalk(); select(i); }
    g.addEventListener('click', take);
    g.addEventListener('focus', function () { stopWalk(); });
    g.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); take(); }
    });
    return { g: g, r: r, t: t, bar: bar };
  });
  var hintT = txt(P3.x + 13, PT + 202, '', 'h-t h-t-foot');

  /* ── panel 4: what comes back ────────────────────────────────────── */
  var RW = P4.w - 26, RH = 36, RX = P4.x + 13, RY = PT + 44;
  var recs = [0, 1, 2].map(function (i) {
    var y = RY + i * (RH + 9), g = s('g', { opacity: 0 });
    s('rect', { class: 'h-rec', x: RX, y: y, width: RW, height: RH, rx: 9 }, g);
    var r = g.firstChild;
    var bar = s('rect', { class: 'h-rec-bar', x: RX + 2, y: y + 9, width: 3, height: RH - 18,
                          rx: 1.5 }, g);
    var t = txt(RX + 14, y + 22, '', 'h-t h-t-rec', g);
    var strike = s('line', { class: 'h-strike', x1: RX + 12, x2: RX + 138,
                             y1: y + 18, y2: y + 18, opacity: 0 }, g);
    var tag = txt(RX + RW - 11, y + 22, '', 'h-t h-t-drop', g, { 'text-anchor': 'end' });
    return { g: g, r: r, bar: bar, t: t, strike: strike, tag: tag };
  });
  var basisBox = s('rect', { class: 'h-basis', x: RX, y: PT + 174, width: RW, height: 34, rx: 8 },
                   p4g);
  var basisT = txt(RX + 11, PT + 189, '', 'h-t h-t-basis');
  var basisV = txt(RX + 11, PT + 202, '', 'h-t h-t-basis-v');

  /* ── the answer ──────────────────────────────────────────────────── */
  s('rect', { class: 'h-ans', x: ANS.x, y: ANS.y, width: ANS.w, height: ANS.h, rx: 12 });
  txt(ANS.x + 20, ANS.y + 25, 'THE ANSWER', 'h-t h-t-panel', null, { fill: '#64748B' });
  txt(ANS.x + 20, ANS.y + 44, 'Every step carries the record it rests on', 'h-t h-t-ans');
  var citeHost = s('g', {});

  /* ── choosing an action ──────────────────────────────────────────── */
  var cur = -1;
  function select(i) {
    if (i === cur) return;
    cur = i;
    var a = ACTIONS[i];

    chips.forEach(function (c, k) {
      var on = k === i;
      c.r.classList.toggle('lit', on);
      c.t.classList.toggle('lit', on);
      c.r.style.stroke = on ? a.c : '';
      c.r.style.fill = on ? a.c : '';
      c.bar.setAttribute('opacity', on ? 1 : 0);
      c.bar.style.fill = a.c;
      c.g.setAttribute('aria-pressed', String(on));
    });

    var lines = a.keep.concat(a.drop ? [a.drop] : []);
    recs.forEach(function (r, k) {
      var line = lines[k], dropped = a.drop && k === a.keep.length;
      if (!line) { r.g.setAttribute('opacity', 0); return; }
      r.t.textContent = line;
      r.tag.textContent = dropped ? 'dated after the case' : '';
      r.r.classList.toggle('dropped', !!dropped);
      r.t.classList.toggle('dropped', !!dropped);
      r.strike.setAttribute('opacity', dropped ? 1 : 0);
      r.bar.style.fill = dropped ? '#CBD5E1' : a.c;
      r.g.setAttribute('opacity', 1);
      r.g.style.animation = 'none';
      void r.g.getBoundingClientRect();
      r.g.style.animation = '';
      r.g.style.animationDelay = (k * 70) + 'ms';
      r.g.classList.add('h-in');
    });

    basisT.textContent = 'THE CUTOFF IS APPLIED TO';
    basisV.textContent = a.basis;
    basisBox.style.stroke = a.c;

    while (citeHost.firstChild) citeHost.removeChild(citeHost.firstChild);
    a.keep.forEach(function (line, k) {
      var x = ANS.x + 560 + k * 104, y = ANS.y + 18;
      var g = s('g', { class: 'h-in' }, citeHost);
      g.style.animationDelay = (120 + k * 70) + 'ms';
      s('rect', { x: x, y: y, width: 94, height: 24, rx: 12, fill: a.c, 'fill-opacity': .12,
                  stroke: a.c, 'stroke-opacity': .45, 'stroke-width': 1 }, g);
      txt(x + 47, y + 16, line.slice(0, line.indexOf(']') + 1), 'h-t h-t-cite', g,
          { 'text-anchor': 'middle', fill: a.c });
    });
  }

  /* ── the walk ────────────────────────────────────────────────────── */
  var reduce = window.matchMedia &&
               window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var timer = null, walking = false;
  function stopWalk() {
    if (!walking) return;
    walking = false;
    clearInterval(timer);
    host.classList.add('h-still');
    hintT.textContent = 'Pick an action to see what it returns.';
  }
  function startWalk() {
    walking = true;
    hintT.textContent = 'Cycling through the nine. Pick one to stop.';
    timer = setInterval(function () {
      if (document.hidden) return;
      select((cur + 1) % ACTIONS.length);
    }, 4200);
  }
  host.addEventListener('pointerdown', stopWalk);

  select(0);
  if (reduce) {
    host.classList.add('h-still');
    hintT.textContent = 'Pick an action to see what it returns.';
    return;
  }
  if (!window.IntersectionObserver) { startWalk(); return; }
  var io = new IntersectionObserver(function (es) {
    es.forEach(function (e) {
      if (e.isIntersecting && !walking && cur === 0) { startWalk(); io.disconnect(); }
    });
  }, { rootMargin: '0px 0px -10% 0px' });
  io.observe(host);
})();
