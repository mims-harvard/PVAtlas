/* One episode of PVAtlas, as a diagram the reader drives.

   An earlier version played the episode on a loop. It moved while you were
   trying to read it. This draws the whole episode at rest -- the case, the
   two rules it fixes, the nine actions, and what the chosen one returns --
   and the only thing that changes anything is picking an action.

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

  var ACTIONS = [
    { n: 'PV guideline',       c: IND, ref: '[G_…]', basis: 'publication year of the guideline',
      keep: ['[G_…] seriousness criteria · 1994', '[G_…] causality criteria · 2005'],
      drop: '[G_…] revision · 2022' },
    { n: 'Clinical guideline', c: IND, ref: '[G_…]', basis: 'publication year of the guideline',
      keep: ['[G_…] disease management · 2019', '[G_…] treatment pathway · 2016'],
      drop: '[G_…] update · 2023' },
    { n: 'Drug label',         c: SKY, ref: '[L_…]', basis: 'effective date of the label version',
      keep: ['[L_…] adverse reactions · in force 2020-11', '[L_…] warnings · in force 2020-11'],
      drop: '[L_…] revision · 2023-05' },
    { n: 'Pharmacology',       c: SKY, ref: '[L_…] [K_…]', basis: 'nothing — one graph snapshot',
      keep: ['[K_…] target', '[K_…] pathway'], drop: null },
    { n: 'Adverse effects',    c: SKY, ref: '[K_…]', basis: 'nothing — one graph snapshot',
      keep: ['[K_…] drug–event association', '[K_…] association'], drop: null },
    { n: 'Interactions',       c: SKY, ref: '[K_…]',
      basis: 'the label passage only — the graph has no date',
      keep: ['[K_…] drug–drug relation', '[L_…] interactions · in force 2020-11'], drop: null },
    { n: 'Class safety',       c: SKY, ref: '[K_…]', basis: 'nothing — one graph snapshot',
      keep: ['[K_…] same event, other drugs of the class', '[K_…] class node'], drop: null },
    { n: 'FAERS',              c: VIO, ref: '[F_…]', basis: 'receipt date of the report',
      keep: ['[F_…] reports received to 2021-03-04', '[F_…] the four counts'],
      drop: '[F_…] reports received later' },
    { n: 'MedDRA',             c: TEA, ref: '[M_…]',
      basis: 'nothing — a dictionary at one version',
      keep: ['[M_…] term → HLT → HLGT → SOC'], drop: null }
  ];

  /* ── layout, in viewBox units ────────────────────────────────────── */
  var CASE = { x: 16, y: 58, w: 164, h: 126 };
  var GATE = { x: 214, w: 138, h: 36, y1: 84, y2: 132 };
  var CHIP = { x: 390, w: 114, h: 38, gx: 10, gy: 11, y: 54 };
  var REC = { x: 782, w: 292, h: 38, y: 54, gy: 11 };
  var ANS = { x: 16, y: 230, w: 1058, h: 46 };
  var MID = CASE.y + CASE.h / 2;

  var defs = s('defs', {});
  var mk = s('marker', { id: 'hero-ah', viewBox: '0 0 8 8', refX: 7, refY: 4,
                         markerWidth: 6, markerHeight: 6, orient: 'auto',
                         markerUnits: 'userSpaceOnUse' }, defs);
  s('path', { d: 'M0.5,1 L7,4 L0.5,7 Z', fill: '#CBD5E1' }, mk);

  /* ── the case ────────────────────────────────────────────────────── */
  var cg = s('g', {});
  s('rect', { class: 'h-card', x: CASE.x, y: CASE.y, width: CASE.w, height: CASE.h, rx: 11 }, cg);
  s('path', { class: 'h-accent', style: 'stroke:' + VIO,
              d: 'M' + (CASE.x + 1) + ',' + (CASE.y + 14) + ' V' + (CASE.y + CASE.h - 14) }, cg);
  txt(CASE.x + 18, CASE.y + 26, 'THE CASE', 'h-t h-t-cap', cg, { fill: VIO });
  txt(CASE.x + 18, CASE.y + 50, 'Case safety report', 'h-t h-t-head', cg);
  txt(CASE.x + 18, CASE.y + 71, 'United States', 'h-t h-t-body', cg);
  txt(CASE.x + 18, CASE.y + 89, '4 March 2021', 'h-t h-t-body', cg);
  txt(CASE.x + 18, CASE.y + 110, 'one suspect drug, one reaction', 'h-t h-t-dim', cg);

  /* ── the two rules ───────────────────────────────────────────────── */
  txt(GATE.x, 46, 'RULES OF THE EPISODE', 'h-t h-t-cap');
  [[GATE.y1, 'date ≤ 2021-03-04'], [GATE.y2, 'region US + global']].forEach(function (p) {
    s('rect', { class: 'h-gate', x: GATE.x, y: p[0], width: GATE.w, height: GATE.h, rx: 18 });
    txt(GATE.x + GATE.w / 2, p[0] + 23, p[1], 'h-t h-t-gate', null, { 'text-anchor': 'middle' });
  });
  txt(GATE.x + GATE.w / 2, GATE.y2 + GATE.h + 18, 'set by the environment, not the agent',
      'h-t h-t-foot', null, { 'text-anchor': 'middle' });

  function arrow(x1, x2) {
    s('path', { class: 'h-arrow', 'marker-end': 'url(#hero-ah)',
                d: 'M' + x1 + ',' + MID + ' H' + x2 });
  }
  arrow(CASE.x + CASE.w + 10, GATE.x - 12);
  arrow(GATE.x + GATE.w + 10, CHIP.x - 12);
  arrow(CHIP.x + 3 * CHIP.w + 2 * CHIP.gx + 10, REC.x - 12);

  /* ── the nine actions ────────────────────────────────────────────── */
  txt(CHIP.x, 46, 'NINE QUERY ACTIONS', 'h-t h-t-cap');
  txt(CHIP.x + 3 * CHIP.w + 2 * CHIP.gx, 46, 'PICK ONE', 'h-t h-t-pick', null,
      { 'text-anchor': 'end' });
  var chips = ACTIONS.map(function (a, i) {
    var x = CHIP.x + (i % 3) * (CHIP.w + CHIP.gx),
        y = CHIP.y + Math.floor(i / 3) * (CHIP.h + CHIP.gy);
    var g = s('g', { class: 'h-chip-g', tabindex: 0, role: 'button', 'aria-pressed': 'false',
                     'aria-label': 'Show what the ' + a.n + ' action returns' });
    var r = s('rect', { class: 'h-chip', x: x, y: y, width: CHIP.w, height: CHIP.h, rx: 9 }, g);
    var bar = s('rect', { class: 'h-chip-bar', x: x + 1.5, y: y + 9, width: 3, height: CHIP.h - 18,
                          rx: 1.5, opacity: 0 }, g);
    var t = txt(x + CHIP.w / 2 + 2, y + 23, a.n, 'h-t h-t-chip', g, { 'text-anchor': 'middle' });
    g.addEventListener('click', function () { select(i); });
    g.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(i); }
    });
    return { g: g, r: r, t: t, bar: bar };
  });

  /* ── what comes back ─────────────────────────────────────────────── */
  var backCap = txt(REC.x, 46, 'WHAT COMES BACK', 'h-t h-t-cap');
  var recs = [0, 1, 2].map(function (i) {
    var y = REC.y + i * (REC.h + REC.gy), g = s('g', { opacity: 0 });
    var r = s('rect', { class: 'h-rec', x: REC.x, y: y, width: REC.w, height: REC.h, rx: 9 }, g);
    var bar = s('rect', { class: 'h-rec-bar', x: REC.x + 1.5, y: y + 9, width: 3,
                          height: REC.h - 18, rx: 1.5 }, g);
    var t = txt(REC.x + 16, y + 23, '', 'h-t h-t-rec', g);
    var strike = s('line', { class: 'h-strike', x1: REC.x + 14, x2: REC.x + 150,
                             y1: y + 19, y2: y + 19, opacity: 0 }, g);
    var tag = txt(REC.x + REC.w - 12, y + 23, '', 'h-t h-t-drop', g, { 'text-anchor': 'end' });
    return { g: g, r: r, bar: bar, t: t, strike: strike, tag: tag };
  });
  var basisT = txt(REC.x, REC.y + 3 * (REC.h + REC.gy) + 14, '', 'h-t h-t-basis');

  /* ── the answer ──────────────────────────────────────────────────── */
  s('rect', { class: 'h-ans', x: ANS.x, y: ANS.y, width: ANS.w, height: ANS.h, rx: 11 });
  txt(ANS.x + 20, ANS.y + 29, 'Every step of the answer carries the record it rests on',
      'h-t h-t-ans');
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

    backCap.textContent = 'WHAT ' + a.n.toUpperCase() + ' RETURNS · ' + a.ref;
    backCap.style.fill = a.c;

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
      r.g.classList.remove('h-fade');
      void r.g.getBoundingClientRect();
      r.g.classList.add('h-fade');
    });

    basisT.textContent = 'the cutoff is applied to: ' + a.basis;

    while (citeHost.firstChild) citeHost.removeChild(citeHost.firstChild);
    a.keep.forEach(function (line, k) {
      var x = ANS.x + 520 + k * 100, y = ANS.y + 14;
      var g = s('g', { class: 'h-fade' }, citeHost);
      s('rect', { x: x, y: y, width: 90, height: 22, rx: 11, fill: a.c, 'fill-opacity': .12,
                  stroke: a.c, 'stroke-opacity': .45, 'stroke-width': 1 }, g);
      txt(x + 45, y + 15, line.slice(0, line.indexOf(']') + 1), 'h-t h-t-cite', g,
          { 'text-anchor': 'middle', fill: a.c });
    });
  }

  select(0);
})();
