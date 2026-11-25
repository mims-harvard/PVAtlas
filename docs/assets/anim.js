/* Two figures that move.
 *
 * Both are built so the resting state is the finished state: the keyframes
 * start somewhere else and settle here. A reader who never sees the motion --
 * a still screenshot, a paused tab, prefers-reduced-motion -- sees the whole
 * argument anyway. That is the rule the four-panel hero broke: it cycled, so
 * any instant of it was half an idea.
 */
(function () {
  'use strict';

  var NS = 'http://www.w3.org/2000/svg';

  function el(name, attrs, parent) {
    var n = document.createElementNS(NS, name);
    Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    if (parent) parent.appendChild(n);
    return n;
  }

  function text(x, y, s, cls, parent, attrs) {
    var t = el('text', { x: x, y: y, class: cls }, parent);
    Object.keys(attrs || {}).forEach(function (k) { t.setAttribute(k, attrs[k]); });
    t.textContent = s;
    return t;
  }

  /* ── the hero: the agent and its environment ───────────────────────────
     The loop that every reader of reinforcement learning knows, with the
     environment drawn as a container with its four parts. PVigil sends an action, PVAtlas returns an
     observation, and in training it also returns a reward. Each part links to its tab. */
  var PVIGIL_ICON = '<path fill-rule="nonzero" fill="rgb(89.019775%, 94.509888%, 97.647095%)" fill-opacity="1" d="M 293.167969 292.699219 C 317.019531 292.699219 336.359375 312.035156 336.359375 335.890625 C 336.359375 359.746094 317.019531 379.085938 293.167969 379.085938 C 269.3125 379.085938 249.972656 359.746094 249.972656 335.890625 C 249.972656 312.035156 269.3125 292.699219 293.167969 292.699219 " /><path fill-rule="nonzero" fill="rgb(97.254944%, 98.431396%, 99.607849%)" fill-opacity="1" stroke-width="3" stroke-linecap="butt" stroke-linejoin="round" stroke="#20548B" stroke-miterlimit="4" d="M -0.000818742 0.00181477 L 34.693671 -11.695989 L 34.693671 -36.648175 C 34.693671 -56.140604 20.379407 -69.782175 -0.000818742 -78.7501 C -20.381045 -69.782175 -34.691397 -56.140604 -34.691397 -36.648175 L -34.691397 -11.695989 Z M -0.000818742 0.00181477 " transform="matrix(0.998785, 0, 0, -0.998785, 293.78988, 299.927594)" /><path fill="none" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" stroke="rgb(3.921509%, 23.136902%, 52.941895%)" stroke-opacity="1" stroke-miterlimit="4" d="M 0.000397481 -0.00125367 L 11.275813 -0.00125367 L 17.345687 13.253129 L 29.055224 -14.033925 L 36.861581 3.119725 L 47.702876 3.119725 " transform="matrix(0.998785, 0, 0, -0.998785, 269.968353, 338.865935)" /><path fill-rule="nonzero" fill="rgb(97.254944%, 98.431396%, 99.607849%)" fill-opacity="1" d="M 324.265625 345.148438 C 333.355469 345.148438 340.726562 351.773438 340.726562 359.945312 C 340.726562 368.117188 333.355469 374.742188 324.265625 374.742188 C 315.175781 374.742188 307.808594 368.117188 307.808594 359.945312 C 307.808594 351.773438 315.175781 345.148438 324.265625 345.148438 " /><path fill="none" stroke-width="3" stroke-linecap="butt" stroke-linejoin="miter" stroke="rgb(3.921509%, 23.136902%, 52.941895%)" stroke-opacity="1" stroke-miterlimit="4" d="M -0.00138935 0.000956804 C 9.09951 0.000956804 16.479569 -6.632101 16.479569 -14.813915 C 16.479569 -22.995729 9.09951 -29.628786 -0.00138935 -29.628786 C -9.102289 -29.628786 -16.478436 -22.995729 -16.478436 -14.813915 C -16.478436 -6.632101 -9.102289 0.000956804 -0.00138935 0.000956804 Z M -0.00138935 0.000956804 " transform="matrix(0.998785, 0, 0, -0.998785, 324.267013, 345.149393)" /><path fill="none" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" stroke="rgb(16.470337%, 60.392761%, 40.783691%)" stroke-opacity="1" stroke-miterlimit="4" d="M -0.00172614 -0.00126493 L 5.203816 -4.678822 L 14.742747 5.849592 " transform="matrix(0.998785, 0, 0, -0.998785, 316.904068, 360.529987)" />';
  function learnLoop() {
    var host = document.getElementById('loop-svg');
    if (!host) return;
    var W = 520, H = 392;
    host.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    host.setAttribute('role', 'img');
    host.setAttribute('aria-label',
      'PVigil, the agent, acts in PVAtlas, the environment. PVAtlas has four parts: records, ' +
      'actions, rules and verifiers. PVigil sends an action to PVAtlas. PVAtlas returns an ' +
      'observation and, in training, a reward.');
    var still = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    var CYCLE = '15s', SEG = 1 / 3;
    function f(x) { return Math.round(x * 10000) / 10000; }
    function anim(node, attrs) {
      if (still) return;
      attrs.dur = CYCLE; attrs.repeatCount = 'indefinite';
      el('animate', attrs, node);
    }
    /* a dot that runs along a path during one part of the cycle */
    function runner(pathId, cls, t0, t1) {
      if (still) return;
      var c = el('circle', { r: 4.5, class: cls, opacity: 0 }, host);
      var m = el('animateMotion', { dur: CYCLE, repeatCount: 'indefinite', calcMode: 'linear',
                                    keyPoints: '0;0;1;1', keyTimes: '0;' + f(t0) + ';' + f(t1) + ';1' }, c);
      el('mpath', { href: '#' + pathId }, m);
      el('animate', { attributeName: 'opacity', dur: CYCLE, repeatCount: 'indefinite',
                      values: '0;0;1;1;0;0',
                      keyTimes: '0;' + f(t0) + ';' + f(t0 + 0.004) + ';' + f(t1 - 0.004) + ';' + f(t1) + ';1' }, c);
    }

    /* the environment, drawn as a container with its four parts */
    var FX = 190, FY = 26, FW = 316, FH = 304;
    el('rect', { x: FX, y: FY, width: FW, height: FH, rx: 18, fill: '#F5FAFF', stroke: '#0EA5E9', 'stroke-width': 1.6 }, host);
    var logo = el('image', { x: FX + 14, y: FY + 13, width: 26, height: 24, href: 'assets/logo-pvatlas.png' }, host);
    logo.style.mixBlendMode = 'multiply';
    var nm = text(FX + 46, FY + 31, 'PVAtlas', 'wl-name wl-env', host);
    var rl = text(FX + 112, FY + 31, 'the environment', 'wl-role', host);
    try { rl.setAttribute('x', FX + 46 + nm.getComputedTextLength() + 7); } catch (e) {}

    var PARTS = [
      { name: 'Records', sub: 'what experts consult', tab: 'records', col: '#4F46E5',
        icon: '<path d="M-9 -11h13l6 6v16h-19z" fill="#fff" stroke-width="1.8"/><path d="M-5 -1h10M-5 4h10" stroke-width="1.6"/>' },
      { name: 'Actions', sub: 'nine query actions', tab: 'actions', col: '#0EA5E9',
        icon: '<circle cx="-2" cy="-2" r="8" fill="#fff" stroke-width="1.9"/><path d="M4 4l7 7" stroke-width="2.2" stroke-linecap="round"/>' },
      { name: 'Rules', sub: 'date and region of the case', tab: 'rules', col: '#7C3AED',
        icon: '<rect x="-10" y="-9" width="20" height="19" rx="3" fill="#fff" stroke-width="1.8"/><path d="M-10 -3h20M-5 -12v5M5 -12v5" stroke-width="1.8"/>' },
      { name: 'Verifiers', sub: 'a check on each step', tab: 'verifier', col: '#0D9488',
        icon: '<circle r="11" fill="#fff" stroke-width="1.9"/><path d="M-5 0l4 4l7 -8" fill="none" stroke-width="2.1" stroke-linecap="round"/>' }
    ];
    var TW = 138, TH = 112;
    PARTS.forEach(function (p, i) {
      var x = FX + 14 + (i % 2) * (TW + 12), y = FY + 52 + Math.floor(i / 2) * (TH + 12);
      var a = el('a', { href: '#' + p.tab, 'aria-label': p.name }, host);
      var box = el('rect', { x: x, y: y, width: TW, height: TH, rx: 12, fill: '#fff', stroke: '#E2E8F0', 'stroke-width': 1.5 }, a);
      var g = el('g', { transform: 'translate(' + (x + 26) + ',' + (y + 30) + ')', stroke: p.col, fill: 'none' }, a);
      g.innerHTML = p.icon;
      text(x + 14, y + 70, p.name, 'wl-name', a, { style: 'font-size:14px;fill:#0F172A' });
      text(x + 14, y + 88, p.sub, 'wl-role', a, { style: 'font-size:9.5px' });
      /* each part lights once in every pass, after the action arrives */
      var vals = ['#E2E8F0'], keys = ['0'];
      for (var k = 0; k < 3; k++) {
        var t = k * SEG + 0.10 + i * 0.022;
        vals.push('#E2E8F0', p.col, p.col, '#E2E8F0');
        keys.push(f(t - 0.004), f(t), f(t + 0.03), f(t + 0.036));
      }
      vals.push('#E2E8F0'); keys.push('1');
      anim(box, { attributeName: 'stroke', values: vals.join(';'), keyTimes: keys.join(';') });
    });

    /* the agent */
    var ic = el('svg', { x: 22, y: 128, width: 64, height: 60, viewBox: '248 291 96 91' }, host);
    ic.innerHTML = PVIGIL_ICON;
    text(54, 208, 'PVigil', 'wl-name wl-agent', host, { 'text-anchor': 'middle' });
    text(54, 223, 'the agent', 'wl-role', host, { 'text-anchor': 'middle' });

    /* action, observation and reward */
    function head(x, y, rot, cls, parent) {
      return el('path', { d: 'M -5 -4.5 L 4 0 L -5 4.5 Z', class: 'wl-head ' + cls, transform: 'translate(' + x + ',' + y + ') rotate(' + rot + ')' }, parent || host);
    }
    el('path', { id: 'wl-p-act', d: 'M96,140 H182', class: 'wl-arc wl-act' }, host);
    head(182, 140, 0, 'wl-act');
    text(139, 131, 'action', 'wl-lab wl-act-t', host, { 'text-anchor': 'middle' });

    el('path', { id: 'wl-p-obs', d: 'M186,176 H100', class: 'wl-arc wl-obs' }, host);
    head(100, 176, 180, 'wl-obs');
    text(143, 194, 'observation', 'wl-lab wl-obs-t', host, { 'text-anchor': 'middle' });

    var rew = el('g', {}, host);
    el('path', { id: 'wl-p-rew', d: 'M186,226 H100', class: 'wl-arc wl-rew' }, rew);
    head(100, 226, 180, 'wl-rew', rew);
    text(143, 244, 'reward', 'wl-lab wl-rew-t', rew, { 'text-anchor': 'middle' });
    anim(rew, { attributeName: 'opacity', values: '1;1;0.12;0.12;1', keyTimes: '0;' + f(SEG - 0.01) + ';' + f(SEG) + ';0.99;1' });

    /* the three uses of the environment; the reward is returned only in training */
    var MODES = ['Training', 'Evaluation', 'New cases'], MW = [84, 96, 96], mx = 119;
    MODES.forEach(function (m, k) {
      var on = '#0F172A', off = '#FFFFFF';
      var r = el('rect', { x: mx, y: 348, width: MW[k], height: 28, rx: 14, fill: k === 0 ? on : off, stroke: '#CBD5E1', 'stroke-width': 1.2 }, host);
      var t = text(mx + MW[k] / 2, 366.5, m, 'wl-lab', host, { 'text-anchor': 'middle', style: 'font-size:11.5px', fill: k === 0 ? '#FFFFFF' : '#64748B' });
      var kt = '0;' + f(SEG) + ';' + f(2 * SEG);
      function seq(a, b) { return [0, 1, 2].map(function (j) { return j === k ? a : b; }).join(';'); }
      anim(r, { attributeName: 'fill', calcMode: 'discrete', values: seq(on, off), keyTimes: kt });
      anim(t, { attributeName: 'fill', calcMode: 'discrete', values: seq('#FFFFFF', '#64748B'), keyTimes: kt });
      mx += MW[k] + 8;
    });

    for (var k = 0; k < 3; k++) {
      runner('wl-p-act', 'wl-run wl-act', k * SEG + 0.02, k * SEG + 0.09);
      runner('wl-p-obs', 'wl-run wl-obs', k * SEG + 0.20, k * SEG + 0.27);
    }
    runner('wl-p-rew', 'wl-run wl-rew', 0.27, 0.32);
  }

  /* ── the verifier: how a reasoning trace is checked ─────────────────────
     Every record the episode handed back carries an identifier derived from
     its own source keys, so the same document keeps the same identifier in
     every turn. That is what makes the check below answerable at all: a
     citation either names something this episode returned, or it names
     nothing. */
  function verifier() {
    var host = document.getElementById('ver-svg');
    if (!host) return;
    var W = 960, H = 330;
    host.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    host.setAttribute('role', 'img');
    host.setAttribute('aria-label',
      'The episode returned four records, G_7, L_2, K_3 and M_1. The answer makes three ' +
      'statements. Two cite G_7 and L_2, which the episode returned, and are upheld. The ' +
      'third cites K_9, which no query in this episode returned, so the citation points at ' +
      'nothing and the statement is left unsupported.');

    var RECS = [
      { y: 70,  id: '[G_7]', what: 'guideline section' },
      { y: 112, id: '[L_2]', what: 'drug label section' },
      { y: 154, id: '[K_3]', what: 'graph relation' },
      { y: 196, id: '[M_1]', what: 'MedDRA term' }
    ];
    var CLAIMS = [
      { y: 70,  n: '1', said: 'the reaction is listed for this drug', cite: '[L_2]', to: 112, ok: true },
      { y: 140, n: '2', said: 'the event meets the seriousness criteria', cite: '[G_7]', to: 70, ok: true },
      { y: 210, n: '3', said: 'the effect is shared across the class', cite: '[K_9]', to: null, ok: false }
    ];
    var LX = 20, LW = 250, RX = 430, RW = 510;

    text(LX, 34, 'WHAT THIS EPISODE RETURNED', 'v-h', host);
    text(RX, 34, 'WHAT THE ANSWER CLAIMS', 'v-h', host);

    RECS.forEach(function (r) {
      var g = el('g', { class: 'v-rec', 'data-id': r.id }, host);
      el('rect', { x: LX, y: r.y - 15, width: LW, height: 30, rx: 7, class: 'v-recbox' }, g);
      text(LX + 12, r.y + 5, r.id, 'v-id', g);
      text(LX + 72, r.y + 5, r.what, 'v-what', g);
    });

    CLAIMS.forEach(function (c, i) {
      var g = el('g', { class: 'v-claim' + (c.ok ? '' : ' v-bad'),
                        style: 'animation-delay:' + (0.5 + i * 1.05) + 's' }, host);

      el('rect', { x: RX, y: c.y - 24, width: RW, height: 56, rx: 9, class: 'v-claimbox' }, g);
      el('circle', { cx: RX + 22, cy: c.y - 2, r: 10, class: 'v-n' }, g);
      text(RX + 22, c.y + 2, c.n, 'v-nt', g, { 'text-anchor': 'middle' });
      text(RX + 42, c.y + 2, c.said, 'v-said', g);
      text(RX + 42, c.y + 22, 'cites ' + c.cite, 'v-cite', g);

      // the connector, drawn from the claim back to the record it names
      if (c.ok) {
        var y2 = c.to;
        el('path', { d: 'M' + RX + ',' + (c.y - 2) + ' C' + (RX - 70) + ',' + (c.y - 2) +
                        ' ' + (LX + LW + 70) + ',' + y2 + ' ' + (LX + LW) + ',' + y2,
                     class: 'v-link' }, g);
        text(RX + RW - 14, c.y + 2, 'returned', 'v-ok', g, { 'text-anchor': 'end' });
        text(RX + RW - 14, c.y + 22, 'citation upheld', 'v-okdim', g, { 'text-anchor': 'end' });
      } else {
        el('path', { d: 'M' + RX + ',' + (c.y - 2) + ' C' + (RX - 60) + ',' + (c.y - 2) +
                        ' ' + (RX - 90) + ',' + (c.y - 2) + ' ' + (RX - 108) + ',' + (c.y - 2),
                     class: 'v-link v-link-dead' }, g);
        text(RX - 116, c.y + 2, '?', 'v-q', g, { 'text-anchor': 'end' });
        text(RX + RW - 14, c.y + 2, 'never returned', 'v-no', g, { 'text-anchor': 'end' });
        text(RX + RW - 14, c.y + 22, 'points at nothing', 'v-nodim', g, { 'text-anchor': 'end' });
      }
    });

    // what the first check produces
    var gy = H - 42;
    el('rect', { x: RX, y: gy - 20, width: RW, height: 34, rx: 8, class: 'v-gate' }, host);
    text(RX + 16, gy + 2, 'g_valid  =  2 / 3', 'v-gval', host);
    text(RX + RW - 14, gy + 2, 'attached identifiers that were returned', 'v-gsub', host,
         { 'text-anchor': 'end' });
    text(LX, H - 8,
         'A citation can only name what this episode actually returned.', 'v-foot', host);
  }

  /* ── the second and third checks ────────────────────────────────────────
     Eight scores, each in [0,1], whose names and weights are the paper's.
     Five ask whether the attached records support the reasoning steps, two
     ask how much of the trace leads to the answer, and the eighth looks at
     the queries themselves. Their weighted mean is P. */
  function scores() {
    var host = document.getElementById('sc-svg');
    if (!host) return;
    var W = 960, H = 360;
    host.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    host.setAttribute('role', 'img');
    host.setAttribute('aria-label',
      'The second check scores whether the attached records support the reasoning steps, ' +
      'with five scores: coherence at weight 0.6, record use 0.6, record relevance 0.5, ' +
      'attachment breadth 0.25 and source diversity 0.1. The third check scores how much of ' +
      'the reasoning trace leads to the answer, with step support at 0.8 and process order ' +
      'at 1.0, and an eighth score, query quality at 0.2, checks the queries. The weighted ' +
      'mean of the eight scores is P, which is scaled by the correctness gate 0.3 plus 0.7 ' +
      'times s_correct.');

    var GROUPS = [
      { x: 20, w: 440, head: 'CHECK 2', q: 'Does the record support its step?',
        rows: [['Coherence', 0.6, 'step matches its attached records'],
               ['Record use', 0.6, 'attaches the useful records it got back'],
               ['Record relevance', 0.5, 'returned records bear on the task'],
               ['Attachment breadth', 0.25, 'not the same record on every step'],
               ['Source diversity', 0.1, 'more than one kind of source']] },
      { x: 500, w: 440, head: 'CHECK 3', q: 'Does the trace lead to the answer?',
        rows: [['Step support', 0.8, 'each step supports the final answer'],
               ['Process order', 1.0, 'query, then reason, then answer'],
               ['Query quality', 0.2, 'queries are specific and well formed']] }
    ];
    var MAXW = 1.0, BAR = 128;

    GROUPS.forEach(function (g, gi) {
      text(g.x, 20, g.head, 'v-h', host);
      text(g.x, 42, g.q, 'sc-q', host);
      g.rows.forEach(function (r, i) {
        var y = 76 + i * 44;
        var row = el('g', { class: 'sc-row', style: 'animation-delay:' +
                            (0.12 * (i + gi * 5)) + 's' }, host);
        text(g.x, y, r[0], 'sc-n', row);
        text(g.x, y + 15, r[2], 'sc-d', row);
        var bx = g.x + g.w - BAR - 44;
        el('rect', { x: bx, y: y - 9, width: BAR, height: 8, rx: 4, class: 'sc-track' }, row);
        el('rect', { x: bx, y: y - 9, width: BAR * (r[1] / MAXW), height: 8, rx: 4,
                     class: 'sc-fill sc-fill-' + gi }, row);
        text(g.x + g.w, y - 1, r[1].toFixed(2), 'sc-w', row, { 'text-anchor': 'end' });
      });
    });

    // what the eight become
    var by = 300;
    el('line', { x1: 20, y1: by - 22, x2: W - 20, y2: by - 22, class: 'sc-rule' }, host);
    text(20, by, 'P  =  the weighted mean of the eight scores', 'sc-sum', host);
    text(20, by + 20, 'P is scaled by the correctness gate  g_correct = 0.3 + 0.7 \u00b7 s_correct, ' +
         'so a wrong answer still earns something for well supported steps \u2014 but always ' +
         'less than a correct one.', 'sc-note', host);
  }

  /* One figure throwing must not take the others down with it: these run in
     sequence, and an undefined call here once blanked both figures that came
     after it while the page looked otherwise healthy. */
  [learnLoop, verifier, scores].forEach(function (draw) {
    try { draw(); } catch (e) {
      if (window.console) console.error('figure failed to draw:', e);
    }
  });
})();
