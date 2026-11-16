/* What PVAtlas holds, as one schema.

   PVAtlas is usually described as a knowledge graph, and that description is
   wrong in a way that matters: most of it is documents. This draws both in
   one picture and keeps them visibly different. A document node is drawn as
   a page with a folded corner; an entity node is drawn as a circle. The
   guideline corpus, the drug labels and the case reports are pages; the drug
   safety graph and MedDRA are circles; the drug is where they meet.

   Counts are the ones in docs/data/stats.json and in the record cards below.
   No document text is drawn, and nothing here is queryable.                */
(function () {
  var host = document.getElementById('schema-svg');
  if (!host) return;

  var NS = 'http://www.w3.org/2000/svg';
  function s(tag, attrs, parent) {
    var e = document.createElementNS(NS, tag);
    for (var k in attrs) if (attrs[k] != null) e.setAttribute(k, attrs[k]);
    (parent || host).appendChild(e);
    return e;
  }
  function txt(x, y, str, cls, parent, extra) {
    var t = s('text', Object.assign({ x: x, y: y, class: cls }, extra || {}), parent);
    t.textContent = str;
    return t;
  }

  var IND = '#4F46E5', SKY = '#0EA5E9', VIO = '#8B5CF6', TEA = '#14B8A6',
      AMB = '#F59E0B', ROSE = '#F43F5E';

  /* doc nodes: [id, x, y, w, label, count, colour]
     entity nodes: [id, x, y, r, label, count, colour] */
  var DOCS = [
    ['guideline',  214,  64, 132, 'Guideline',       '4,078',   IND],
    ['section',    214, 150, 132, 'Guideline section', '299,850', IND],
    ['label',       52, 268, 132, 'Label version',   '3 sources', SKY],
    ['labelsec',   214, 268, 132, 'Label section',   '',          SKY],
    ['case',       214, 384, 132, 'Case safety report', '1.1M+',  VIO]
  ];
  var ENTS = [
    ['org',         90,  86, 42, 'Organization', '19',  IND],
    ['region',      90, 176, 36, 'Region',       '12',  IND],
    ['drug',       470, 232, 42, 'Drug',         '',    AMB],
    ['event',      666, 100, 48, 'Adverse event', '',   ROSE],
    ['disease',    664, 330, 36, 'Disease',      '',    AMB],
    ['phenotype',  664, 430, 36, 'Phenotype',    '',    AMB],
    ['gene',       790, 180, 34, 'Gene',         '',    TEA],
    ['pathway',    790, 288, 34, 'Pathway',      '',    TEA]
  ];
  /* [from, to, label, curve, colour] — curve is the perpendicular offset */
  var EDGES = [
    ['org', 'guideline', 'issues', 0, IND],
    ['guideline', 'section', 'has', 0, IND],
    ['guideline', 'region', 'applies to', 0, IND],
    ['drug', 'label', 'has label', 60, SKY],
    ['label', 'labelsec', 'has', 0, SKY],
    ['case', 'drug', 'names suspect', 0, VIO],
    ['case', 'event', 'reports', -190, VIO],
    ['drug', 'event', 'associated with', -26, ROSE],
    ['drug', 'disease', 'indicated for', 0, AMB],
    ['drug', 'phenotype', 'affects', 22, AMB],
    ['drug', 'gene', 'targets', -18, TEA],
    ['gene', 'pathway', 'acts in', 0, TEA]
  ];

  var P = {};
  function docPath(x, y, w, h, fold) {
    return 'M' + (x + 6) + ',' + y + ' H' + (x + w - fold) + ' L' + (x + w) + ',' + (y + fold) +
           ' V' + (y + h - 6) + ' a6,6 0 0 1 -6,6 H' + (x + 6) + ' a6,6 0 0 1 -6,-6 V' +
           (y + 6) + ' a6,6 0 0 1 6,-6 Z';
  }

  var eLayer = s('g', {});   /* edges under nodes */
  var nLayer = s('g', {});

  DOCS.forEach(function (d) {
    var x = d[1], y = d[2], w = d[3], h = d[5] ? 54 : 40;
    P[d[0]] = { x: x + w / 2, y: y + h / 2, hw: w / 2, hh: h / 2 };
    var g = s('g', {}, nLayer);
    s('path', { class: 'sc-doc', d: docPath(x, y, w, h, 13), style: 'stroke:' + d[6] }, g);
    s('path', { class: 'sc-fold', d: 'M' + (x + w - 13) + ',' + y + ' v13 h13',
                style: 'stroke:' + d[6] }, g);
    txt(x + w / 2, y + (d[5] ? 24 : 25), d[4], 'sc-t sc-name', g, { 'text-anchor': 'middle' });
    if (d[5]) txt(x + w / 2, y + 41, d[5], 'sc-t sc-n', g,
                  { 'text-anchor': 'middle', fill: d[6] });
  });

  ENTS.forEach(function (e) {
    var r = e[3];
    P[e[0]] = { x: e[1], y: e[2], hw: r, hh: r, r: r };
    var g = s('g', {}, nLayer);
    s('circle', { class: 'sc-ent', cx: e[1], cy: e[2], r: r, style: 'stroke:' + e[6] +
                  ';fill:' + e[6] }, g);
    txt(e[1], e[2] + (e[5] ? -2 : 4), e[4], 'sc-t sc-name', g, { 'text-anchor': 'middle' });
    if (e[5]) txt(e[1], e[2] + 12, e[5], 'sc-t sc-n', g,
                  { 'text-anchor': 'middle', fill: e[6] });
  });

  /* An edge stops at the boundary of each node rather than at its centre, so
     the label never sits on top of a node. */
  function edgeOf(n, tx, ty) {
    var dx = tx - n.x, dy = ty - n.y, L = Math.hypot(dx, dy) || 1;
    if (n.r) return { x: n.x + dx / L * (n.r + 4), y: n.y + dy / L * (n.r + 4) };
    var sx = Math.abs(dx) > 1e-6 ? (n.hw + 4) / Math.abs(dx) : Infinity;
    var sy = Math.abs(dy) > 1e-6 ? (n.hh + 4) / Math.abs(dy) : Infinity;
    var k = Math.min(sx, sy, 1e6);
    return { x: n.x + dx * k, y: n.y + dy * k };
  }

  EDGES.forEach(function (e) {
    var A = P[e[0]], B = P[e[1]], bend = e[3];
    var mx = (A.x + B.x) / 2, my = (A.y + B.y) / 2;
    var dx = B.x - A.x, dy = B.y - A.y, L = Math.hypot(dx, dy) || 1;
    var cx = mx - dy / L * bend, cy = my + dx / L * bend;
    var a = edgeOf(A, cx, cy), b = edgeOf(B, cx, cy);
    s('path', { class: 'sc-edge', style: 'stroke:' + e[4],
                d: 'M' + a.x.toFixed(1) + ',' + a.y.toFixed(1) + ' Q' + cx.toFixed(1) + ',' +
                   cy.toFixed(1) + ' ' + b.x.toFixed(1) + ',' + b.y.toFixed(1) }, eLayer);
    var lx = 0.25 * a.x + 0.5 * cx + 0.25 * b.x, ly = 0.25 * a.y + 0.5 * cy + 0.25 * b.y;
    /* A plate under the label keeps it readable where edges cross. Its width
       is estimated rather than measured: this tab is display:none when the
       page loads, and getBBox() in a hidden subtree returns zeros in one
       browser and throws in another. */
    var w = e[2].length * 5.0 + 6;
    s('rect', { class: 'sc-plate', x: lx - w / 2, y: ly - 12, rx: 3, width: w, height: 13 },
      eLayer);
    txt(lx, ly - 3, e[2], 'sc-t sc-edge-l', eLayer, { 'text-anchor': 'middle' });
  });

  /* drug–drug interaction, as a loop on the drug */
  var D = P.drug;
  s('path', { class: 'sc-edge', style: 'stroke:' + AMB,
              d: 'M' + (D.x - 30) + ',' + (D.y + 33) + ' C' + (D.x - 86) + ',' + (D.y + 96) +
                 ' ' + (D.x + 86) + ',' + (D.y + 96) + ' ' + (D.x + 30) + ',' + (D.y + 33) },
    eLayer);
  txt(D.x, D.y + 92, 'interacts with', 'sc-t sc-edge-l', eLayer, { 'text-anchor': 'middle' });

  /* the MedDRA chain, which is the one place a hierarchy is the whole story */
  var CH = ['Preferred term', 'High level term', 'High level group', 'System organ class'];
  var CN = ['26,641', '1,738', '337', '27'];
  txt(948, 64, 'MEDDRA', 'sc-t sc-cap', null, { 'text-anchor': 'middle' });
  CH.forEach(function (name, i) {
    var y = 86 + i * 58;
    s('rect', { class: 'sc-chain', x: 876, y: y, width: 144, height: 40, rx: 8 });
    txt(948, y + 18, name, 'sc-t sc-name', null, { 'text-anchor': 'middle' });
    txt(948, y + 32, CN[i], 'sc-t sc-n', null, { 'text-anchor': 'middle', fill: TEA });
    if (i) s('path', { class: 'sc-edge', style: 'stroke:' + TEA,
                       d: 'M948,' + (y - 18) + ' V' + y }, eLayer);
  });
  s('path', { class: 'sc-edge sc-dash', style: 'stroke:' + ROSE,
              d: 'M' + (P.event.x + 40) + ',' + P.event.y + ' C780,' + P.event.y +
                 ' 800,106 874,106' }, eLayer);
  txt(790, 70, 'coded as', 'sc-t sc-edge-l', eLayer, { 'text-anchor': 'middle' });

  /* legend */
  var lg = s('g', {});
  s('path', { class: 'sc-doc', d: docPath(14, 448, 26, 20, 7), style: 'stroke:var(--subtle)' }, lg);
  txt(48, 462, 'a document, retrieved as passages', 'sc-t sc-leg', lg);
  s('circle', { class: 'sc-ent', cx: 268, cy: 458, r: 10, style: 'stroke:var(--subtle);fill:var(--subtle)' }, lg);
  txt(284, 462, 'an entity in the graph', 'sc-t sc-leg', lg);
})();
