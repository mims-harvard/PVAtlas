/* One episode of PVAtlas, animated.

   The page used to open with a paragraph. A reader had to finish it before
   knowing what the environment is. This draws the same sentence instead: a
   case arrives, the case fixes the date and the region, the agent takes one
   of nine actions, records come back carrying their source, and the ones
   dated after the case never arrive.

   Nothing here is a live query. The record lines are shapes, not documents:
   they carry a reference identifier and a year, which is what the mechanism
   is about, and no document text.                                          */
(function () {
  var host = document.getElementById('hero-svg');
  var btn = document.getElementById('hero-play');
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

  /* The nine actions, in the order they are grouped in configs/tools.yaml.
     `gated` is whether the source carries a per-record date the cutoff can
     be applied to -- the honest half of the date rule. */
  var ACTIONS = [
    { n: 'PV guideline',      c: IND, g: 1, basis: 'publication year',
      keep: ['[G_…] seriousness criteria · 1994', '[G_…] causality criteria · 2005'],
      drop: '[G_…] revision · 2022' },
    { n: 'Clinical guideline', c: IND, g: 1, basis: 'publication year',
      keep: ['[G_…] disease management · 2019', '[G_…] treatment pathway · 2016'],
      drop: '[G_…] update · 2023' },
    { n: 'Drug label',        c: SKY, g: 1, basis: 'effective date of the version',
      keep: ['[L_…] adverse reactions · in force 2020-11', '[L_…] warnings · in force 2020-11'],
      drop: '[L_…] revision · 2023-05' },
    { n: 'Pharmacology',      c: SKY, g: 0, basis: 'nothing — one snapshot',
      keep: ['[K_…] target', '[K_…] pathway'], drop: null },
    { n: 'Adverse effects',   c: SKY, g: 0, basis: 'nothing — one snapshot',
      keep: ['[K_…] drug–event association', '[K_…] association'], drop: null },
    { n: 'Interactions',      c: SKY, g: 0, basis: 'nothing — one snapshot',
      keep: ['[K_…] drug–drug relation', '[L_…] interactions · in force 2020-11'], drop: null },
    { n: 'Class safety',      c: SKY, g: 0, basis: 'nothing — one snapshot',
      keep: ['[K_…] same event, other drugs of the class', '[K_…] class node'], drop: null },
    { n: 'FAERS',             c: VIO, g: 1, basis: 'receipt date of the report',
      keep: ['[F_…] reports received to 2021-03-04', '[F_…] the four counts'],
      drop: '[F_…] reports received later' },
    { n: 'MedDRA',            c: TEA, g: 0, basis: 'nothing — a dictionary at one version',
      keep: ['[M_…] term → HLT → HLGT → SOC'], drop: null }
  ];

  /* ── layout ──────────────────────────────────────────────────────────
     Four stations across, the answer underneath. Every number below is a
     coordinate in the viewBox, so the drawing scales with the card.      */
  var CASE = { x: 12, y: 54, w: 150, h: 118 };
  var GATE = { x: 196, w: 126, h: 34, y1: 80, y2: 126 };
  var CHIP = { x: 356, w: 106, h: 34, gx: 8, gy: 10, y: 50 };
  var REC = { x: 726, w: 262, h: 34, y: 50, gy: 10 };
  var ANS = { x: 12, y: 206, w: 976, h: 42 };

  function chipXY(i) {
    return { x: CHIP.x + (i % 3) * (CHIP.w + CHIP.gx),
             y: CHIP.y + Math.floor(i / 3) * (CHIP.h + CHIP.gy) };
  }

  /* ── the parts that never move ───────────────────────────────────── */
  s('rect', { class: 'h-card', x: CASE.x, y: CASE.y, width: CASE.w, height: CASE.h, rx: 10 });
  txt(CASE.x + 14, CASE.y + 24, 'Case safety report', 'h-t h-t-head');
  txt(CASE.x + 14, CASE.y + 46, 'United States', 'h-t h-t-body');
  txt(CASE.x + 14, CASE.y + 64, '4 March 2021', 'h-t h-t-body');
  txt(CASE.x + 14, CASE.y + 90, 'one suspect drug', 'h-t h-t-dim');
  txt(CASE.x + 14, CASE.y + 106, 'one reaction', 'h-t h-t-dim');
  var caseGlow = s('rect', { class: 'h-glow', x: CASE.x, y: CASE.y, width: CASE.w,
                             height: CASE.h, rx: 10, opacity: 0 });

  txt(GATE.x, 46, 'RULES OF THE EPISODE', 'h-t h-t-cap');
  function gate(y, label) {
    var g = s('g', {});
    s('rect', { class: 'h-gate', x: GATE.x, y: y, width: GATE.w, height: GATE.h, rx: 17 }, g);
    var t = txt(GATE.x + GATE.w / 2, y + 22, label, 'h-t h-t-gate', g,
                { 'text-anchor': 'middle' });
    return { g: g, lit: s('rect', { class: 'h-gate-lit', x: GATE.x, y: y, width: GATE.w,
                                    height: GATE.h, rx: 17, opacity: 0 }, g), t: t };
  }
  var gDate = gate(GATE.y1, 'date ≤ 2021-03-04');
  var gReg = gate(GATE.y2, 'region US + global');

  txt(CHIP.x, 40, 'NINE QUERY ACTIONS', 'h-t h-t-cap');
  var chips = ACTIONS.map(function (a, i) {
    var p = chipXY(i), g = s('g', {});
    var r = s('rect', { class: 'h-chip', x: p.x, y: p.y, width: CHIP.w, height: CHIP.h, rx: 8 }, g);
    var t = txt(p.x + CHIP.w / 2, p.y + 21, a.n, 'h-t h-t-chip', g, { 'text-anchor': 'middle' });
    return { r: r, t: t, x: p.x, y: p.y };
  });

  txt(REC.x, 40, 'WHAT COMES BACK', 'h-t h-t-cap');
  var recs = [0, 1, 2].map(function (i) {
    var y = REC.y + i * (REC.h + REC.gy), g = s('g', { opacity: 0 });
    var r = s('rect', { class: 'h-rec', x: REC.x, y: y, width: REC.w, height: REC.h, rx: 8 }, g);
    var t = txt(REC.x + 12, y + 21, '', 'h-t h-t-rec', g);
    /* the strike covers the record line only -- the tag beside it has to stay
       readable */
    var strike = s('line', { class: 'h-strike', x1: REC.x + 10, x2: REC.x + 136,
                             y1: y + 17, y2: y + 17, opacity: 0 }, g);
    return { g: g, r: r, t: t, strike: strike, y: y };
  });
  var basisT = txt(REC.x, REC.y + 3 * (REC.h + REC.gy) + 14, '', 'h-t h-t-basis');

  /* the arrows between the stations */
  function arrow(x1, x2, y) {
    return s('path', { class: 'h-arrow', d: 'M' + x1 + ',' + y + ' L' + x2 + ',' + y });
  }
  arrow(CASE.x + CASE.w + 8, GATE.x - 8, 113);
  arrow(GATE.x + GATE.w + 8, CHIP.x - 8, 113);
  arrow(CHIP.x + 3 * CHIP.w + 2 * CHIP.gx + 8, REC.x - 8, 113);

  s('rect', { class: 'h-ans', x: ANS.x, y: ANS.y, width: ANS.w, height: ANS.h, rx: 10 });
  txt(ANS.x + 16, ANS.y + 27, 'Every step of the answer carries the record it rests on',
      'h-t h-t-ans');
  var citeHost = s('g', {});
  var pulse = s('circle', { class: 'h-pulse', cx: 0, cy: 0, r: 4, opacity: 0 });

  /* ── the sequence ────────────────────────────────────────────────── */
  var token = 0, playing = false, idx = 0;
  var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  function wait(ms, my) {
    return new Promise(function (res, rej) {
      setTimeout(function () { my === token ? res() : rej(0); }, ms);
    });
  }
  function fly(x1, y1, x2, y2, ms, my) {
    pulse.setAttribute('cx', x1); pulse.setAttribute('cy', y1);
    pulse.setAttribute('opacity', 1);
    var a = pulse.animate(
      [{ transform: 'translate(0,0)' },
       { transform: 'translate(' + (x2 - x1) + 'px,' + (y2 - y1) + 'px)' }],
      { duration: ms, easing: 'cubic-bezier(.35,0,.3,1)', fill: 'forwards' });
    return wait(ms, my).then(function () { a.cancel(); pulse.setAttribute('opacity', 0); });
  }
  function clear() {
    caseGlow.setAttribute('opacity', 0);
    [gDate, gReg].forEach(function (g) { g.lit.setAttribute('opacity', 0); });
    chips.forEach(function (c) { c.r.classList.remove('lit'); c.t.classList.remove('lit'); });
    recs.forEach(function (r) {
      r.g.setAttribute('opacity', 0); r.r.classList.remove('dropped');
      r.t.classList.remove('dropped'); r.strike.setAttribute('opacity', 0);
    });
    basisT.textContent = '';
    citeHost.innerHTML = '';
    pulse.setAttribute('opacity', 0);
  }

  function dropTag(r) {
    txt(REC.x + REC.w - 10, r.y + 21, 'dated after the case', 'h-t h-t-drop', citeHost,
        { 'text-anchor': 'end' });
  }

  function cite(label, color, n) {
    var x = ANS.x + 470 + n * 92, y = ANS.y + 12;
    var g = s('g', { class: 'h-cite-in' }, citeHost);
    s('rect', { x: x, y: y, width: 84, height: 21, rx: 10, fill: color, 'fill-opacity': .14,
                stroke: color, 'stroke-opacity': .5, 'stroke-width': 1 }, g);
    txt(x + 42, y + 15, label, 'h-t h-t-cite', g, { 'text-anchor': 'middle', fill: color });
  }

  function turn(my) {
    clear();
    var a = ACTIONS[idx], c = chips[idx];
    caseGlow.setAttribute('opacity', 1);

    return wait(520, my)
      .then(function () { return fly(CASE.x + CASE.w, 113, GATE.x, 113, 420, my); })
      .then(function () {
        gDate.lit.setAttribute('opacity', 1);
        return wait(300, my);
      }).then(function () {
        gReg.lit.setAttribute('opacity', 1);
        return wait(420, my);
      }).then(function () {
        return fly(GATE.x + GATE.w, 113, c.x, c.y + CHIP.h / 2, 420, my);
      }).then(function () {
        c.r.classList.add('lit'); c.t.classList.add('lit');
        c.r.style.stroke = a.c; c.r.style.fill = a.c;
        return wait(460, my);
      }).then(function () {
        basisT.textContent = 'cutoff applied to: ' + a.basis;
        var lines = a.keep.concat(a.drop ? [a.drop] : []);
        return lines.reduce(function (p, line, i) {
          return p.then(function () {
            var r = recs[i], dropped = a.drop && i === a.keep.length;
            r.t.textContent = line;
            r.g.setAttribute('opacity', 1);
            r.g.classList.remove('h-rec-in'); void r.g.getBBox(); r.g.classList.add('h-rec-in');
            if (dropped) {
              r.r.classList.add('dropped'); r.t.classList.add('dropped');
              r.strike.setAttribute('opacity', 1);
            } else {
              r.r.style.stroke = a.c;
            }
            return wait(dropped ? 620 : 380, my);
          });
        }, Promise.resolve());
      }).then(function () {
        if (a.drop) dropTag(recs[a.keep.length]);
        return wait(260, my);
      }).then(function () {
        a.keep.forEach(function (line, i) {
          cite(line.slice(0, line.indexOf(']') + 1), a.c, i);
        });
        return wait(1700, my);
      }).then(function () {
        c.r.style.stroke = ''; c.r.style.fill = '';
        idx = (idx + 1) % ACTIONS.length;
      });
  }

  function rest() {
    /* what the drawing says when it is not moving */
    clear(); idx = 0;
    var a = ACTIONS[0], c = chips[0];
    caseGlow.setAttribute('opacity', 1);
    gDate.lit.setAttribute('opacity', 1); gReg.lit.setAttribute('opacity', 1);
    c.r.classList.add('lit'); c.t.classList.add('lit');
    c.r.style.stroke = a.c; c.r.style.fill = a.c;
    basisT.textContent = 'cutoff applied to: ' + a.basis;
    a.keep.concat([a.drop]).forEach(function (line, i) {
      var r = recs[i];
      r.t.textContent = line; r.g.setAttribute('opacity', 1);
      if (i === a.keep.length) {
        r.r.classList.add('dropped'); r.t.classList.add('dropped');
        r.strike.setAttribute('opacity', 1); dropTag(r);
      } else { r.r.style.stroke = a.c; }
    });
    a.keep.forEach(function (line, i) { cite(line.slice(0, line.indexOf(']') + 1), a.c, i); });
  }

  function ui() {
    if (!btn) return;
    btn.setAttribute('aria-pressed', String(playing));
    btn.textContent = playing ? 'Pause' : 'Play';
  }
  function run() {
    var my = ++token; playing = true; ui();
    (function next() { turn(my).then(next, function () {}); })();
  }
  function stop() { token++; playing = false; rest(); ui(); }

  if (btn) btn.addEventListener('click', function () { playing ? stop() : run(); });
  rest(); ui();

  if (reduce || !window.IntersectionObserver) return;
  var io = new IntersectionObserver(function (es) {
    es.forEach(function (e) { if (e.isIntersecting && !playing) { run(); io.disconnect(); } });
  }, { rootMargin: '0px 0px -10% 0px' });
  io.observe(host);
})();
