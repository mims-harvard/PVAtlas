/* What PVAtlas holds, as one schema.

   PVAtlas is usually described as a knowledge graph, and that description is
   wrong in a way that matters: most of it is documents. This draws both and
   keeps them visibly different -- a document is a page with a folded corner,
   an entity is a circle -- and groups them into four labelled zones so the
   reading order is fixed rather than left to the eye.

   The guideline is in the graph too: the snapshot carries guideline_drug,
   guideline_disease and guideline_symptom, which is the connector between the
   left zone and the right one.

   Every relation name and direction below is the one the graph actually
   uses, from a directed (x_type, relation, y_type) count of the snapshot the
   retriever loads. The graph side carries names and not numbers because the
   associations card below counts drugs that carry a safety relation (11,436)
   while the node-type count is every drug node (13,116); one name with two
   numbers on one page is worse than no number.

   No document text is drawn and nothing here is queryable.                 */
(function () {
  var host = document.getElementById('schema-svg');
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

  var IND = '#4F46E5', SKY = '#0EA5E9', VIO = '#8B5CF6', TEA = '#14B8A6',
      AMB = '#D97706', ROSE = '#E11D48', GREY = '#94A3B8';

  /* arrowheads, one per colour, so an edge ends in a head of its own colour */
  var defs = s('defs', {});
  [['i', IND], ['s', SKY], ['v', VIO], ['t', TEA], ['a', AMB], ['r', ROSE], ['g', GREY]]
    .forEach(function (m) {
      var mk = s('marker', { id: 'ah-' + m[0], viewBox: '0 0 8 8', refX: 7.2, refY: 4,
                             markerWidth: 6, markerHeight: 6, orient: 'auto-start-reverse',
                             markerUnits: 'userSpaceOnUse' }, defs);
      s('path', { d: 'M0.6,1 L7.2,4 L0.6,7 Z', fill: m[1], 'fill-opacity': .85 }, mk);
    });

  /* ── zones ───────────────────────────────────────────────────────────
     Every node below sits on this grid. Nothing is placed by eye.      */
  var ZONES = [
    ['GUIDELINES — DOCUMENTS', 24, 56, 304, 234, IND],
    ['DRUG LABELS — DOCUMENTS', 24, 304, 304, 182, SKY],
    ['CASE REPORTS — DOCUMENTS', 352, 56, 208, 112, VIO],
    ['MEDDRA — DICTIONARY', 584, 44, 592, 96, TEA],
    ['DRUG SAFETY GRAPH — ENTITIES AND RELATIONS', 352, 192, 824, 310, AMB]
  ];
  var zLayer = s('g', {}), eLayer = s('g', {}), nLayer = s('g', {});
  ZONES.forEach(function (z) {
    s('rect', { class: 'sc-zone', x: z[1], y: z[2], width: z[3], height: z[4], rx: 14,
                style: 'stroke:' + z[5] }, zLayer);
    txt(z[1] + 14, z[2] + 19, z[0], 'sc-t sc-zone-n', zLayer, { fill: z[5] });
  });

  /* ── nodes, by centre ───────────────────────────────────────────── */
  var P = {};
  function doc(id, cx, cy, w, h, name, count, col) {
    var x = cx - w / 2, y = cy - h / 2, f = 12;
    P[id] = { x: cx, y: cy, hw: w / 2, hh: h / 2 };
    var g = s('g', {}, nLayer);
    s('path', { class: 'sc-doc', style: 'stroke:' + col,
                d: 'M' + (x + 7) + ',' + y + ' H' + (x + w - f) + ' L' + (x + w) + ',' + (y + f) +
                   ' V' + (y + h - 7) + ' a7,7 0 0 1 -7,7 H' + (x + 7) +
                   ' a7,7 0 0 1 -7,-7 V' + (y + 7) + ' a7,7 0 0 1 7,-7 Z' }, g);
    s('path', { class: 'sc-fold', style: 'stroke:' + col,
                d: 'M' + (x + w - f) + ',' + y + ' v' + f + ' h' + f }, g);
    txt(cx, cy + (count ? -3 : 4), name, 'sc-t sc-name', g, { 'text-anchor': 'middle' });
    if (count) txt(cx, cy + 12, count, 'sc-t sc-n', g, { 'text-anchor': 'middle', fill: col });
  }
  function pill(id, cx, cy, w, h, name, count, col) {
    var x = cx - w / 2, y = cy - h / 2;
    P[id] = { x: cx, y: cy, hw: w / 2, hh: h / 2 };
    var g = s('g', {}, nLayer);
    s('rect', { class: 'sc-pill', x: x, y: y, width: w, height: h, rx: h / 2,
                style: 'stroke:' + col + ';fill:' + col }, g);
    txt(cx, cy + (count ? -3 : 4), name, 'sc-t sc-name', g, { 'text-anchor': 'middle' });
    if (count) txt(cx, cy + 11, count, 'sc-t sc-n', g, { 'text-anchor': 'middle', fill: col });
  }
  function ent(id, cx, cy, r, name, col) {
    P[id] = { x: cx, y: cy, hw: r, hh: r, r: r };
    var g = s('g', {}, nLayer);
    s('circle', { class: 'sc-ent', cx: cx, cy: cy, r: r, style: 'stroke:' + col + ';fill:' + col }, g);
    var parts = name.split(' ');
    if (parts.length === 2 && r < 48) {
      txt(cx, cy - 2, parts[0], 'sc-t sc-name', g, { 'text-anchor': 'middle' });
      txt(cx, cy + 11, parts[1], 'sc-t sc-name', g, { 'text-anchor': 'middle' });
    } else {
      txt(cx, cy + 4, name, 'sc-t sc-name', g, { 'text-anchor': 'middle' });
    }
  }

  pill('org', 108, 112, 136, 36, 'Organization', '19', IND);
  pill('region', 254, 112, 112, 36, 'Region', '14', IND);
  doc('guideline', 176, 190, 212, 46, 'Guideline', '4,078', IND);
  doc('gsection', 176, 254, 212, 46, 'Guideline section', '299,850', IND);
  doc('labelver', 176, 364, 212, 46, 'Label version', '3 sources', SKY);
  doc('labelsec', 176, 436, 212, 42, 'Label section', '', SKY);
  doc('case', 456, 116, 188, 50, 'Case safety report', '1.1M+', VIO);

  var CH = [['Preferred term', '26,641'], ['High level term', '1,738'],
            ['High level group', '337'], ['System organ class', '27']];
  CH.forEach(function (c, i) {
    var cx = 660 + i * 144;
    P['m' + i] = { x: cx, y: 100, hw: 66, hh: 20 };
    var g = s('g', {}, nLayer);
    s('rect', { class: 'sc-chain', x: cx - 66, y: 80, width: 132, height: 40, rx: 9 }, g);
    txt(cx, 96, c[0], 'sc-t sc-name', g, { 'text-anchor': 'middle' });
    txt(cx, 110, c[1], 'sc-t sc-n', g, { 'text-anchor': 'middle', fill: TEA });
  });

  ent('drug', 452, 288, 48, 'Drug', AMB);
  /* Adverse events are phenotype nodes; the graph has no adverse_event type. */
  ent('phenotype', 690, 268, 48, 'Phenotype', ROSE);
  ent('disease', 846, 432, 44, 'Disease', AMB);
  ent('gene', 912, 266, 42, 'Gene', TEA);
  ent('pathway', 1082, 266, 42, 'Pathway', TEA);

  /* ── edges ──────────────────────────────────────────────────────── */
  function anchor(n, tx, ty) {
    var dx = tx - n.x, dy = ty - n.y, L = Math.hypot(dx, dy) || 1;
    if (n.r) return { x: n.x + dx / L * (n.r + 5), y: n.y + dy / L * (n.r + 5) };
    var k = Math.min(Math.abs(dx) > 1e-6 ? (n.hw + 6) / Math.abs(dx) : 1e6,
                     Math.abs(dy) > 1e-6 ? (n.hh + 6) / Math.abs(dy) : 1e6);
    return { x: n.x + dx * k, y: n.y + dy * k };
  }
  var HEAD = {}; HEAD[IND] = 'i'; HEAD[SKY] = 's'; HEAD[VIO] = 'v';
  HEAD[TEA] = 't'; HEAD[AMB] = 'a'; HEAD[ROSE] = 'r'; HEAD[GREY] = 'g';

  function edge(from, to, label, bend, col, dashed) {
    var A = P[from], B = P[to];
    var mx = (A.x + B.x) / 2, my = (A.y + B.y) / 2;
    var dx = B.x - A.x, dy = B.y - A.y, L = Math.hypot(dx, dy) || 1;
    var cx = mx - dy / L * bend, cy = my + dx / L * bend;
    var a = anchor(A, cx, cy), b = anchor(B, cx, cy);
    s('path', { class: 'sc-edge' + (dashed ? ' sc-dash' : ''), style: 'stroke:' + col,
                'marker-end': 'url(#ah-' + HEAD[col] + ')',
                d: 'M' + a.x.toFixed(1) + ',' + a.y.toFixed(1) + ' Q' + cx.toFixed(1) + ',' +
                   cy.toFixed(1) + ' ' + b.x.toFixed(1) + ',' + b.y.toFixed(1) }, eLayer);
    if (!label) return;
    var lx = .25 * a.x + .5 * cx + .25 * b.x, ly = .25 * a.y + .5 * cy + .25 * b.y;
    var w = label.length * 5.0 + 8;
    s('rect', { class: 'sc-plate', x: lx - w / 2, y: ly - 13, rx: 4, width: w, height: 14 },
      eLayer);
    txt(lx, ly - 3, label, 'sc-t sc-edge-l', eLayer, { 'text-anchor': 'middle' });
  }

  edge('org', 'guideline', 'issues', -16, IND);
  edge('guideline', 'region', 'applies to', 16, IND);
  edge('guideline', 'gsection', 'has_section', 0, IND);
  edge('labelver', 'labelsec', 'has', 0, SKY);
  edge('drug', 'labelver', 'has label', -58, SKY);
  edge('case', 'drug', 'names suspect', -22, VIO);
  edge('case', 'phenotype', 'reports', -26, VIO);
  edge('drug', 'phenotype', 'adverse drug reaction', -14, ROSE);
  edge('drug', 'disease', 'indication', -14, AMB);
  edge('disease', 'phenotype', 'phenotype present', -22, AMB);
  edge('drug', 'gene', 'target', 112, TEA);
  edge('pathway', 'gene', 'interacts with', 0, TEA);
  /* Coding is a lookup across two stores, not an edge of the graph. */
  edge('phenotype', 'm0', 'coded as', 0, GREY, true);
  for (var i = 1; i < 4; i++) edge('m' + (i - 1), 'm' + i, '', 0, TEA);

  /* drug-drug interaction, as a loop */
  var D = P.drug;
  s('path', { class: 'sc-edge', style: 'stroke:' + AMB, 'marker-end': 'url(#ah-a)',
              d: 'M' + (D.x - 36) + ',' + (D.y + 32) + ' C' + (D.x - 86) + ',' + (D.y + 112) +
                 ' ' + (D.x + 86) + ',' + (D.y + 112) + ' ' + (D.x + 38) + ',' + (D.y + 30) },
    eLayer);
  var DD = 'synergistic interaction';
  var lw = DD.length * 5 + 8;
  s('rect', { class: 'sc-plate', x: D.x - lw / 2, y: D.y + 84, rx: 4, width: lw, height: 14 },
    eLayer);
  txt(D.x, D.y + 94, DD, 'sc-t sc-edge-l', eLayer, { 'text-anchor': 'middle' });

  /* The guideline is in the graph as well, through three relations. The
     graph's guideline layer is an earlier corpus than the index the left
     zone counts, so this is a link between two stores, not within one. */
  s('path', { class: 'sc-edge sc-dash', style: 'stroke:' + GREY, 'marker-end': 'url(#ah-g)',
              d: 'M288,262 C332,262 352,276 400,284' }, eLayer);
  s('rect', { class: 'sc-plate', x: 250, y: 236, rx: 4, width: 176, height: 14 }, eLayer);
  txt(338, 246, 'guideline_drug, _disease, _symptom', 'sc-t sc-edge-l', eLayer,
      { 'text-anchor': 'middle' });

  /* legend */
  var lg = s('g', {});
  s('path', { class: 'sc-doc', style: 'stroke:' + GREY,
              d: 'M31,502 H48 L55,509 V519 a5,5 0 0 1 -5,5 H31 a5,5 0 0 1 -5,-5 V507 a5,5 0 0 1 5,-5 Z' }, lg);
  txt(66, 518, 'a document, retrieved as passages and cited by section', 'sc-t sc-leg', lg);
  s('circle', { class: 'sc-ent', cx: 440, cy: 513, r: 11,
                style: 'stroke:' + GREY + ';fill:' + GREY }, lg);
  txt(458, 518, 'an entity, reached by traversing relations', 'sc-t sc-leg', lg);
})();
