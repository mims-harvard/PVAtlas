/* The PVAtlas site.
 *
 * Everything here reads two files, data/stats.json and data/catalog.json, and
 * neither carries a line of any guideline: the catalogue holds citations, the
 * statistics hold counts, and the graph view draws the schema rather than the
 * graph. Nothing on this page can call a server, and there is no server to
 * call -- the environment's query actions run from the repository, not here.
 */
(function () {
  'use strict';

  var PAL = ['#4F46E5', '#0EA5E9', '#8B5CF6', '#14B8A6', '#F59E0B', '#F43F5E',
             '#10B981', '#6366F1', '#06B6D4', '#A855F7', '#84CC16', '#EC4899'];
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var fmt = function (n) { return (n == null ? '—' : n.toLocaleString('en-US')); };
  var esc = function (s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  };
  function colorFor(key) {              /* stable colour per label */
    var h = 0;
    for (var i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) >>> 0;
    return PAL[h % PAL.length];
  }

  /* ── tabs ───────────────────────────────────────────────────────────── */
  var charted = {};
  function show(name) {
    $$('.tabpane').forEach(function (p) { p.classList.toggle('hidden', p.id !== 'tab-' + name); });
    $$('#tabs .tab-btn').forEach(function (b) { b.classList.toggle('active', b.dataset.tab === name); });
    if (location.hash !== '#' + name) history.replaceState(null, '', '#' + name);
    window.scrollTo(0, 0);
    if (name === 'graph' && !charted.graph) { charted.graph = 1; drawGraph(); }
    if (name === 'overview') setTimeout(function () {
      Object.keys(ECH).forEach(function (k) { ECH[k].resize(); });
    }, 30);
  }
  $('#tabs').addEventListener('click', function (e) {
    var b = e.target.closest('.tab-btn');
    if (b) show(b.dataset.tab);
  });
  window.addEventListener('hashchange', function () { show((location.hash || '#overview').slice(1)); });

  /* ── overview ───────────────────────────────────────────────────────── */
  var ECH = {};
  function chart(id, option) {
    var el = $(id);
    if (!el || !window.echarts) return;
    var c = echarts.init(el);
    c.setOption(option);
    ECH[id] = c;
  }
  var AXIS = { axisLine: { lineStyle: { color: '#E2E8F0' } }, axisLabel: { color: '#64748B', fontSize: 11 },
               splitLine: { lineStyle: { color: '#F1F5F9' } } };

  function bar(id, pairs, horizontal) {
    var names = pairs.map(function (p) { return p[0]; });
    var vals = pairs.map(function (p) { return p[1]; });
    var cat = { type: 'category', data: names, axisLine: AXIS.axisLine,
                axisLabel: { color: '#475569', fontSize: 11 }, axisTick: { show: false } };
    var val = { type: 'value', axisLine: { show: false }, axisLabel: AXIS.axisLabel,
                splitLine: AXIS.splitLine };
    chart(id, {
      grid: { left: horizontal ? 118 : 42, right: 24, top: 14, bottom: 28 },
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      xAxis: horizontal ? val : cat,
      yAxis: horizontal ? Object.assign({}, cat, { inverse: true }) : val,
      series: [{ type: 'bar', data: vals.map(function (v, i) {
        return { value: v, itemStyle: { color: colorFor(names[i]), borderRadius: 3 } }; }),
        barMaxWidth: 18, label: { show: true, position: horizontal ? 'right' : 'top',
          fontSize: 10, color: '#64748B' } }]
    });
  }

  function overview(S) {
    var cells = [
      ['Guidelines', fmt(S.corpus_as_measured.guidelines), 'in the corpus, from ' +
        S.corpus_as_measured.organizations + ' organizations'],
      ['Listed here', fmt(S.catalog.guidelines), 'citations, ' + S.catalog.organizations + ' organizations'],
      ['Graph nodes', fmt(S.graph.nodes), (S.graph.node_types ? Object.keys(S.graph.node_types).length : 0) + ' node types'],
      ['Graph edges', fmt(S.graph.edges), (S.graph.relation_types ? Object.keys(S.graph.relation_types).length : 0) + ' relation types'],
      ['Drugs', fmt((S.graph.node_types || {}).drug), 'in the graph'],
      ['Diseases', fmt((S.graph.node_types || {}).disease), 'in the graph']
    ];
    $('#statrow').innerHTML = cells.map(function (c, i) {
      return '<div class="stat-card"><div class="small-caps">' + esc(c[0]) + '</div>' +
             '<div class="text-3xl font-semibold mt-1" style="color:' + PAL[i % PAL.length] + '">' +
             esc(c[1]) + '</div><div class="text-xs text-muted mt-1 leading-snug">' +
             esc(c[2]) + '</div></div>';
    }).join('');

    chart('#ch-pv', {
      tooltip: { trigger: 'item' },
      legend: { bottom: 0, icon: 'circle', textStyle: { color: '#475569', fontSize: 12 } },
      series: [{ type: 'pie', radius: ['52%', '74%'], center: ['50%', '44%'],
        avoidLabelOverlap: true, label: { show: false }, itemStyle: { borderWidth: 2, borderColor: '#fff' },
        data: [{ name: 'Pharmacovigilance', value: S.pv_guidelines, itemStyle: { color: '#4F46E5' } },
               { name: 'Clinical', value: S.clinical_guidelines, itemStyle: { color: '#0EA5E9' } }] }]
    });

    var orgs = Object.keys(S.by_organization).map(function (k) { return [k, S.by_organization[k]]; });
    bar('#ch-org', orgs.slice(0, 12), true);

    var regs = Object.keys(S.by_region).map(function (k) { return [k, S.by_region[k]]; });
    bar('#ch-reg', regs.slice(0, 10), true);

    var yrs = Object.keys(S.by_year).filter(function (y) { return +y >= 1990; }).sort();
    chart('#ch-year', {
      grid: { left: 44, right: 20, top: 16, bottom: 28 },
      tooltip: { trigger: 'axis' },
      xAxis: Object.assign({ type: 'category', data: yrs, axisTick: { show: false } }, AXIS),
      yAxis: Object.assign({ type: 'value' }, AXIS, { axisLine: { show: false } }),
      series: [{ type: 'line', smooth: true, symbol: 'none', lineStyle: { width: 2, color: '#8B5CF6' },
        areaStyle: { color: 'rgba(139,92,246,0.14)' },
        data: yrs.map(function (y) { return S.by_year[y]; }) }]
    });

    var nt = S.graph.node_types || {};
    bar('#ch-kg', Object.keys(nt).map(function (k) { return [k.replace(/_/g, ' '), nt[k]]; }).slice(0, 11), true);
  }

  /* ── the graph schema ───────────────────────────────────────────────── */
  var STATS = null;
  function drawGraph() {
    var sc = (STATS && STATS.atlas_schema) || { nodes: [], edges: [] };
    if (!window.cytoscape || !sc.nodes.length) return;
    var max = Math.max.apply(null, sc.nodes.map(function (n) { return n.n; }));
    /* Ten node types and a twelve-colour palette: hand each one the next
       colour rather than hashing its name, or three of them come out the
       same blue. */
    var COL = {};
    sc.nodes.forEach(function (n, i) { COL[n.type] = PAL[i % PAL.length]; });
    var els = sc.nodes.map(function (n) {
      return { data: { id: n.type, label: n.type.replace(/_/g, ' '), n: n.n,
                       size: 34 + 62 * Math.sqrt(n.n / max), col: colorFor(n.type) } };
    }).concat(sc.edges.map(function (e, i) {
      return { data: { id: 'e' + i, source: e.from, target: e.to, label: e.rel, n: e.n,
                       w: 1 + 4 * Math.sqrt(e.n / 140) } };
    }));

    var cy = cytoscape({
      container: $('#g-canvas'), elements: els, wheelSensitivity: 0.25,
      style: [
        { selector: 'node', style: {
            'background-color': 'data(col)', 'width': 'data(size)', 'height': 'data(size)',
            'label': 'data(label)', 'color': '#0F172A', 'font-size': 12, 'font-weight': 600,
            'text-valign': 'bottom', 'text-margin-y': 6, 'border-width': 3, 'border-color': '#fff',
            'text-background-color': '#fff', 'text-background-opacity': 0.82,
            'text-background-padding': 3 } },
        { selector: 'edge', style: {
            'width': 'data(w)', 'line-color': '#CBD5E1', 'curve-style': 'bezier',
            'target-arrow-color': '#CBD5E1', 'target-arrow-shape': 'triangle', 'arrow-scale': 0.9,
            'label': 'data(label)', 'font-size': 9, 'color': '#94A3B8',
            'text-rotation': 'autorotate', 'text-background-color': '#fff',
            'text-background-opacity': 0.9, 'text-background-padding': 2 } },
        { selector: 'node:selected', style: { 'border-color': '#0F172A', 'border-width': 4 } }
      ]
    });
    function layout() {
      /* cola gives the live force simulation; fcose is the fallback when the
         WebCola bundle did not load. */
      var hasCola = !!(window.cola && cytoscape('layout', 'cola'));
      cy.layout(hasCola
        ? { name: 'cola', animate: true, maxSimulationTime: 2600, nodeSpacing: 26,
            edgeLength: 190, randomize: false }
        : { name: 'fcose', animate: true, idealEdgeLength: 180, nodeSeparation: 90 }).run();
    }
    layout();
    $('#g-fit').onclick = function () { cy.animate({ fit: { padding: 40 }, duration: 350 }); };
    $('#g-relayout').onclick = layout;

    $('#g-legend').innerHTML = sc.nodes.map(function (n) {
      return '<div class="legend-row"><span class="legend-dot" style="background:' +
        COL[n.type] + '"></span><span>' + esc(n.type.replace(/_/g, ' ')) +
        '</span><span class="legend-count">' + fmt(n.n) + '</span></div>';
    }).join('');

    var rt = (STATS.graph && STATS.graph.relation_types) || {};
    var top = Object.keys(rt).map(function (k) { return [k, rt[k]]; })
      .sort(function (a, b) { return b[1] - a[1]; }).slice(0, 10);
    $('#g-rels').innerHTML = top.map(function (p) {
      return '<div class="legend-row"><span>' + esc(p[0]) + '</span>' +
             '<span class="legend-count">' + fmt(p[1]) + '</span></div>';
    }).join('') + '<p class="text-xs text-muted mt-2 leading-snug">Relation types of the ' +
      'biomedical graph, by number of edges.</p>';
  }

  /* ── catalogue ──────────────────────────────────────────────────────── */
  var CAT = [], FUSE = null, shown = 0, PAGE = 60, filtered = [], facet = { org: null, region: null };

  function renderRows(reset) {
    if (reset) { shown = 0; $('#c-rows').innerHTML = ''; }
    var slice = filtered.slice(shown, shown + PAGE);
    $('#c-rows').insertAdjacentHTML('beforeend', slice.map(function (r) {
      var badge = '<span class="orgdot" style="background:' + colorFor(r.organization) + '">' +
        esc(r.organization.slice(0, 4)) + '</span>';
      var title = r.url
        ? '<a href="' + esc(r.url) + '" target="_blank" rel="noopener noreferrer" class="hover:underline">' +
          esc(r.title) + '</a>'
        : esc(r.title);
      return '<div class="cat-row"><span class="flex items-start gap-3">' + badge +
        '<span class="leading-snug">' + title +
        (r.pv ? ' <span class="tool-badge" style="margin-left:.3rem">PV</span>' : '') +
        '</span></span><span>' + esc(r.organization) + '</span><span>' +
        esc(r.region || '—') + '</span><span>' + esc(r.year || '—') + '</span></div>';
    }).join(''));
    shown += slice.length;
    $('#c-more').style.display = shown < filtered.length ? '' : 'none';
    $('#c-count').textContent = fmt(filtered.length) + ' of ' + fmt(CAT.length) + ' guidelines';
  }

  function applyFilters() {
    var q = $('#c-q').value.trim();
    var base = q && FUSE ? FUSE.search(q).map(function (h) { return h.item; }) : CAT;
    filtered = base.filter(function (r) {
      return (!facet.org || r.organization === facet.org) &&
             (!facet.region || r.region === facet.region);
    });
    renderRows(true);
  }

  function catalog(rows, S) {
    CAT = rows;
    if (window.Fuse) FUSE = new Fuse(rows, { keys: ['title'], threshold: 0.34, ignoreLocation: true });
    var orgs = Object.keys(S.by_organization).slice(0, 10);
    var regs = Object.keys(S.by_region).slice(0, 8);
    $('#c-facets').innerHTML =
      orgs.map(function (o) { return '<button class="facet" data-k="org" data-v="' + esc(o) +
        '" aria-pressed="false"><span class="legend-dot" style="background:' + colorFor(o) +
        '"></span>' + esc(o) + '</button>'; }).join('') +
      '<span class="w-full"></span>' +
      regs.map(function (o) { return '<button class="facet" data-k="region" data-v="' + esc(o) +
        '" aria-pressed="false">' + esc(o) + '</button>'; }).join('');
    $('#c-facets').addEventListener('click', function (e) {
      var b = e.target.closest('.facet');
      if (!b) return;
      var k = b.dataset.k, v = b.dataset.v;
      facet[k] = facet[k] === v ? null : v;
      $$('.facet').forEach(function (x) {
        x.setAttribute('aria-pressed', String(facet[x.dataset.k] === x.dataset.v));
      });
      applyFilters();
    });
    $('#c-q').addEventListener('input', applyFilters);
    $('#c-more').addEventListener('click', function () { renderRows(false); });
    applyFilters();
  }

  /* ── the rules tab: the date table, the timeline, the nine actions ──── */
  var DATES = [
    ['FAERS', 'receipt date of the report', 0],
    ['Marketing authorization holder reports', 'receipt date of the report', 0],
    ['Drug labels', 'effective date of the label version', 0],
    ['Guidelines', 'publication year of the guideline', 0],
    ['MedDRA', 'nothing: a dictionary at one version, with no per-record date', 1],
    ['The drug safety and pharmacology graph', 'nothing: one fixed snapshot', 1]
  ];
  var ACTIONS = [
    ['search_pv_guideline', 'Guidelines', 'Causality criteria, seriousness and expectedness, expedited timelines, RUCAM and DILI scoring, signal methodology, MedDRA coding principles.', 'publication year of the guideline', 0],
    ['search_clinical_guideline', 'Guidelines', 'Clinical disease-management guidance, for when the question is whether the care described was what the condition calls for.', 'publication year of the guideline', 0],
    ['search_drug_label', 'Drug records', 'The official label: adverse reactions, interactions, contraindications, boxed warnings, use in pregnancy and in children.', 'effective date of the label version, so you get the label in force on the date of the case', 0],
    ['lookup_drug_pharmacology', 'Drug records', 'Targets, pathways, tissues and processes, for the mechanistic half of a causality argument.', 'nothing. One graph snapshot, with no per-record date', 1],
    ['search_drug_adverse_effects', 'Drug records', 'Known drug-event associations beyond the label, from the curated graph.', 'nothing. One graph snapshot, with no per-record date', 1],
    ['search_drug_interactions', 'Drug records', 'Interactions between a suspect drug and the concomitant medication of the case.', 'nothing in the graph; any label passage returned alongside it is bounded by its effective date', 1],
    ['search_drug_class_safety', 'Drug records', 'Whether the same reaction is reported for other drugs of the class, which is how a class effect is told from a drug-specific one.', 'nothing. One graph snapshot, with no per-record date', 1],
    ['search_faers_signal', 'Case reports', 'FAERS through openFDA: reactions, counts, and the four counts from which PRR, ROR and IC follow.', 'receipt date of the report, so the counts are the ones a reviewer would have seen', 0],
    ['lookup_meddra_code', 'Coding', 'The MedDRA chain for a term: the preferred term, its high level term and group, and its system organ class.', 'nothing. A dictionary at one version; the answer reports the cutoff and says it filtered nothing', 1]
  ];
  var CAL = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
    'stroke-width="2" stroke-linecap="round" aria-hidden="true" style="flex:none;margin-top:2px">' +
    '<rect x="3" y="5" width="18" height="16" rx="2"></rect><path d="M3 10h18M8 3v4M16 3v4"></path></svg>';

  function rules() {
    $('#datetable').innerHTML = '<tbody>' + DATES.map(function (d) {
      return '<tr style="border-bottom:1px solid var(--hairline)">' +
        '<td class="px-4 py-3 font-medium" style="color:var(--ink)">' + esc(d[0]) + '</td>' +
        '<td class="px-4 py-3"' + (d[2] ? ' style="color:var(--muted)"' : '') + '>' + esc(d[1]) + '</td></tr>';
    }).join('') + '</tbody>';

    $('#actions').innerHTML = ACTIONS.map(function (a) {
      return '<div class="card"><div class="flex items-baseline gap-2 flex-wrap">' +
        '<code class="font-mono text-sm font-semibold" style="color:var(--ink)">' + esc(a[0]) + '</code>' +
        '<span class="tool-badge">' + esc(a[1]) + '</span></div>' +
        '<p class="text-sm mt-2 leading-relaxed">' + esc(a[2]) + '</p>' +
        '<div class="mt-3 flex items-start gap-2 text-xs leading-snug rounded-lg px-3 py-2" style="' +
        (a[4] ? 'color:var(--muted);background:var(--bg-dim)' : 'color:#9D174D;background:#FDF2F8') +
        '">' + CAL + '<span>Bounded by ' + (a[4] ? '' : 'the ') + esc(a[3]) + '</span></div></div>';
    }).join('');

    $('#timeline').innerHTML =
      '<svg viewBox="0 0 900 190" width="100%" style="max-width:860px" role="img" aria-label="Records dated on or before the case are returned; later records are not.">' +
      '<defs><marker id="ar" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">' +
      '<path d="M0 0 L8 4 L0 8 z" fill="#CBD5E1"></path></marker></defs>' +
      '<line x1="40" y1="118" x2="860" y2="118" stroke="#CBD5E1" stroke-width="1.6" marker-end="url(#ar)"></line>' +
      '<line x1="520" y1="46" x2="520" y2="150" stroke="#4F46E5" stroke-width="2.4"></line>' +
      '<text x="520" y="36" text-anchor="middle" font-size="14" font-weight="700" fill="#4F46E5">date of the case</text>' +
      '<text x="520" y="170" text-anchor="middle" font-size="13" fill="#4F46E5">2021-03-04</text>' +
      '<g font-size="13" fill="#0F172A">' +
      '<circle cx="120" cy="118" r="6" fill="#0EA5E9"></circle><text x="120" y="98" text-anchor="middle">FAERS report</text><text x="120" y="142" text-anchor="middle" fill="#64748B">2016</text>' +
      '<circle cx="270" cy="118" r="6" fill="#14B8A6"></circle><text x="270" y="98" text-anchor="middle">guideline</text><text x="270" y="142" text-anchor="middle" fill="#64748B">2019</text>' +
      '<circle cx="420" cy="118" r="6" fill="#8B5CF6"></circle><text x="420" y="98" text-anchor="middle">label version</text><text x="420" y="142" text-anchor="middle" fill="#64748B">2020-11</text></g>' +
      '<g font-size="13" fill="#94A3B8">' +
      '<circle cx="640" cy="118" r="6" fill="none" stroke="#CBD5E1" stroke-width="1.8" stroke-dasharray="3 3"></circle><text x="640" y="98" text-anchor="middle">label revision</text><text x="640" y="142" text-anchor="middle">2022-08</text>' +
      '<circle cx="790" cy="118" r="6" fill="none" stroke="#CBD5E1" stroke-width="1.8" stroke-dasharray="3 3"></circle><text x="790" y="98" text-anchor="middle">guideline</text><text x="790" y="142" text-anchor="middle">2024</text></g>' +
      '<text x="280" y="20" text-anchor="middle" font-size="13" font-weight="700" fill="#0F172A">returned</text>' +
      '<text x="715" y="20" text-anchor="middle" font-size="13" font-weight="700" fill="#94A3B8">not returned</text></svg>';
  }

  /* ── cite ───────────────────────────────────────────────────────────── */
  $('#copybib').addEventListener('click', function () {
    var b = this;
    try { navigator.clipboard.writeText($('#bib').textContent); } catch (e) { /* no clipboard */ }
    b.textContent = 'Copied';
    setTimeout(function () { b.textContent = 'Copy BibTeX'; }, 1600);
  });

  /* ── boot ───────────────────────────────────────────────────────────── */
  rules();
  Promise.all([
    fetch('data/stats.json').then(function (r) { return r.json(); }),
    fetch('data/catalog.json').then(function (r) { return r.json(); })
  ]).then(function (res) {
    STATS = res[0];
    overview(STATS);
    catalog(res[1], STATS);
    show((location.hash || '#overview').slice(1));
  }).catch(function (e) {
    $('#statrow').innerHTML = '<div class="card text-sm">Could not load the site data: ' +
      esc(e.message) + '</div>';
  });
})();
