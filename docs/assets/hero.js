/* One episode of PVAtlas, as a diagram the reader drives.

   An earlier version played the episode on a loop. It moved while you were
   trying to read it. This draws the whole episode at rest and lets you pick
   the action: the case, the two rules it fixes, the nine actions, and what
   the chosen one returns. Only the returned records change, and they cross
   fade.

   Nothing here is a live query. The record lines are shapes, not documents:
   they carry a reference identifier and a year, which is what the mechanism
   is about, and no document text.                                          */
(function () {
  var host = document.getElementById('hero-svg');
  if (!host) return;

  var NS = 'http://www.w3.org/2000/svg';
  function s(tag, attrs, parent) {
    var e = document.createElementNS(NS, tag);
    for (var k in attrs) if (attrs[k] != null) e.setAttribute(k, attrs[k]);
    (parent || host).appendChild(e);
    return e;
  }
  function txt(x, y, str, cls, parent, extra) {
    var t = s('text', Object.assign({ x: x, y: y, class: cls || '' }, extra || {}), parent);
    t.textContent = str;
    return t;
  }

  var IND = '#4F46E5', SKY = '#0EA5E9', VIO = '#8B5CF6', TEA = '#14B8A6';

  /* The nine actions, in the order of configs/tools.yaml. `g` is whether the
     source carries a per-record date the cutoff can be applied to. */
  var ACTIONS = [
    { n: 'PV guideline',       c: IND, basis: 'publication year of the guideline',
      keep: ['[G_…] seriousness criteria · 1994', '[G_…] causality criteria · 2005'],
      drop: '[G_…] revision · 2022' },
    { n: 'Clinical guideline', c: IND, basis: 'publication year of the guideline',
      keep: ['[G_…] disease management · 2019', '[G_…] treatment pathway · 2016'],
      drop: '[G_…] update · 2023' },
    { n: 'Drug label',         c: SKY, basis: 'effective date of the label version',
      keep: ['[L_…] adverse reactions · in force 2020-11', '[L_…] warnings · in force 2020-11'],
      drop: '[L_…] revision · 2023-05' },
    { n: 'Pharmacology',       c: SKY, basis: 'nothing — one graph snapshot',
      keep: ['[K_…] target', '[K_…] pathway'], drop: null },
    { n: 'Adverse effects',    c: SKY, basis: 'nothing — one graph snapshot',
      keep: ['[K_…] drug–event association', '[K_…] association'], drop: null },
    { n: 'Interactions',       c: SKY, basis: 'the label passage only — the graph has no date',
      keep: ['[K_…] drug–drug relation', '[L_…] interactions · in force 2020-11'], drop: null },
    { n: 'Class safety',       c: SKY, basis: 'nothing — one graph snapshot',
      keep: ['[K_…] same event, other drugs of the class', '[K_…] class node'], drop: null },
    { n: 'FAERS',              c: VIO, basis: 'receipt date of the report',
      keep: ['[F_…] reports received to 2021-03-04', '[F_…] the four counts'],
      drop: '[F_…] reports received later' },
    { n: 'MedDRA',             c: TEA, basis: 'nothing — a dictionary at one version',
      keep: ['[M_…] term → HLT → HLGT → SOC'], drop: null }
  ];

  /* ── layout, in viewBox units ────────────────────────────────────── */
  var CASE = { x: 12, y: 54, w: 150, h: 118 };
  var GATE = { x: 196, w: 126, h: 34, y1: 80, y2: 126 };
  var CHIP = { x: 356, w: 106, h: 34, gx: 8, gy: 10, y: 50 };
  var REC = { x: 726, w: 262, h: 34, y: 50, gy: 10 };
  var ANS = { x: 12, y: 206, w: 976, h: 42 };

  /* ── the parts that never change ─────────────────────────────────── */
  s('rect', { class: 'h-card h-lit', x: CASE.x, y: CASE.y, width: CASE.w, height: CASE.h, rx: 10 });
  txt(CASE.x + 14, CASE.y + 24, 'Case safety report', 'h-t h-t-head');
  txt(CASE.x + 14, CASE.y + 46, 'United States', 'h-t h-t-body');
  txt(CASE.x + 14, CASE.y + 64, '4 March 2021', 'h-t h-t-body');
  txt(CASE.x + 14, CASE.y + 90, 'one suspect drug', 'h-t h-t-dim');
  txt(CASE.x + 14, CASE.y + 106, 'one reaction', 'h-t h-t-dim');

  txt(GATE.x, 46, 'RULES OF THE EPISODE', 'h-t h-t-cap');
  [[GATE.y1, 'date ≤ 2021-03-04'], [GATE.y2, 'region US + global']].forEach(function (p) {
    s('rect', { class: 'h-gate', x: GATE.x, y: p[0], width: GATE.w, height: GATE.h, rx: 17 });
    txt(GATE.x + GATE.w / 2, p[0] + 22, p[1], 'h-t h-t-gate', null, { 'text-anchor': 'middle' });
  });

  function arrow(x1, x2, y) {
    s('path', { class: 'h-arrow', d: 'M' + x1 + ',' + y + ' L' + x2 + ',' + y });
  }
  arrow(CASE.x + CASE.w + 8, GATE.x - 8, 113);
  arrow(GATE.x + GATE.w + 8, CHIP.x - 8, 113);
  arrow(CHIP.x + 3 * CHIP.w + 2 * CHIP.gx + 8, REC.x - 8, 113);

  txt(CHIP.x, 40, 'NINE QUERY ACTIONS', 'h-t h-t-cap');
  txt(CHIP.x + 3 * CHIP.w + 2 * CHIP.gx, 40, 'PICK ONE', 'h-t h-t-cap', null,
      { 'text-anchor': 'end' });
  var chips = ACTIONS.map(function (a, i) {
    var x = CHIP.x + (i % 3) * (CHIP.w + CHIP.gx),
        y = CHIP.y + Math.floor(i / 3) * (CHIP.h + CHIP.gy);
    var g = s('g', { class: 'h-chip-g', tabindex: 0, role: 'button', 'aria-pressed': 'false',
                     'aria-label': 'Show what ' + a.n + ' returns' });
    var r = s('rect', { class: 'h-chip', x: x, y: y, width: CHIP.w, height: CHIP.h, rx: 8 }, g);
    var t = txt(x + CHIP.w / 2, y + 21, a.n, 'h-t h-t-chip', g, { 'text-anchor': 'middle' });
    g.addEventListener('click', function () { select(i); });
    g.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(i); }
    });
    return { g: g, r: r, t: t };
  });

  txt(REC.x, 40, 'WHAT COMES BACK', 'h-t h-t-cap');
  var recs = [0, 1, 2].map(function (i) {
    var y = REC.y + i * (REC.h + REC.gy), g = s('g', { opacity: 0 });
    var r = s('rect', { class: 'h-rec', x: REC.x, y: y, width: REC.w, height: REC.h, rx: 8 }, g);
    var t = txt(REC.x + 12, y + 21, '', 'h-t h-t-rec', g);
    /* the strike covers the record line only, so the tag stays readable */
    var strike = s('line', { class: 'h-strike', x1: REC.x + 10, x2: REC.x + 136,
                             y1: y + 17, y2: y + 17, opacity: 0 }, g);
    var tag = txt(REC.x + REC.w - 10, y + 21, '', 'h-t h-t-drop', g, { 'text-anchor': 'end' });
    return { g: g, r: r, t: t, strike: strike, tag: tag };
  });
  var basisT = txt(REC.x, REC.y + 3 * (REC.h + REC.gy) + 14, '', 'h-t h-t-basis');

  s('rect', { class: 'h-ans', x: ANS.x, y: ANS.y, width: ANS.w, height: ANS.h, rx: 10 });
  txt(ANS.x + 16, ANS.y + 27, 'Every step of the answer carries the record it rests on',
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
      r.r.style.stroke = dropped ? '' : a.c;
      r.g.setAttribute('opacity', 1);
      r.g.classList.remove('h-fade');
      void r.g.getBBox();
      r.g.classList.add('h-fade');
    });

    basisT.textContent = 'cutoff applied to: ' + a.basis;

    while (citeHost.firstChild) citeHost.removeChild(citeHost.firstChild);
    a.keep.forEach(function (line, k) {
      var x = ANS.x + 470 + k * 92, y = ANS.y + 12;
      var g = s('g', { class: 'h-fade' }, citeHost);
      s('rect', { x: x, y: y, width: 84, height: 21, rx: 10, fill: a.c, 'fill-opacity': .14,
                  stroke: a.c, 'stroke-opacity': .5, 'stroke-width': 1 }, g);
      txt(x + 42, y + 15, line.slice(0, line.indexOf(']') + 1), 'h-t h-t-cite', g,
          { 'text-anchor': 'middle', fill: a.c });
    });
  }

  select(0);
})();
