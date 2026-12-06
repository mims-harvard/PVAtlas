/* The PVAtlas site.
 *
 * Two data files back this page, data/stats.json and data/catalog.json, and
 * neither carries a line of any guideline: the catalogue holds citations, the
 * statistics hold counts. Everything else below is a description of the
 * environment itself -- its records, its actions, its rules and its pipeline --
 * which is ours to describe. Nothing here can call a server, and there is no
 * server to call: the query actions run from the repository.
 */
(function () {
  'use strict';

  var PAL = ['#1F4E6E', '#2E5E7E', '#81A3CC', '#59ACBD', '#CB7893', '#CB7893',
             '#59ACBD', '#1F4E6E', '#2E5E7E', '#81A3CC', '#A8A167', '#CB7893'];
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var fmt = function (n) { return (n == null ? '—' : Number(n).toLocaleString('en-US')); };
  var esc = function (s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  };
  function colorFor(key) {
    var h = 0;
    for (var i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) >>> 0;
    return PAL[h % PAL.length];
  }
  var CAL = '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
    'stroke-width="2" stroke-linecap="round" aria-hidden="true" style="flex:none;margin-top:2px">' +
    '<rect x="3" y="5" width="18" height="16" rx="2"></rect><path d="M3 10h18M8 3v4M16 3v4"></path></svg>';

  /* ── tabs ───────────────────────────────────────────────────────────── */
  var TABS = ['overview', 'records', 'actions', 'rules', 'verifier', 'catalogue', 'cite'];
  var ALIAS = { pipeline: 'records', guidelines: 'catalogue', verifiers: 'verifier' };
  function resizeCharts() { Object.keys(ECH).forEach(function (k) { ECH[k].resize(); }); }
  window.addEventListener('resize', resizeCharts);

  function show(name) {
    if (ALIAS[name]) name = ALIAS[name];
    if (TABS.indexOf(name) < 0) name = 'overview';
    $$('.tabpane').forEach(function (p) { p.classList.toggle('hidden', p.id !== 'tab-' + name); });
    $$('#tabs .tab-btn').forEach(function (b) { b.classList.toggle('active', b.dataset.tab === name); });
    if (location.hash !== '#' + name) history.replaceState(null, '', '#' + name);
    window.scrollTo(0, 0);
    setTimeout(function () { resizeCharts(); replayCharts('tab-' + name); }, 30);
  }
  /* A chart in a hidden pane was laid out at zero width and never got to draw
     itself. Re-setting its option on the way in gives it its entry animation,
     which is also the cheapest way to say that this is measured data. */
  function replayCharts(paneId) {
    if (REDUCE) return;
    var pane = document.getElementById(paneId);
    if (!pane) return;
    Object.keys(ECH).forEach(function (k) {
      var el = $(k);
      if (el && pane.contains(el) && OPTS[k]) ECH[k].setOption(OPTS[k], true);
    });
  }
  $('#tabs').addEventListener('click', function (e) {
    var b = e.target.closest('.tab-btn');
    if (b) show(b.dataset.tab);
  });
  document.addEventListener('click', function (e) {
    var a = e.target.closest('a[href^="#"]');
    if (a && TABS.indexOf(a.getAttribute('href').slice(1)) >= 0) {
      e.preventDefault();
      show(a.getAttribute('href').slice(1));
    }
  });
  window.addEventListener('hashchange', function () { show((location.hash || '#overview').slice(1)); });

  /* ── charts ─────────────────────────────────────────────────────────── */
  var ECH = {}, OPTS = {};
  var REDUCE = window.matchMedia &&
               window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  function chart(id, option) {
    var el = $(id);
    if (!el || !window.echarts) return;
    if (!REDUCE) {
      option.animationDuration = 850;
      option.animationEasing = 'cubicOut';
      option.animationDelay = function (i) { return i * 32; };
    }
    var c = echarts.init(el);
    c.setOption(option);
    ECH[id] = c;
    OPTS[id] = option;
  }
  var AX = { axisLine: { lineStyle: { color: '#E1E7ED' } },
             axisLabel: { color: '#4A5A68', fontSize: 11 },
             splitLine: { lineStyle: { color: '#F5F7FA' } } };

  function bar(id, pairs, horizontal, color) {
    var names = pairs.map(function (p) { return p[0]; });
    var vals = pairs.map(function (p) { return p[1]; });
    var cat = { type: 'category', data: names, axisLine: AX.axisLine, axisTick: { show: false },
                axisLabel: { color: '#3A4A58', fontSize: 11 } };
    var val = { type: 'value', axisLine: { show: false }, axisLabel: AX.axisLabel,
                splitLine: AX.splitLine };
    chart(id, {
      grid: { left: horizontal ? 124 : 44, right: 36, top: 14, bottom: 28 },
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      xAxis: horizontal ? val : cat,
      yAxis: horizontal ? Object.assign({}, cat, { inverse: true }) : val,
      series: [{ type: 'bar', barMaxWidth: 16,
        data: vals.map(function (v, i) {
          return { value: v, itemStyle: { color: color || colorFor(names[i]), borderRadius: 0 } };
        }),
        label: { show: true, position: horizontal ? 'right' : 'top', fontSize: 10, color: '#4A5A68',
                 formatter: function (p) { return fmt(p.value); } } }]
    });
  }

  /* ── overview ───────────────────────────────────────────────────────── */
  function overview(S) {
    var cells = [
      ['Guidelines', fmt(S.corpus_as_measured.guidelines),
       'from ' + S.corpus_as_measured.organizations + ' organizations, with 12 region tags'],
      ['ICSRs', '1.1M+', 'from over 200 countries and territories'],
      ['Query actions', '9', 'each limited by the date and region of the case'],
      ['Drug associations', '1,255,810', 'for 11,436 drugs and 2,103 diseases']
    ];
    var hs = $('#hero-sub');
    if (hs) {
      hs.innerHTML = fmt(S.corpus_as_measured.guidelines) + ' guidelines &middot; ' +
        fmt(S.corpus_as_measured.organizations) + ' organizations &middot; more than 1.1 million ICSRs &middot; ' +
        'nine query actions';
    }

    $('#statrow').innerHTML = cells.map(function (c, i) {
      return '<div class="stat-card" style="--act:' + PAL[i % PAL.length] + '">' +
                          '<div class="small-caps">' + esc(c[0]) + '</div>' +
             '<div class="stat-n text-2xl md:text-3xl font-semibold mt-1" data-v="' +
             esc(c[1]) + '">' + esc(c[1]) + '</div>' +
             '<div class="text-xs text-muted mt-1 leading-snug">' + esc(c[2]) + '</div></div>';
    }).join('');

    /* The guidelines page. Organizations are grouped as the paper names them,
       international, regional and national. Three plain panels follow: who
       issued the guidelines, what they cover and where they apply. */
    var pv = S.pv_guidelines || 0, cl = S.clinical_guidelines || 0, tot = pv + cl;
    var split = S.by_organization_pv || {};
    var C_PV = '#1F4E6E', C_CL = '#2E5E7E', C_REG = '#2E5E7E';
    var ORG_GROUPS = [
      ['International', C_CL, [['WHO'], ['ICH'], ['CIOMS'], ['KDIGO']]],
      ['Regional', C_REG, [['ESMO', 'Europe'], ['EMA', 'European Union']]],
      ['National', C_PV, [['NICE', 'United Kingdom'], ['USPSTF', 'United States'], ['NIH', 'United States'],
        ['JCQHC', 'Japan'], ['FDA', 'United States'], ['AAFP', 'United States'], ['TGA', 'Australia'],
        ['MHRA', 'United Kingdom'], ['APA', 'United States'], ['NMPA', 'China'], ['PPB_KE', 'Kenya'],
        ['PMDA', 'Japan']]]
    ];
    var ORG_NAME = { PPB_KE: 'PPB' };
    function orgTotal(o) { return split[o] ? split[o][0] + split[o][1] : 0; }
    var og = $('#g-orgs');
    if (og) og.innerHTML = ORG_GROUPS.map(function (g) {
      var items = g[2].filter(function (o) { return split[o[0]]; });
      var sum = items.reduce(function (acc, o) { return acc + orgTotal(o[0]); }, 0);
      return '<div class="og-row"><div class="og-head"><div class="og-name">' + g[0] + '</div>' +
        '<div class="og-sub">' + items.length + ' organizations &middot; ' + fmt(sum) + ' guidelines</div></div>' +
        '<div class="og-chips">' + items.map(function (o) {
          return '<span class="og-chip" style="border-color:' + g[1] + '">' +
            '<i style="background:' + g[1] + '"></i><b>' + esc(ORG_NAME[o[0]] || o[0]) + '</b>' +
            (o[1] ? '<em>' + esc(o[1]) + '</em>' : '') + '<span>' + fmt(orgTotal(o[0])) + '</span></span>';
        }).join('') + '</div></div>';
    }).join('');

    function hbar(label, parts, max, total) {
      return '<div class="hb-row" title="' + esc(label) + ': ' + fmt(total) + '"><div class="hb-l">' + esc(label) +
        '</div><div class="hb-t">' + parts.map(function (q) {
          return q[0] > 0 ? '<i style="width:' + Math.max(q[0] / max * 100, 0.6).toFixed(2) + '%;background:' + q[1] + '"></i>' : '';
        }).join('') + '<span>' + fmt(total) + '</span></div></div>';
    }
    var okeys = Object.keys(split).sort(function (x, y) { return orgTotal(y) - orgTotal(x); });
    var top = okeys.slice(0, 6), rest = okeys.slice(6);
    var omax = orgTotal(top[0]);
    var rp = rest.reduce(function (acc, o) { return acc + split[o][0]; }, 0);
    var rc = rest.reduce(function (acc, o) { return acc + split[o][1]; }, 0);
    var gw = $('#g-who');
    if (gw) gw.innerHTML = top.map(function (o) {
      return hbar(ORG_NAME[o] || o, [[split[o][0], C_PV], [split[o][1], C_CL]], omax, orgTotal(o));
    }).join('') + hbar(rest.length + ' more organizations', [[rp, C_PV], [rc, C_CL]], omax, rp + rc);

    var gc = $('#g-cover');
    if (gc) gc.innerHTML = '<div class="cv-bar"><i style="width:' + (pv / tot * 100).toFixed(2) + '%;background:' + C_PV +
      '"></i><i style="width:' + (cl / tot * 100).toFixed(2) + '%;background:' + C_CL + '"></i></div>' +
      '<div class="cv-leg"><span><i style="background:' + C_PV + '"></i>Pharmacovigilance <b>' + fmt(pv) + '</b></span>' +
      '<span><i style="background:' + C_CL + '"></i>Clinical <b>' + fmt(cl) + '</b></span></div>';

    var RNAME = { UK: 'United Kingdom', ALL: 'International', US: 'United States' };
    var rkeys = Object.keys(S.by_region);
    var rhead = rkeys.slice(0, 7);
    var rtail = rkeys.slice(7).reduce(function (acc, k) { return acc + S.by_region[k]; }, 0);
    var rmax = S.by_region[rhead[0]];
    var gr = $('#g-where');
    if (gr) gr.innerHTML = rhead.map(function (k) {
      return hbar(RNAME[k] || k, [[S.by_region[k], C_REG]], rmax, S.by_region[k]);
    }).join('') + (rtail ? hbar('Other regions', [[rtail, C_REG]], rmax, rtail) : '');

    var yrs = Object.keys(S.by_year).filter(function (y) { return +y >= 1990 && +y <= 2025; }).sort();
    chart('#ch-year', {
      grid: { left: 40, right: 16, top: 12, bottom: 24 },
      tooltip: { trigger: 'axis' },
      xAxis: Object.assign({ type: 'category', data: yrs, axisTick: { show: false } }, AX),
      yAxis: Object.assign({ type: 'value' }, AX, { axisLine: { show: false } }),
      series: [{ type: 'line', smooth: true, symbol: 'none',
        lineStyle: { width: 2.2, color: '#81A3CC' },
        areaStyle: { color: 'rgba(129,163,204,0.14)' },
        data: yrs.map(function (y) { return S.by_year[y]; }) }]
    });
    /* The two graph totals in the prose above the schema. They are read
       from stats.json so the page cannot drift from the counted graph. */
    var kn = $('#kg-n'), ke = $('#kg-e');
    if (kn) kn.textContent = fmt(S.graph.nodes);
    if (ke) ke.textContent = (S.graph.edges / 1e6).toFixed(1) + 'M';

    var nt = S.graph.node_types || {};
    bar('#ch-kg', Object.keys(nt).map(function (k) {
      return [k.replace(/_/g, ' '), nt[k]]; }), true, '#59ACBD');
  }

  /* ── records ────────────────────────────────────────────────────────── */
  var RECORDS = [
    { name: 'Guidelines', live: 'fixed index', color: '#1F4E6E',
      ref: '[G_\u2026]', acts: ['search_pv_guideline', 'search_clinical_guideline'],
      n: '4,078', unit: 'guidelines from 19 organizations',
      rows: [['Sections', '299,850'], ['With clinical or safety content', '146,956'],
             ['Tables kept', '25,665'],
             ['Region tags', '12'], ['Organizations', '19']],
      body: 'Each guideline carries the tag of the region in which it applies. The guidelines ' +
            'of ICH, CIOMS and WHO are global and are returned for every case.',
      when: 'publication year of the guideline', dated: true,
      nope: 'The text of each guideline stays with its publisher.' },
    { name: 'Drug labels', live: 'queried live', color: '#1F4E6E',
      ref: '[L_\u2026]', acts: ['search_drug_label'],
      n: '3', unit: 'sources of drug labels',
      rows: [['openFDA', 'FDA Structured Product Labeling'],
             ['DailyMed', 'the original SPL files'],
             ['EMA', 'summaries of product characteristics']],
      body: 'The drug label states whether an adverse drug reaction is expected. PVAtlas ' +
            'maps brand names and salt forms to one ingredient through RxNorm.',
      when: 'effective date of the label version in force at the date of the case', dated: true },
    { name: 'ICSRs', live: 'queried live, and one private index', color: '#1F4E6E',
      ref: '[F_\u2026]', acts: ['search_faers_signal'],
      n: '1.1M+', unit: 'cases from over 200 countries and territories',
      rows: [['FAERS, through openFDA', '~28M since 2004'],
             ['Marketing authorization holder', '1.1M+ cases, 2000 to 2022'],
             ['Counts returned', 'N, n_drug, n_AE, n_drug,AE']],
      body: 'A FAERS query returns the four counts that disproportionality analysis needs. ' +
            'The cases of the marketing authorization holder include the suspected and ' +
            'concomitant drugs, the outcomes and the case narrative.',
      when: 'receipt date of the report', dated: true,
      nope: 'The cases of the marketing authorization holder are confidential and are not released.' },
    { name: 'MedDRA', live: 'one fixed version', color: '#1F4E6E',
      ref: '[M_\u2026]', acts: ['lookup_meddra_code'],
      n: '91,317', unit: 'distinct MedDRA codes, through UMLS',
      rows: [['Preferred terms', '26,641'], ['Lowest level terms', '79,661'],
             ['High level terms', '1,738'], ['High level group terms', '337'],
             ['System organ classes', '27'], ['Standardised queries', '230']],
      body: 'PVAtlas returns the hierarchy of each preferred term up to its system organ class.',
      when: 'no date, because a dictionary has one version', dated: false,
      nope: 'MedDRA and UMLS require licenses from the MSSO and the NLM.' },
    { name: 'Drug safety associations', live: 'one fixed version', color: '#1F4E6E',
      ref: '[K_\u2026]', acts: ['search_drug_adverse_effects', 'search_drug_interactions',
                            'search_drug_class_safety'],
      n: '1,255,810', unit: 'associations in the drug safety graph',
      rows: [['Drug–drug', '1,176,039'], ['Drug–disease', '68,853'],
             ['Drug–phenotype', '10,918'], ['Drugs', '11,436'],
             ['Diseases', '2,103'], ['Phenotypes', '501']],
      body: 'The associations come from OptimusKG (version 0.37.0), a curated knowledge graph ' +
            'that combines DrugBank, the EMA, the Gene Ontology, the Human Phenotype Ontology ' +
            'and KEGG, and they use standard identifiers.',
      when: 'no date, because the graph has one version', dated: false },
    { name: 'Drug pharmacology', live: 'one fixed version', color: '#1F4E6E',
      ref: '[L_\u2026] [K_\u2026]', acts: ['lookup_drug_pharmacology'],
      n: '13,116', unit: 'drugs with their mechanism',
      rows: [['Linked to', 'targets and interacting proteins'],
             ['And to', 'processes, functions, pathways'],
             ['And to', 'tissues, organs, diseases, phenotypes']],
      body: 'These relations come from the same version of OptimusKG. The targets of each ' +
            'drug and the pathways of these targets inform the assessment of causality.',
      when: 'no date, because the graph has one version', dated: false }
  ];

  /* The front page's search is the catalogue's search, reached early. The
     citations are already on this page; nothing is asked of a server. */
  function findInCatalogue(q) {
    var box = $('#c-q');
    if (!box) return;
    box.value = q;
    show('catalogue');
    if (typeof Event === 'function') box.dispatchEvent(new Event('input'));
    setTimeout(function () { box.focus(); }, 40);
  }
  var hq = $('#hero-q');
  if (hq) {
    hq.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' && this.value.trim()) findInCatalogue(this.value.trim());
    });
  }
  /* An action name anywhere on the site is a link into the console. */
  document.addEventListener('click', function (e) {
    var b = e.target.closest ? e.target.closest('.goact') : null;
    if (!b) return;
    show('actions');
    openAction(b.getAttribute('data-goto'));
  });

  function records() {
    $('#record-cards').innerHTML = RECORDS.map(function (r) {
      return '<div class="card rec">' +
        '<div class="flex items-start justify-between gap-3">' +
          '<h3 class="text-lg font-semibold" style="color:' + r.color + '">' + esc(r.name) + '</h3>' +
          '<span class="act-badge">' + esc(r.live) + '</span></div>' +
        '<div><div class="rec-n" style="color:' + r.color + '">' + esc(r.n) + '</div>' +
        '<div class="rec-sub">' + esc(r.unit) + '</div></div>' +
        '<dl>' + r.rows.map(function (x) {
          return '<dt>' + esc(x[0]) + '</dt><dd>' + esc(x[1]) + '</dd>'; }).join('') + '</dl>' +
        '<details class="more rec-more"><summary>' +
          (r.nope ? 'What it is, and what is not published' : 'What it is') + '</summary>' +
          '<p class="text-sm leading-relaxed mt-3">' + esc(r.body) + '</p>' +
          (r.nope ? '<p class="nope mt-2"><strong>Not published.</strong> ' + esc(r.nope) +
                    '</p>' : '') + '</details>' +
        '<div class="when ' + (r.dated ? 'dated' : 'undated') + '">' + CAL +
        '<span>Bounded by ' + (r.dated ? 'the ' : '') + esc(r.when) + '</span></div></div>';
    }).join('');
  }

  /* ── actions and rules ──────────────────────────────────────────────── */
  /* One flat list: group, colour, name, reference-id shape, what it queries,
     what the cutoff lands on, and whether the source carries a date at all. */
  var ACTS = [
    ['Guidelines', '#1F4E6E', 'search_pv_guideline', '[G_…]',
     'Causality criteria, seriousness and expectedness, expedited reporting timelines, RUCAM and DILI scoring, signal detection, MedDRA coding.',
     'publication year of the guideline', true],
    ['Guidelines', '#1F4E6E', 'search_clinical_guideline', '[G_…]',
     'Clinical guidance on the management of the disease in the case.',
     'publication year of the guideline', true],
    ['Drug profiles', '#2E5E7E', 'search_drug_label', '[L_…]',
     'Adverse reactions, interactions, contraindications, boxed warnings, use in pregnancy and in children. The label states whether a reaction is expected.',
     'effective date of the version in force on the date of the case', true],
    ['Drug profiles', '#2E5E7E', 'lookup_drug_pharmacology', '[L_…] [K_…]',
     'Targets, pathways, tissues and processes of a drug, which inform the assessment of causality.',
     'no date, because the graph has one version', false],
    ['Drug profiles', '#2E5E7E', 'search_drug_adverse_effects', '[K_…]',
     'Known associations between a drug and adverse events, from the drug safety graph.',
     'no date, because the graph has one version', false],
    ['Drug profiles', '#2E5E7E', 'search_drug_interactions', '[K_…]',
     'Interactions between a suspected drug and the concomitant drugs of the case.',
     'no date for the graph, and the effective date for a returned label section', false],
    ['Drug profiles', '#2E5E7E', 'search_drug_class_safety', '[K_…]',
     'Reports of the same reaction for other drugs of the class.',
     'no date, because the graph has one version', false],
    ['ICSRs', '#81A3CC', 'search_faers_signal', '[F_…]',
     'FAERS through openFDA: reactions, and the four counts from which PRR, ROR and IC follow.',
     'receipt date of the report', true],
    ['Coding', '#59ACBD', 'lookup_meddra_code', '[M_…]',
     'The chain for a term: preferred term, high level term and group, system organ class.',
     'no date, because a dictionary has one version', false]
  ];
  var REFIDS = [['[G_…]', 'a guideline section'], ['[L_…]', 'a drug label section'],
                ['[K_…]', 'a node or relation of the graph'], ['[F_…]', 'a FAERS result'],
                ['[M_…]', 'a MedDRA term']];
  var DATES = [
    ['FAERS', 'receipt date of the report', 0],
    ['Cases of the marketing authorization holder', 'receipt date of the case', 0],
    ['Drug labels', 'effective date of the label version', 0],
    ['Guidelines', 'publication year of the guideline', 0],
    ['MedDRA', 'no date, because a dictionary has one version', 1],
    ['Drug safety graph', 'no date, because the graph has one version', 1]
  ];

  /* data/actions.json, keyed by name. Written by scripts/build_site_data.py
     out of configs/actions.yaml, so the page cannot drift from the schema the
     agent is handed. */
  var SCHEMA = {};

  function kv(k, v) {
    return '<div class="p-k"><code>' + esc(k) + '</code></div><div class="p-v">' + v + '</div>';
  }

  /* Short wording for the page. The full text that the agent reads stays in the
     fold at the bottom of each action. */
  var SHORT_LEAD = {
    search_pv_guideline: 'Search pharmacovigilance guidelines.',
    search_clinical_guideline: 'Search clinical practice guidelines.',
    search_drug_label: 'Search the official drug label from the FDA or the EMA.',
    lookup_drug_pharmacology: 'Look up how a drug works in the body.',
    search_drug_adverse_effects: 'Look up the known adverse effects of a drug.',
    search_drug_interactions: 'Look up the interactions of a drug.',
    search_drug_class_safety: 'Look at the safety of the whole drug class.',
    search_faers_signal: 'Search FAERS for case counts and the most reported events.',
    lookup_meddra_code: 'Look up the MedDRA codes for an adverse event term.'
  };
  var SHORT_PARAM = {
    'search_pv_guideline.query': 'What to look for. Example: ICH E2A definition of a serious adverse event.',
    'search_pv_guideline.region': 'The region of the case. Global guidelines are always returned too.',
    'search_clinical_guideline.query': 'What to look for. Example: NICE guideline for rheumatoid arthritis.',
    'search_clinical_guideline.region': 'The region of the case. Global guidelines are always returned too.',
    'search_drug_label.drug': 'Generic name of the drug. Example: warfarin.',
    'search_drug_label.section': 'The part of the label to return. The default is adverse_reactions.',
    'lookup_drug_pharmacology.drug': 'Generic name of the drug. Example: ibuprofen.',
    'search_drug_adverse_effects.drug': 'Name of the drug. Example: ibuprofen.',
    'search_drug_interactions.drug': 'Name of the drug. Example: warfarin.',
    'search_drug_interactions.concomitant_drug': 'A second drug to check. If left out, all known interactions are returned.',
    'search_drug_class_safety.drug': 'Name of the drug. PVAtlas looks at its whole drug class.',
    'search_faers_signal.drug': 'Name of the drug. Example: warfarin.',
    'search_faers_signal.event': 'An adverse event to check, as a MedDRA term. This one is optional.',
    'lookup_meddra_code.term': 'The adverse event term as written in the case. Example: blood pressure increased.'
  };

  function openAction(name) {
    var a = null, i;
    for (i = 0; i < ACTS.length; i++) if (ACTS[i][2] === name) a = ACTS[i];
    if (!a) return;
    $$('.act-pick').forEach(function (b) {
      b.classList.toggle('on', b.getAttribute('data-act') === name);
    });
    var sc = SCHEMA[name] || { params: [], description: { lead: '', blocks: [] } };
    var args = sc.params.map(function (p0) {
      return '  "' + p0.name + '": ' + (p0.enum.length ? '"' + p0.enum[0] + '"' : '"\u2026"');
    }).join(',\n');
    var ret = RETURNS[name] || RETURNS._default;

    $('#act-detail').innerHTML =
      '<div class="d-head" style="--act:' + a[1] + '">' +
        '<code class="d-name">' + esc(name) + '</code>' +
        '<span class="act-badge">' + esc(a[3]) + '</span>' +
        '<span class="act-when ' + (a[6] ? 'dated' : 'undated') + '">' +
        (a[6] ? 'dated' : 'no date') + '</span></div>' +
      '<p class="d-lead">' + esc(SHORT_LEAD[name] || sc.description.lead || a[4]) + '</p>' +

      '<div class="d-sec">Parameters</div>' +
      '<div class="params">' + sc.params.map(function (p0) {
        return kv(p0.name + (p0.required ? '*' : ''),
          '<span class="p-t">' + esc(p0.type) + '</span>' +
          (p0.enum.length ? p0.enum.map(function (e0) {
            return '<span class="p-e">' + esc(e0) + '</span>'; }).join('') : '') +
          '<div class="p-d">' + esc(SHORT_PARAM[name + '.' + p0.name] || p0.description) + '</div>');
      }).join('') + '</div>' +
      (sc.params.some(function (p0) { return p0.required; })
        ? '<p class="d-note">* required. PVAtlas sets the date from the case.</p>'
        : '') +

      '<div class="d-grid">' +
        '<div><div class="d-sec">Query</div><pre class="wire-pre">{"name": "' + esc(name) +
          '",\n "arguments": {\n' + esc(args) + '\n }}</pre></div>' +
        '<div><div class="d-sec">Returned records</div><pre class="wire-pre">' + esc(ret) + '</pre></div>' +
      '</div>' +

      (sc.description.blocks.length
        ? '<details class="more mt-4"><summary>What the agent is told about this action' +
          '</summary><div class="d-blocks">' + sc.description.blocks.map(function (b) {
            return '<div class="d-b"><div class="d-b-k">' + esc(b[0]) + '</div>' +
                   '<div class="d-b-v">' + esc(b[1]) + '</div></div>';
          }).join('') + '</div></details>'
        : '');
  }

  /* The answer each action returns, field for field as src/pvatlas/server.py
     declares it. Values are placeholders: this site publishes no record. */
  var ENV = '\n "as_of_date": "20210304",\n "date_basis": "\u2026",\n "date_gated": true,' +
            '\n "num_dropped_after_cutoff": 2,\n "num_undated": 1\n}';
  var ENV0 = '\n "as_of_date": "20210304",\n "date_basis": "nothing: no per-record date",' +
             '\n "date_gated": false\n}';
  var RETURNS = {
    search_pv_guideline:
      '{\n "success": true,\n "sections": [\n   {"ref_id": "[G_7]",' +
      '\n    "guideline_id": "guideline_\u2026",\n    "title": "\u2026",' +
      '\n    "organization": "ICH", "year": 1994,\n    "text": "\u2026"}\n ],' + ENV,
    search_drug_label:
      '{\n "success": true,\n "sections": [\n   {"ref_id": "[L_2]", "drug": "\u2026",' +
      '\n    "section": "adverse_reactions",\n    "effective_time": "20201118",' +
      '\n    "source": "openFDA", "text": "\u2026"}\n ],' + ENV,
    search_faers_signal:
      '{\n "success": true,\n "counts": {"N": \u2026, "n_drug": \u2026,' +
      '\n            "n_AE": \u2026, "n_drug_AE": \u2026},\n "ref_id": "[F_1]",' + ENV,
    lookup_meddra_code:
      '{\n "success": true,\n "ref_id": "[M_1]",\n "term": "\u2026", "level": "PT",' +
      '\n "hlt": "\u2026", "hlgt": "\u2026", "soc": "\u2026",' + ENV0,
    _default:
      '{\n "success": true,\n "entities": [{"ref_id": "[K_3]", "name": "\u2026"}],' +
      '\n "subgraph": {"nodes": [\u2026], "edges": [\u2026]},' + ENV0
  };

  function actions() {
    /* The nine actions fall into four groups and arrive already in group
       order, so one pass collects them without sorting. */
    var GRPS = [];
    ACTS.forEach(function (a) {
      var g = GRPS[GRPS.length - 1];
      if (!g || g.name !== a[0]) { g = { name: a[0], color: a[1], rows: [] }; GRPS.push(g); }
      g.rows.push(a);
    });
    $('#act-rail').innerHTML = GRPS.map(function (g) {
      return '<div class="act-grp">' +
        '<div class="act-grp-h small-caps" style="color:' + g.color + '">' + esc(g.name) +
        '<span class="act-grp-n">' + g.rows.length + '</span></div>' +
        g.rows.map(function (a) {
          return '<button class="act-pick" data-act="' + esc(a[2]) + '" style="--act:' + a[1] +
            '"><code>' + esc(a[2]) + '</code>' +
            '<span class="act-when ' + (a[6] ? 'dated' : 'undated') + '">' +
            (a[6] ? 'dated' : 'no date') + '</span></button>';
        }).join('') + '</div>';
    }).join('');
    $('#act-rail').addEventListener('click', function (e) {
      var b = e.target.closest ? e.target.closest('.act-pick') : null;
      if (b) openAction(b.getAttribute('data-act'));
    });

    $('#refids').innerHTML = REFIDS.map(function (r) {
      return '<div class="flex items-baseline gap-2 text-sm">' +
        '<code class="font-mono text-xs font-semibold">' + esc(r[0]) + '</code>' +
        '<span class="text-muted">' + esc(r[1]) + '</span></div>';
    }).join('');

    $('#datetable').innerHTML = '<tbody>' + DATES.map(function (d) {
      return '<tr style="border-bottom:1px solid var(--hairline)">' +
        '<td class="px-4 py-3 font-medium" style="color:var(--ink)">' + esc(d[0]) + '</td>' +
        '<td class="px-4 py-3"' + (d[2] ? ' style="color:var(--muted)"' : '') + '>' +
        esc(d[1]) + '</td></tr>';
    }).join('') + '</tbody>';

    $('#timeline').innerHTML =
      '<svg viewBox="0 0 900 190" width="100%" style="max-width:860px" role="img" aria-label="PVAtlas returns the records dated before the case and leaves out later records.">' +
      '<defs><marker id="ar" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">' +
      '<path d="M0 0 L8 4 L0 8 z" fill="#D5DCE3"></path></marker></defs>' +
      '<line x1="40" y1="118" x2="860" y2="118" stroke="#D5DCE3" stroke-width="1.6" marker-end="url(#ar)"></line>' +
      '<line x1="520" y1="46" x2="520" y2="150" stroke="#81A3CC" stroke-width="2.4"></line>' +
      '<text x="520" y="36" text-anchor="middle" font-size="14" font-weight="700" fill="#81A3CC">date of the case</text>' +
      '<text x="520" y="170" text-anchor="middle" font-size="13" fill="#81A3CC">2021-03-04</text>' +
      '<g font-size="13" fill="#1A2430">' +
      '<circle cx="120" cy="118" r="6" fill="#2E5E7E"></circle><text x="120" y="98" text-anchor="middle">FAERS report</text><text x="120" y="142" text-anchor="middle" fill="#4A5A68">2016</text>' +
      '<circle cx="270" cy="118" r="6" fill="#59ACBD"></circle><text x="270" y="98" text-anchor="middle">guideline</text><text x="270" y="142" text-anchor="middle" fill="#4A5A68">2019</text>' +
      '<circle cx="420" cy="118" r="6" fill="#1F4E6E"></circle><text x="420" y="98" text-anchor="middle">label version</text><text x="420" y="142" text-anchor="middle" fill="#4A5A68">2020-11</text></g>' +
      '<g font-size="13" fill="#8A96A3">' +
      '<circle cx="640" cy="118" r="6" fill="none" stroke="#D5DCE3" stroke-width="1.8" stroke-dasharray="3 3"></circle><text x="640" y="98" text-anchor="middle">label revision</text><text x="640" y="142" text-anchor="middle">2022-08</text>' +
      '<circle cx="790" cy="118" r="6" fill="none" stroke="#D5DCE3" stroke-width="1.8" stroke-dasharray="3 3"></circle><text x="790" y="98" text-anchor="middle">guideline</text><text x="790" y="142" text-anchor="middle">2024</text></g>' +
      '<text x="280" y="20" text-anchor="middle" font-size="13" font-weight="700" fill="#1A2430">returned</text>' +
      '<text x="715" y="20" text-anchor="middle" font-size="13" font-weight="700" fill="#8A96A3">not returned</text></svg>';
  }

  /* ── pipeline ───────────────────────────────────────────────────────── */
  var STEPS = [
    ['Parse', 'PDF → Markdown → section tree',
     'PVAtlas converts each guideline to Markdown and rebuilds its section tree. Tables ' +
     'are kept.',
     [['Guidelines', '4,078'], ['Sections', '299,850'], ['Tables', '25,665']]],
    ['Mark', 'sections with clinical or safety content',
     'An LLM marks each section that carries clinical or safety content. Tables of ' +
     'contents and reference lists stay unmarked, and no section is deleted.',
     [['Marked', '146,956'], ['Found in a second pass', '2,323'], ['Deleted', '0']]],
    ['Index', 'MedCPT embeddings in FAISS',
     'PVAtlas embeds every section with MedCPT and stores the embeddings in FAISS.',
     [['Embedded', 'all 299,850'], ['Encoder', 'MedCPT'], ['Index', 'FAISS']]]
  ];
  /* Same visual language as the verifier scores, so a reader who has seen one
     weighted list on this site can read the other without relearning it. */
  function weights(id, rows, color) {
    var max = Math.max.apply(null, rows.map(function (r) { return r[1]; }));
    $(id).innerHTML = rows.map(function (r) {
      return '<div class="wrow">' +
        '<div class="wrow-l"><div class="wrow-n">' + esc(r[0]) + '</div>' +
        '<div class="wrow-d">' + esc(r[2] || '') + '</div></div>' +
        '<div class="wrow-b"><span class="wrow-track"></span>' +
        '<span class="wrow-fill" style="width:' + (100 * r[1] / max).toFixed(1) +
        '%;background:' + color + '"></span></div>' +
        '<div class="wrow-v">' + r[1].toFixed(2) + '</div></div>';
    }).join('');
  }

  function pipeline() {
    $('#steps').innerHTML = STEPS.map(function (s, i) {
      return '<div class="step"><div class="flex items-center gap-2 mb-2">' +
        '<span class="step-n">' + (i + 1) + '</span>' +
        '<h3 class="text-lg font-semibold">' + esc(s[0]) + '</h3></div>' +
        '<div class="rec-sub mb-2">' + esc(s[1]) + '</div>' +
        '<p class="text-sm leading-relaxed mb-3">' + esc(s[2]) + '</p>' +
        '<div class="rec"><dl>' + s[3].map(function (x) {
          return '<dt>' + esc(x[0]) + '</dt><dd>' + esc(x[1]) + '</dd>'; }).join('') +
        '</dl></div></div>';
    }).join('');
  }

  /* ── catalogue ──────────────────────────────────────────────────────── */
  var CAT = [], FUSE = null, shown = 0, PAGE = 60, filtered = [], facet = { org: null, region: null };

  function renderRows(reset) {
    if (reset) { shown = 0; $('#c-rows').innerHTML = ''; }
    var slice = filtered.slice(shown, shown + PAGE);
    $('#c-rows').insertAdjacentHTML('beforeend', slice.map(function (r) {
      var title = r.url
        ? '<a href="' + esc(r.url) + '" target="_blank" rel="noopener noreferrer" class="hover:underline">' +
          esc(r.title) + '</a>'
        : esc(r.title);
      return '<div class="cat-row"><span class="leading-snug cat-t">' + title +
        (r.pv ? ' <span class="pvtag">PV</span>' : '') +
        '</span><span>' + esc(r.organization) + '</span><span>' +
        esc(r.region || '—') + '</span><span class="cat-y">' + esc(r.year || '—') +
        '</span></div>';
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

  function catalogue(rows, S) {
    /* Newest first. In file order the first screen is a dozen documents from
       whichever organization sorts first, which reads as a dump. */
    CAT = rows.slice().sort(function (x, y) {
      return (parseInt(y.year, 10) || 0) - (parseInt(x.year, 10) || 0);
    });
    rows = CAT;
    if (window.Fuse) FUSE = new Fuse(rows, { keys: ['title'], threshold: 0.34, ignoreLocation: true });
    var orgs = Object.keys(S.by_organization).slice(0, 10);
    var regs = Object.keys(S.by_region).slice(0, 8);
    $('#c-facets').innerHTML =
      orgs.map(function (o) { return '<button class="facet" data-k="org" data-v="' + esc(o) +
        '" aria-pressed="false">' + esc(o) + '<span class="facet-n">' +
        fmt(S.by_organization[o]) + '</span></button>'; }).join('') +
      '<span class="w-full"></span>' +
      regs.map(function (o) { return '<button class="facet" data-k="region" data-v="' + esc(o) +
        '" aria-pressed="false">' + esc(o) + '<span class="facet-n">' +
        fmt(S.by_region[o]) + '</span></button>'; }).join('');
    $('#c-facets').addEventListener('click', function (e) {
      var b = e.target.closest('.facet');
      if (!b) return;
      facet[b.dataset.k] = facet[b.dataset.k] === b.dataset.v ? null : b.dataset.v;
      $$('.facet').forEach(function (x) {
        x.setAttribute('aria-pressed', String(facet[x.dataset.k] === x.dataset.v));
      });
      applyFilters();
    });
    $('#c-q').addEventListener('input', applyFilters);
    $('#c-more').addEventListener('click', function () { renderRows(false); });
    applyFilters();
  }

  /* ── cite ───────────────────────────────────────────────────────────── */
  $('#copybib').addEventListener('click', function () {
    var b = this;
    try { navigator.clipboard.writeText($('#bib').textContent); } catch (e) { /* no clipboard */ }
    b.textContent = 'Copied';
    setTimeout(function () { b.textContent = 'Copy BibTeX'; }, 1600);
  });

  /* ── boot ───────────────────────────────────────────────────────────── */
  records();
  actions();
  pipeline();
  Promise.all([
    fetch('data/stats.json').then(function (r) { return r.json(); }),
    fetch('data/catalog.json').then(function (r) { return r.json(); }),
    fetch('data/actions.json').then(function (r) { return r.json(); })
      .catch(function () { return []; })
  ]).then(function (res) {
    overview(res[0]);
    catalogue(res[1], res[0]);
    res[2].forEach(function (a) { SCHEMA[a.name] = a; });
    openAction(ACTS[0][2]);
    show((location.hash || '#overview').slice(1));
  }).catch(function (e) {
    $('#statrow').innerHTML = '<div class="card text-sm">Could not load the site data: ' +
      esc(e.message) + '</div>';
    show((location.hash || '#overview').slice(1));
  });
})();
