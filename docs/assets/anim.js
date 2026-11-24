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

  /* ── the hero: what the two bounds actually do ──────────────────────────
     Five records are offered to the episode. The cutoff keeps three and
     drops two, and what survives carries the identifier a citation is later
     checked against. This is the whole of the environment's defining
     behaviour in one picture. */
  function gate() {
    var host = document.getElementById('gate-svg');
    if (!host) return;
    var W = 430, H = 286;
    /* The entrance slides rows in from the left, so the box starts left of
       zero: otherwise the first frames are clipped at the edge. */
    host.setAttribute('viewBox', '-18 0 ' + (W + 18) + ' ' + H);
    host.setAttribute('role', 'img');
    host.setAttribute('aria-label',
      'Five candidate records meet the episode cutoff of 4 March 2021. Three dated ' +
      'before it pass and come back carrying reference identifiers G_7, L_2 and K_3. ' +
      'Two dated after it, a 2022 label revision and a 2024 guideline, are stopped.');

    var ROWS = [
      { y: 44,  kind: 'guideline',  date: '2019',    pass: true,  ref: '[G_7]' },
      { y: 86,  kind: 'label',      date: '2020-11', pass: true,  ref: '[L_2]' },
      { y: 128, kind: 'relation',   date: 'undated', pass: true,  ref: '[K_3]' },
      { y: 170, kind: 'label rev.', date: '2022-08', pass: false, ref: '' },
      { y: 212, kind: 'guideline',  date: '2024',    pass: false, ref: '' }
    ];
    var GATE_X = 196;

    text(0, 18, 'OFFERED', 'g-h', host);
    text(W, 18, 'RETURNED', 'g-h', host, { 'text-anchor': 'end' });

    // the cutoff itself
    el('line', { x1: GATE_X, y1: 28, x2: GATE_X, y2: H - 42, class: 'g-gate' }, host);
    text(GATE_X, H - 26, 'as_of_date  2021-03-04', 'g-cut', host, { 'text-anchor': 'middle' });

    ROWS.forEach(function (r, i) {
      var g = el('g', { class: 'g-row' + (r.pass ? '' : ' g-blocked'),
                        style: 'animation-delay:' + (i * 0.42) + 's' }, host);
      // the record as offered
      el('rect', { x: 0, y: r.y - 13, width: 150, height: 26, rx: 6, class: 'g-chip' }, g);
      text(10, r.y + 4, r.kind, 'g-kind', g);
      text(140, r.y + 4, r.date, 'g-date', g, { 'text-anchor': 'end' });

      if (r.pass) {
        el('path', { d: 'M152,' + r.y + ' H' + (GATE_X - 4), class: 'g-wire' }, g);
        el('path', { d: 'M' + (GATE_X + 4) + ',' + r.y + ' H' + (W - 74), class: 'g-wire' }, g);
        text(W, r.y + 4, r.ref, 'g-ref', g, { 'text-anchor': 'end' });
      } else {
        el('path', { d: 'M152,' + r.y + ' H' + (GATE_X - 4), class: 'g-wire g-wire-dead' }, g);
        var cx = GATE_X + 16;
        el('circle', { cx: cx, cy: r.y, r: 8, class: 'g-stop' }, g);
        el('path', { d: 'M' + (cx - 3.4) + ',' + (r.y - 3.4) + ' l6.8,6.8 M' + (cx + 3.4) +
                        ',' + (r.y - 3.4) + ' l-6.8,6.8', class: 'g-x' }, g);
        text(cx + 16, r.y + 4, 'after the cutoff', 'g-no', g);
      }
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

    text(LX, H - 14,
         'An identifier is built from the record’s own source keys, not a per-call counter, ' +
         'so a citation can only name what this episode actually returned.', 'v-foot', host);
  }

  gate();
  verifier();
})();
