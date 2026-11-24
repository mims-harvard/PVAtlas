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

  /* ── the hero: PVigil learning inside PVAtlas ──────────────────────────
     Four stations, in the order an episode happens: the policy acts, the
     environment answers with records, the policy writes an answer whose steps
     attach those records, the verifiers score what was attached, and the
     reward moves the policy. Labels sit inside the loop, which is otherwise
     empty, so nothing overlaps. Only the dashes move. */
  function learnLoop() {
    var host = document.getElementById('loop-svg');
    if (!host) return;
    var W = 430, H = 286;
    host.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    host.setAttribute('role', 'img');
    host.setAttribute('aria-label',
      'A loop of four stations. PVigil, the policy, takes one of nine query actions. ' +
      'PVAtlas answers with records, each carrying a reference identifier. PVigil writes an ' +
      'answer whose reasoning steps attach those records. The verifiers check that every ' +
      'attached identifier was returned in this episode and score the trace. The reward ' +
      'updates the policy.');

    var NW = 124, NH = 50;
    var LX = 14 + NW / 2, RX = W - 14 - NW / 2;   // column centres
    var TY = 44, BY = H - 62;                      // row centres

    // the path the episode travels, clockwise from the policy
    var ring = 'M ' + LX + ' ' + TY + ' H ' + RX + ' V ' + BY + ' H ' + LX + ' Z';
    el('path', { d: ring, class: 'lp-ring' }, host);
    el('path', { d: ring, class: 'lp-flow' }, host);

    [[LX, TY, 'PVigil', 'the policy', 'lp-agent'],
     [RX, TY, 'PVAtlas', 'nine query actions', 'lp-env'],
     [RX, BY, 'Answer', 'steps, with records attached', 'lp-ans'],
     [LX, BY, 'Verifiers', 'g_valid \u00b7 eight scores', 'lp-ver']
    ].forEach(function (n) {
      var g = el('g', { class: 'lp-node ' + n[4] }, host);
      el('rect', { x: n[0] - NW / 2, y: n[1] - NH / 2, width: NW, height: NH, rx: 10,
                   class: 'lp-box' }, g);
      text(n[0], n[1] - 3, n[2], 'lp-t', g, { 'text-anchor': 'middle' });
      text(n[0], n[1] + 12, n[3], 'lp-s', g, { 'text-anchor': 'middle' });
    });

    // every label sits inside the rectangle, where nothing else is drawn
    var MX = (LX + RX) / 2, MY = (TY + BY) / 2;
    text(MX, TY + 18, 'acts \u2014 one of nine', 'lp-edge', host, { 'text-anchor': 'middle' });
    text(MX, TY + 31, 'under the conditions of practice', 'lp-edge', host,
         { 'text-anchor': 'middle' });
    text(RX - NW / 2 - 10, MY + 12, 'records come back', 'lp-edge', host,
         { 'text-anchor': 'end' });
    text(RX - NW / 2 - 10, MY + 26, '[G_7]  [L_2]', 'lp-ref', host, { 'text-anchor': 'end' });
    text(MX, BY - 14, 'scores what the answer attached', 'lp-edge', host,
         { 'text-anchor': 'middle' });
    text(LX + NW / 2 + 10, MY - 26, 'feedback on each', 'lp-edge', host);
    text(LX + NW / 2 + 10, MY - 12, 'reasoning step', 'lp-edge', host);

    // direction, so the loop is not ambiguous
    [[MX + 26, TY, 0], [RX, MY + 22, 90], [MX - 26, BY, 180], [LX, MY - 22, 270]]
      .forEach(function (a) {
        el('path', { d: 'M -5 -4 L 4 0 L -5 4 Z', class: 'lp-arrow',
                     transform: 'translate(' + a[0] + ',' + a[1] + ') rotate(' + a[2] + ')' },
           host);
      });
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
         'An identifier is built from the record’s own source keys, not a per-call counter, ' +
         'so a citation can only name what this episode actually returned.', 'v-foot', host);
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
