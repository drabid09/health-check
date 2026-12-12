/* The in-page assistant. Everything here runs in the browser against files published from the
   repository; the only network calls are to this site and to api.github.com. Text from data and
   from GitHub is always inserted as text, never as HTML. */
(function () {
  "use strict";
  var REPO = document.body.dataset.repo;
  var API = "https://api.github.com/repos/" + REPO;
  var S = { site: null, docs: null, idf: {}, token: localStorage.getItem("chi.token") || "", speak: localStorage.getItem("chi.speak") === "1",
            filter: { kind: "all", source: "", country: "" }, shards: {}, compare: null, mode: "answer", history: [], vocab: null, vocabSet: {} };
  var MODES = [["answer", "Quick answer"], ["analysis", "Full analysis"]];
  function setMode(m) { S.mode = m; $("q").placeholder = m === "analysis" ? "Describe a problem to analyse" : "Ask about the data, or just say hello"; }

  // ---------- small helpers
  function el(tag, attrs, kids) {
    var n = document.createElement(tag);
    for (var k in attrs || {}) {
      if (k === "text") n.textContent = attrs[k];
      else if (k.slice(0, 2) === "on") n.addEventListener(k.slice(2), attrs[k]);
      else if (attrs[k] !== null && attrs[k] !== undefined && attrs[k] !== false) n.setAttribute(k, attrs[k]);
    }
    (kids || []).forEach(function (c) { if (c) n.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return n;
  }
  function $(id) { return document.getElementById(id); }
  function fmt(v) {
    if (v === null || v === undefined) return "n/a";
    var a = Math.abs(v);
    if (a >= 1e9) return (v / 1e9).toFixed(1) + "B";
    if (a >= 1e6) return (v / 1e6).toFixed(1) + "M";
    if (a >= 10000) return Math.round(v).toLocaleString();
    if (a >= 100) return String(Math.round(v));
    return String(parseFloat(v.toFixed(2)));
  }
  function setState(state) { document.body.dataset.state = state; }
  function getJSON(url) {
    // Data files carry the build stamp, so a new build is never mixed with files cached from the previous one.
    if (S.site && url.indexOf("data/") === 0) url += "?v=" + encodeURIComponent(S.site.built || "");
    return fetch(url).then(function (r) { if (!r.ok) throw new Error(url + " " + r.status); return r.json(); });
  }
  var SOURCE = { worldbank: "World Bank", who_gho: "WHO", dhs: "DHS Program", lit: "Research" };

  // ---------- search over the published index
  var STOP = {}; ("a about after all also an and any are as at be been between both but by can could did do does for from had has have how i if in into is it its " +
    "more most my no not of on or other our out over per so some such than that the their them then there these they this those through to too under up very was we " +
    "were what when where which while who why will with would you your show tell me trend trends data rate rates level levels nepal nepali health").split(" ").forEach(function (w) { STOP[w] = 1; });
  var SPELL = [["isation", "ization"], ["ising", "izing"], ["ised", "ized"], ["aemi", "emi"], ["paed", "ped"], ["haem", "hem"], ["rrhoea", "rrhea"], ["foet", "fet"], ["programme", "program"]];
  var EQUIV = { antenatal: ["prenatal"], prenatal: ["antenatal"], anc: ["antenatal", "prenatal"], immunisation: ["vaccination"], immunization: ["vaccination"],
                vaccination: ["immunization"], tb: ["tuberculosis"], childbirth: ["delivery"], malnutrition: ["undernutrition", "stunting"], labour: ["labor"] };
  function terms(q) {
    var out = [], seen = {};
    (q.toLowerCase().match(/[a-z][a-z-]{2,}/g) || []).forEach(function (t) {
      if (STOP[t]) return;
      var all = [t].concat(EQUIV[t] || []);
      SPELL.forEach(function (p) { if (t.indexOf(p[0]) >= 0) all.push(t.replace(p[0], p[1])); else if (t.indexOf(p[1]) >= 0) all.push(t.replace(p[1], p[0])); });
      all.forEach(function (x) { if (!seen[x]) { seen[x] = 1; out.push(x); } });
    });
    return out;
  }
  function litUrl(key) {
    if (key.indexOf("PM:") === 0) return "https://pubmed.ncbi.nlm.nih.gov/" + key.slice(3) + "/";
    if (key.indexOf("MED:") === 0) return "https://europepmc.org/article/MED/" + key.slice(4);
    return "";
  }
  function loadDocs(country) {
    country = country || S.site.primary;
    if (S.shards[country]) return Promise.resolve(S.shards[country]);
    return getJSON("data/search/" + country + ".json").then(function (docs) {
      docs.forEach(function (d) {
        d._t = d.t.toLowerCase(); d._x = ((d.x || "") + " " + (d.j || "")).toLowerCase();
        if (d.s === "lit") { d.y = [d.y, d.y]; d.u = d.u || litUrl(d.k); }
      });
      S.shards[country] = docs;
      if (country === S.site.primary) S.docs = docs;
      return docs;
    });
  }
  function countryName(iso) { var c = (S.site.countries || []).filter(function (x) { return x.iso3 === iso; })[0]; return c ? c.name : iso; }
  function search(q, opts) {
    opts = opts || {};
    var ts = terms(q), docs = opts.docs || S.docs || [], n = docs.length, out = [];
    if (!ts.length) return [];
    var df = ts.map(function (t) { var c = 0; for (var i = 0; i < n; i++) if (docs[i]._t.indexOf(t) >= 0 || docs[i]._x.indexOf(t) >= 0) c++; return c; });
    for (var i = 0; i < n; i++) {
      var d = docs[i], isLit = d.s === "lit";
      if (opts.kind === "indicator" && isLit) continue;
      if (opts.kind === "literature" && !isLit) continue;
      if (opts.source && d.s !== opts.source) continue;
      var score = 0;
      for (var j = 0; j < ts.length; j++) {
        if (!df[j]) continue;
        var idf = Math.log(1 + n / df[j]);
        if (d._t.indexOf(ts[j]) >= 0) score += 3 * idf; else if (d._x.indexOf(ts[j]) >= 0) score += idf;
      }
      if (!score) continue;
      score = score / (1 + d._t.length / 400);
      if (!isLit) {
        score *= 1 + 0.12 * Math.min(d.n || 0, 10);
        if (/^number of|unweighted| ci (lower|upper) bound|: (total|missing)\s*$/.test(d._t)) score *= 0.3;
        if (d.g !== "national") score *= 0.8;
      }
      out.push([score, d]);
    }
    out.sort(function (a, b) { return b[0] - a[0]; });
    return out.slice(0, opts.limit || 10).map(function (x) { return x[1]; });
  }

  // ---------- charts (SVG, drawn from source series)
  var NS = "http://www.w3.org/2000/svg";
  function svg(tag, attrs) { var n = document.createElementNS(NS, tag); for (var k in attrs) n.setAttribute(k, attrs[k]); return n; }
  function niceTicks(lo, hi, count) {
    if (lo === hi) { lo = Math.min(0, lo); hi = hi || 1; }
    var raw = (hi - lo) / count, mag = Math.pow(10, Math.floor(Math.log10(raw))), step = [1, 2, 2.5, 5, 10].map(function (m) { return m * mag; }).filter(function (s) { return s >= raw; })[0];
    var t = [], v = Math.floor(lo / step) * step;
    while (v < hi + step * 0.999) { t.push(parseFloat(v.toFixed(10))); v += step; }
    return t;
  }
  function lineChart(host, series, title) {
    host.textContent = "";
    series = series.filter(function (s) { return s.points.length; });
    if (!series.length) { host.appendChild(el("p", { class: "none", text: "No numeric values to plot." })); return; }
    var W = 720, H = 300, L = 54, R = series.length > 1 ? 18 : 60, T = 14, B = 30, w = W - L - R, h = H - T - B;
    var xs = [], ys = [];
    series.forEach(function (s) { s.points.forEach(function (p) { xs.push(p[0]); ys.push(p[1]); }); });
    var x0 = Math.min.apply(null, xs), x1 = Math.max.apply(null, xs), ymin = Math.min.apply(null, ys), ymax = Math.max.apply(null, ys);
    var ticks = niceTicks(ymin >= 0 && ymin < 0.6 * ymax ? 0 : ymin, ymax, 4), y0 = ticks[0], y1 = ticks[ticks.length - 1];
    function X(v) { return L + (x1 > x0 ? w * (v - x0) / (x1 - x0) : w / 2); }
    function Y(v) { return T + h - h * (v - y0) / (y1 - y0); }
    var root = svg("svg", { viewBox: "0 0 " + W + " " + H, class: "chart", role: "img", "aria-label": title });
    ticks.forEach(function (t) {
      root.appendChild(svg("line", { class: "grid", x1: L, x2: L + w, y1: Y(t), y2: Y(t) }));
      var tx = svg("text", { class: "tick", x: L - 8, y: Y(t) + 4, "text-anchor": "end" }); tx.textContent = fmt(t); root.appendChild(tx);
    });
    var span = Math.max(1, x1 - x0), step = [1, 2, 5, 10, 20].filter(function (s) { return span / s <= 8; })[0] || 20;
    for (var yr = Math.ceil(x0 / step) * step; yr <= x1; yr += step) { var xt = svg("text", { class: "tick", x: X(yr), y: T + h + 20, "text-anchor": "middle" }); xt.textContent = yr; root.appendChild(xt); }
    series.forEach(function (s, i) {
      var cls = "series c" + (i + 1);
      if (s.points.length > 1) root.appendChild(svg("polyline", { class: cls, points: s.points.map(function (p) { return X(p[0]).toFixed(1) + "," + Y(p[1]).toFixed(1); }).join(" ") }));
      if (s.points.length <= 12) s.points.forEach(function (p) { root.appendChild(svg("circle", { class: "marker c" + (i + 1), cx: X(p[0]), cy: Y(p[1]), r: 4 })); });
      if (series.length === 1) { var last = s.points[s.points.length - 1], lb = svg("text", { class: "endlabel", x: X(last[0]) + 9, y: Y(last[1]) + 4 }); lb.textContent = fmt(last[1]); root.appendChild(lb); }
    });
    var cross = svg("line", { class: "cross", y1: T, y2: T + h, x1: 0, x2: 0, visibility: "hidden" }); root.appendChild(cross);
    var wrap = el("div", { class: "chart-wrap" }), tip = el("div", { class: "tip", hidden: "" });
    var years = xs.filter(function (v, i) { return xs.indexOf(v) === i; }).sort(function (a, b) { return a - b; });
    function show(evt) {
      var box = root.getBoundingClientRect(), px = (evt.clientX - box.left) / box.width * W, best = years[0];
      years.forEach(function (y) { if (Math.abs(X(y) - px) < Math.abs(X(best) - px)) best = y; });
      cross.setAttribute("x1", X(best)); cross.setAttribute("x2", X(best)); cross.setAttribute("visibility", "visible");
      tip.textContent = ""; tip.appendChild(el("strong", { text: String(best) }));
      series.forEach(function (s, i) { s.points.forEach(function (p) { if (p[0] === best) tip.appendChild(el("div", {}, [el("span", { class: "key c" + (i + 1) }), (series.length > 1 ? s.label + ": " : "") + fmt(p[1])])); }); });
      tip.hidden = false;
      var left = X(best) / W * box.width; tip.style.left = Math.min(box.width - 170, Math.max(0, left + 12)) + "px"; tip.style.top = "8px";
    }
    root.addEventListener("pointermove", show);
    root.addEventListener("pointerleave", function () { tip.hidden = true; cross.setAttribute("visibility", "hidden"); });
    wrap.appendChild(root); wrap.appendChild(tip); host.appendChild(wrap);
    if (series.length > 1) host.appendChild(el("div", { class: "legend" }, series.map(function (s, i) { return el("span", {}, [el("span", { class: "key c" + (i + 1) }), s.label]); })));
  }
  function barChart(host, pairs, label, onPick) {
    host.textContent = "";
    var W = 720, H = 200, L = 44, T = 10, B = 26, w = W - L - 10, h = H - T - B, max = Math.max.apply(null, pairs.map(function (p) { return p[1]; }));
    var ticks = niceTicks(0, max, 3), top = ticks[ticks.length - 1], bw = w / pairs.length;
    var root = svg("svg", { viewBox: "0 0 " + W + " " + H, class: "chart", role: "img", "aria-label": label });
    ticks.forEach(function (t) { var y = T + h - h * t / top; root.appendChild(svg("line", { class: "grid", x1: L, x2: L + w, y1: y, y2: y })); var tx = svg("text", { class: "tick", x: L - 8, y: y + 4, "text-anchor": "end" }); tx.textContent = fmt(t); root.appendChild(tx); });
    pairs.forEach(function (p, i) {
      var bh = h * p[1] / top, r = svg("rect", { class: "bar", x: L + i * bw + 1, y: T + h - bh, width: Math.max(1, bw - 2), height: bh, rx: 3, tabindex: 0 });
      var t = svg("title", {}); t.textContent = p[0] + ": " + p[1].toLocaleString() + " papers"; r.appendChild(t);
      if (onPick) { r.addEventListener("click", function () { onPick(p[0]); }); r.addEventListener("keydown", function (e) { if (e.key === "Enter") onPick(p[0]); }); }
      root.appendChild(r);
      if (p[0] % 5 === 0) { var tx = svg("text", { class: "tick", x: L + i * bw + bw / 2, y: T + h + 18, "text-anchor": "middle" }); tx.textContent = p[0]; root.appendChild(tx); }
    });
    host.appendChild(root);
  }
  function seriesCard(doc, compact) {
    var card = el("article", { class: "card data-card" }, [
      el("h4", { text: doc.t }),
      el("p", { class: "sub", text: (SOURCE[doc.s] || doc.s) + " · " + (doc.g === "national" ? "national" : "by region or province") + " · " + doc.y[0] + "–" + doc.y[1] })]);
    var plot = el("div", { class: "plot" }, [el("p", { class: "sub", text: "Loading series…" })]);
    card.appendChild(plot);
    getJSON("data/series/" + doc.id + ".json").then(function (s) {
      var list = s.points.length ? [{ label: s.title, points: s.points }] : s.groups;
      lineChart(plot, list, s.title);
      if (doc.v) card.appendChild(el("p", { class: "datum", text: fmt(doc.v[1]) + " in " + doc.v[0] + " → " + fmt(doc.v[3]) + " in " + doc.v[2] + " (" + doc.v[4] + "). A description of the series, not a tested trend." }));
      if (s.groups_omitted) card.appendChild(el("p", { class: "sub", text: s.groups_omitted + " more groups are in the source and not drawn." }));
      if (!compact && s.points.length) compareButton(card, plot, s);
      if (!compact) {
        if (s.definition) card.appendChild(el("p", { class: "sub", text: s.definition }));
        var rows = list.length === 1 ? list[0].points.map(function (p) { return [p[0], fmt(p[1])]; }) : [];
        if (rows.length) card.appendChild(el("details", {}, [el("summary", { text: "Data table" }), el("table", { class: "grid narrow" }, [el("tbody", {}, rows.map(function (r) { return el("tr", {}, [el("td", { text: String(r[0]) }), el("td", { class: "num", text: r[1] })]); }))])]));
      }
      var org = s.source_org && s.source_org !== s.source ? s.source_org : "";
      if (org.length > 150) org = org.slice(0, 147) + "…";
      card.appendChild(el("p", { class: "sub" }, ["Source: ", el("a", { href: s.url, rel: "noopener noreferrer", target: "_blank", text: s.source }), s.retrieved ? " · retrieved " + s.retrieved : "", (!compact && org) ? " · " + org : ""]));
    }).catch(function () { plot.textContent = "The series could not be loaded."; });
    return card;
  }
  function compareButton(card, plot, s) {
    var base = s.key.split("@")[0];
    (S.compare ? Promise.resolve(S.compare) : getJSON("data/compare.json").then(function (c) { S.compare = c; return c; })).then(function (map) {
      var ids = map[base]; if (!ids) return;
      var others = Object.keys(ids).filter(function (c) { return c !== s.country; });
      var btn = el("button", { class: "btn", type: "button", text: "Compare with " + others.map(countryName).join(", "), onclick: function () {
        btn.disabled = true;
        Promise.all(Object.keys(ids).map(function (c) { return getJSON("data/series/" + ids[c] + ".json").then(function (x) { return { label: countryName(c), points: x.points, own: c === s.country }; }); })).then(function (list) {
          list.sort(function (a, b) { return (b.own ? 1 : 0) - (a.own ? 1 : 0) || a.label.localeCompare(b.label); });
          lineChart(plot, list, s.title + ", by country");
          btn.replaceWith(el("p", { class: "sub", text: "Each line is that country's national series from the same source and indicator code. Definitions and survey methods can still differ between countries." }));
        });
      } });
      plot.after(btn);
    }).catch(function () {});
  }
  function paperItem(d) {
    return el("li", { class: "paper" }, [el("a", { href: d.u, target: "_blank", rel: "noopener noreferrer", text: d.t }),
      el("span", { class: "sub", text: " " + d.y[0] + (d.j ? " · " + d.j : "") + (d.a ? "" : " · abstract not stored") })]);
  }

  // ---------- GitHub
  function gh(path, opts) {
    opts = opts || {};
    var headers = { Accept: "application/vnd.github+json" };
    if (S.token) headers.Authorization = "Bearer " + S.token;
    if (opts.body) headers["Content-Type"] = "application/json";
    return fetch(API + path, { method: opts.method || "GET", headers: headers, cache: "no-store", body: opts.body ? JSON.stringify(opts.body) : undefined }).then(function (r) {
      if (r.status === 401) throw new Error("GitHub did not accept this token. It may have expired, been deleted, or been copied incompletely. Create a new one and connect again.");
      if (r.status === 403 || r.status === 429) throw new Error("GitHub is limiting requests from this browser. Connect a GitHub token in Settings, or wait a few minutes.");
      if (!r.ok) throw new Error("GitHub returned " + r.status + ".");
      return r.json();
    });
  }
  function decodeAnswer(body) {
    var m = /<!--\s*chi-answer:([A-Za-z0-9+/=]+)\s*-->/.exec(body || "");
    if (!m) return null;
    try { var bin = atob(m[1]), bytes = new Uint8Array(bin.length); for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i); return JSON.parse(new TextDecoder().decode(bytes)); } catch (e) { return null; }
  }
  function latestAnswer(comments) {
    var best = null;
    comments.forEach(function (c) { var a = decodeAnswer(c.body); if (a && (!best || (a.revision || 1) >= (best.revision || 1))) best = a; });
    return best;
  }
  function waitForAnswer(number, onTick, afterRevision, limitSecs) {
    var started = Date.now();
    return new Promise(function (resolve, reject) {
      (function poll() {
        gh("/issues/" + number + "/comments").then(function (comments) {
          var a = latestAnswer(comments);
          if (a && (a.revision || 1) > (afterRevision || 0)) return resolve(a);
          var secs = Math.round((Date.now() - started) / 1000);
          if (secs > (limitSecs || 600)) return reject(new Error("No answer after ten minutes. Check the Actions tab of the repository."));
          if (onTick) onTick(secs);
          setTimeout(poll, S.token ? 5000 : 15000);
        }).catch(reject);
      })();
    });
  }

  // ---------- the conversation
  var BASIS = { evidence: ["b-evidence", "Evidence-backed"], recorded_input: ["b-recorded", "From the record"], ai_hypothesis: ["b-hypothesis", "Hypothesis, not validated"] };
  function findingNode(f, tag) {
    var b = BASIS[f.basis] || ["", f.basis];
    return el(tag || "li", { class: "finding f-" + f.basis }, [el("p", { text: f.statement }),
      el("div", { class: "meta" }, [el("span", { class: "basis " + b[0], text: b[1] }), el("span", { class: "refs" }, (f.refs || []).map(function (r) { return el("span", { class: "ref", text: r }); })), el("span", { text: "Confidence: " + f.confidence })]),
      f.caveat ? el("p", { class: "caveat", text: f.caveat }) : null]);
  }
  function findingList(items, empty) { return items && items.length ? el("ul", { class: "findings" }, items.map(function (f) { return findingNode(f); })) : el("p", { class: "none", text: empty || "Nothing identified from the sources." }); }
  function dataCharts(a) {
    var pts = (a.data || []).filter(function (d) { return d.points && d.points.length > 1; }).slice(0, 4);
    if (!pts.length) return null;
    return el("div", { class: "cards" }, pts.map(function (d) {
      var plot = el("div", { class: "plot" }), t = d.trend;
      var card = el("article", { class: "card data-card" }, [el("h4", {}, [el("span", { class: "ref", text: d.ref }), " " + d.title]), el("p", { class: "sub", text: d.source + " · national" }), plot,
        el("p", { class: "datum", text: fmt(t.first_value) + " in " + t.first_year + " → " + fmt(t.last_value) + " in " + t.last_year + " (" + t.direction + ")" })]);
      lineChart(plot, [{ label: d.title, points: d.points }], d.title);
      return card;
    }));
  }
  function sourcesBlock(a) {
    var out = [];
    if (a.sources && a.sources.length) out.push(el("ol", { class: "references" }, a.sources.map(function (s) {
      return el("li", {}, [el("span", { class: "ref", text: s.ref }), " ", s.url ? el("a", { href: s.url, target: "_blank", rel: "noopener noreferrer", text: s.title }) : s.title,
        el("span", { class: "sub", text: " · " + s.source + (s.country ? " · " + s.country : "") })]);
    })));
    if (a.flags && a.flags.length) out.push(el("details", {}, [el("summary", { text: "Evidence verification (" + a.flags.length + ")" }), el("ul", { class: "plain" }, a.flags.map(function (x) { return el("li", { text: x }); }))]));
    return out;
  }
  function tabs(sections) {
    var bar = el("div", { class: "segmented tabs", role: "tablist" }), body = el("div", { class: "tab-body" });
    sections.forEach(function (sec, i) {
      var b = el("button", { type: "button", role: "tab", "aria-pressed": String(i === 0), text: sec[0], onclick: function () {
        Array.prototype.forEach.call(bar.children, function (c) { c.setAttribute("aria-pressed", "false"); }); b.setAttribute("aria-pressed", "true");
        body.textContent = ""; sec[1].forEach(function (n) { if (n) body.appendChild(n); });
      } });
      bar.appendChild(b);
    });
    sections[0][1].forEach(function (n) { if (n) body.appendChild(n); });
    return [bar, body];
  }
  var PERSPECTIVE = { epidemiological: "Epidemiological", sociocultural: "Sociocultural", behavioural: "Behavioural", economic: "Economic", governance_and_policy: "Governance and policy",
                      health_system: "Health system", environmental_and_geographic: "Environmental and geographic", historical: "Historical" };
  function renderAnalysis(a) {
    var x = a.analysis, box = el("div", { class: "written analysis" });
    box.appendChild(el("h4", {}, ["Analysis ", el("span", { class: "origin ai", text: "Generated analysis" })]));
    box.appendChild(el("p", { class: "headline", text: x.headline }));
    var todo = x.what_to_do.map(function (t, i) {
      return el("article", { class: "action" }, [el("header", {}, [el("span", { class: "step-n", text: String(i + 1) }), el("h4", { text: t.action }), el("span", { class: "tag", text: t.approach.replace(/_/g, " ") })]),
        findingNode(t.why, "div"), el("h5", { text: "How" }), el("ol", { class: "plain" }, t.how.map(function (h) { return el("li", { text: h }); })),
        el("dl", { class: "fields" }, [el("dt", { text: "Who" }), el("dd", { text: t.who }), el("dt", { text: "Needed first" }), el("dd", { text: t.prerequisites }), el("dt", { text: "Risks" }), el("dd", { text: t.risks }),
          el("dt", { text: "How you would know" }), el("dd", { text: t.how_you_would_know })])]);
    });
    var gaps = x.find_out_first.length ? el("table", { class: "grid" }, [el("thead", {}, [el("tr", {}, ["What is not known", "Why it matters", "How to find out"].map(function (h) { return el("th", { text: h }); }))]),
      el("tbody", {}, x.find_out_first.map(function (g) { return el("tr", {}, [el("td", { text: g.gap }), el("td", { text: g.why_it_matters }), el("td", { text: g.suggested_method })]); }))]) : el("p", { class: "none", text: "Nothing listed." });
    var parts = tabs([
      ["Overview", [el("h5", { text: "Is it a problem?" }), findingList(x.is_it_a_problem), el("h5", { text: "Who is affected" }), findingList(x.who_is_affected), dataCharts(a)]],
      ["Perspectives", x.perspectives.length ? x.perspectives.map(function (pv) { return el("section", { class: "persp" }, [el("h5", { text: PERSPECTIVE[pv.perspective] || pv.perspective }), findingList(pv.findings)]); }) : [el("p", { class: "none", text: "No perspective could be supported from the sources." })]],
      ["Seen elsewhere", x.seen_elsewhere.length ? x.seen_elsewhere.map(function (e) { return el("article", { class: "card" }, [el("h4", { text: e.country }), el("h5", { text: "What was seen" }), findingNode(e.what_was_seen, "div"), el("h5", { text: "What was done" }), findingNode(e.what_was_done, "div"), el("p", {}, [el("strong", { text: "Would it transfer? " }), e.would_it_transfer])]); }) : [el("p", { class: "none", text: "The comparison-country documents retrieved do not describe this problem." })]],
      ["What to do", todo.length ? todo : [el("p", { class: "none", text: "No option could be supported from the sources." })]],
      ["Find out first", [gaps, x.cautions.length ? el("h5", { text: "Cautions" }) : null, x.cautions.length ? el("ul", { class: "plain" }, x.cautions.map(function (c) { return el("li", { text: c }); })) : null]],
      ["Sources", sourcesBlock(a)]]);
    box.appendChild(parts[0]); box.appendChild(parts[1]);
    box.appendChild(el("p", { class: "sub", text: a.model + " · " + a.generated + " · Decision support for qualified people, not an instruction. Population-level, not medical advice." }));
    return box;
  }
  function renderAnswer(a) {
    if (a.analysis) return renderAnalysis(a);
    var box = el("div", { class: "written" });
    box.appendChild(el("h4", {}, ["Written answer ", el("span", { class: "origin ai", text: a.model_ready ? "Generated analysis" : "Retrieval only" })]));
    if (a.answer && a.answer.length) box.appendChild(findingList(a.answer));
    if (a.note) box.appendChild(el("div", { class: "notice n-info" }, [el("span", { class: "n-icon", text: "i" }), el("span", { text: a.note })]));
    if (a.not_answerable && a.not_answerable.length) { box.appendChild(el("h4", { text: "Not answerable from the sources" })); box.appendChild(el("ul", { class: "plain" }, a.not_answerable.map(function (x) { return el("li", { text: x }); }))); }
    var charts = dataCharts(a); if (charts) box.appendChild(charts);
    if (a.sources && a.sources.length) box.appendChild(el("details", {}, [el("summary", { text: "Sources Claude was given (" + a.sources.length + ")" })].concat(sourcesBlock(a))));
    box.appendChild(el("p", { class: "sub", text: (a.model_ready ? a.model : "No model was used") + " · " + a.generated + " · Population-level decision support, not medical advice." }));
    return box;
  }
  function speak(a) {
    var say = a.analysis ? a.analysis.headline : (a.answer || []).slice(0, 3).map(function (f) { return f.statement; }).join(" ");
    if (!S.speak || !window.speechSynthesis || !say) return;
    var u = new SpeechSynthesisUtterance(say);
    u.onstart = function () { setState("speaking"); }; u.onend = function () { setState("idle"); };
    window.speechSynthesis.cancel(); window.speechSynthesis.speak(u);
  }
  function b64(obj) { return btoa(unescape(encodeURIComponent(JSON.stringify(obj)))); }
  function gist(a) { return a.analysis ? a.analysis.headline : ((a.answer || [])[0] || {}).statement || a.note || ""; }
  function say(text, chips) {
    var bubble = el("div", { class: "bubble me" }, [el("p", { text: text })]);
    if (chips && chips.length) bubble.appendChild(el("div", { class: "chips inline" }, chips.map(function (c) {
      return el("button", { type: "button", class: "chip", text: c[0], onclick: function () { c[1](); } });
    })));
    $("thread").appendChild(bubble); bubble.scrollIntoView({ behavior: "smooth", block: "nearest" });
    return bubble;
  }
  function followUps(q, a, host) {
    var topic = q.replace(/[?.!]+$/, "");
    var chips = [];
    if (!a.analysis) chips.push(["What should we do about it?", function () { S.mode = "analysis"; segmented($("mode"), MODES, "analysis", setMode); ask("What should be done about this: " + topic); }]);
    chips.push(["Who is most affected?", function () { ask("Who is most affected?"); }]);
    chips.push(["What has been tried elsewhere?", function () { ask("What have other countries done about this?"); }]);
    chips.push(["See the data", function () { location.hash = "#/explore?q=" + encodeURIComponent(topic); }]);
    host.appendChild(el("div", { class: "chips inline" }, chips.map(function (c) { return el("button", { type: "button", class: "chip", text: c[0], onclick: c[1] }); })));
  }
  function askClaude(q, turn) {
    var status = el("div", { class: "pending", role: "status" }, [el("span", { class: "mini-orb" }), el("span", { text: "Sending the question to GitHub…" })]);
    turn.appendChild(status); setState("thinking");
    function fail(err) { status.className = "notice n-warn"; status.textContent = err.message; setState("idle"); }
    var deep = S.mode === "analysis", number = 0;
    var body = q + (S.history.length ? "\n\n<!-- chi-context:" + b64(S.history.slice(-3)) + " -->" : "");
    gh("/issues", { method: "POST", body: { title: q.length > 90 ? q.slice(0, 87) + "…" : q, body: body, labels: deep ? ["question", "analysis"] : ["question"] } }).then(function (issue) {
      number = issue.number;
      status.lastChild.textContent = deep ? "Claude is analysing this from several perspectives on GitHub. This takes a few minutes." : "Claude is reading the sources on GitHub. This usually takes about a minute.";
      return waitForAnswer(issue.number, function (secs) { status.lastChild.textContent = (deep ? "Claude is working through the analysis on GitHub… " : "Claude is writing the answer on GitHub… ") + secs + " s"; });
    }).then(function (a) {
      status.remove(); setState("idle");
      var box = renderAnswer(a); turn.appendChild(box);
      S.history.push({ q: q, a: gist(a).slice(0, 400) });
      speak(a);
      if (a.gap_issue) {
        var note = el("div", { class: "pending gap", role: "status" }, [el("span", { class: "mini-orb" }), el("span", { text: "Part of this could not be answered from the data. I have opened task #" + a.gap_issue + " and am searching the sources for it. This answer updates itself if something is found." })]);
        turn.appendChild(note);
        waitForAnswer(number, null, a.revision || 1, 900).then(function (b) {
          note.remove(); var fresh = renderAnswer(b); box.replaceWith(fresh); box = fresh;
          turn.insertBefore(el("div", { class: "notice n-info" }, [el("span", { class: "n-icon", text: "i" }), el("span", { text: "Updated: new data was found and added to the repository, and the answer above was written again with it." })]), fresh);
          S.history[S.history.length - 1].a = gist(b).slice(0, 400);
        }).catch(function () { note.className = "notice n-info"; note.textContent = "The search for the missing part is still running or found nothing new. Task #" + a.gap_issue + " records the outcome; anything only people can supply stays listed there."; });
      }
      else if (a.retry || a.failed) {
        var owed = el("div", { class: "pending gap", role: "status" }, [el("span", { class: "mini-orb" }), el("span", { text: "Claude could not be reached just now. I keep trying in the background, and this answer updates itself when the written answer arrives." })]);
        turn.appendChild(owed);
        waitForAnswer(number, null, a.revision || 1, 3600).then(function (b) {
          owed.remove(); var fresh = renderAnswer(b); box.replaceWith(fresh); box = fresh;
          S.history[S.history.length - 1].a = gist(b).slice(0, 400);
        }).catch(function () { owed.className = "notice n-info"; owed.textContent = "Still trying. The written answer will be in History when it arrives; nothing here needs you."; });
      }
      followUps(q, a, turn);
    }).catch(fail);
  }

  // Everyday conversation is answered in the page; it never needs the data or Claude.
  var EXAMPLES = "Try: “maternal mortality”, “why is stunting high in Karnali?”, or switch to Full analysis and describe a problem.";
  var SMALL = [
    [/^(hi+|hello+|hey+|namaste|namaskar|good (morning|afternoon|evening|day))\b/i, "Namaste. I look things up in the public health data held in this repository and help you think a problem through. What would you like to look at?"],
    [/\b(how are you|how r u|what'?s up|sup\b|how('?s| is) it going|how do you do)/i, "All good here, and ready to work. Tell me a health problem or an indicator and I will show what the data says. " + EXAMPLES],
    [/\b(who are you|what are you|your name|what can you do|what do you do|how do you work|help me|^help)\b/i, "I am the assistant for this repository’s public health data. I can chart an indicator over time, find research, compare Nepal with five other countries, answer questions with sources, and run a full analysis of a problem with options for what to do. When I cannot answer from the data, I say so and open a task that goes looking for it."],
    [/\b(thank(s| you)|dhanyabad|appreciate)/i, "You are welcome. Anything else you want to look into?"],
    [/^(bye|goodbye|see you|good night)\b/i, "Goodbye. Your questions and answers are kept under History."],
    [/^(ok(ay)?|cool|nice|great|good|alright|got it|i see|hmm+)[.! ]*$/i, "Good. What shall we look at next?"],
    [/^(yes|yeah|yep|no|nope|maybe)[.! ]*$/i, "Tell me a little more about what you want to look at, and I will take it from there."]
  ];
  var FOLLOW = /^(and|but|so|also|what about|how about|why|who|where|when|which|is it|does it|what should|what has)\b|\b(it|this|that|these|those|they|them|there)\b/i;
  function smallTalk(q) { for (var i = 0; i < SMALL.length; i++) if (SMALL[i][0].test(q.trim())) return SMALL[i][1]; return null; }
  function distance(a, b, max) {
    if (Math.abs(a.length - b.length) > max) return max + 1;
    var prev = [], cur = [], i, j;
    for (j = 0; j <= b.length; j++) prev[j] = j;
    for (i = 1; i <= a.length; i++) {
      cur = [i]; var low = i;
      for (j = 1; j <= b.length; j++) { cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1)); if (cur[j] < low) low = cur[j]; }
      if (low > max) return max + 1;
      prev = cur;
    }
    return prev[b.length];
  }
  function vocabulary() {
    if (S.vocab) return S.vocab;
    var count = {};
    (S.docs || []).forEach(function (d) { (d._t.match(/[a-z]{4,}/g) || []).forEach(function (w) { count[w] = (count[w] || 0) + 1; }); });
    S.vocab = Object.keys(count).filter(function (w) { return count[w] >= 3; }).map(function (w) { return [w, count[w]]; });
    S.vocabSet = count;
    return S.vocab;
  }
  function correct(q) {
    var vocab = vocabulary(), changes = [], fixed = q;
    (q.toLowerCase().match(/[a-z]{4,}/g) || []).forEach(function (w) {
      if (STOP[w] || S.vocabSet[w]) return;
      var max = w.length <= 5 ? 1 : 2, best = null;
      vocab.forEach(function (v) { if (v[1] < 12 || v[0][0] !== w[0] || (w.length <= 5 && v[0][1] !== w[1])) return; var d = distance(w, v[0], max); if (d <= max && (!best || d < best[1] || (d === best[1] && v[1] > best[2]))) best = [v[0], d, v[1]]; });
      if (best) { changes.push([w, best[0]]); fixed = fixed.replace(new RegExp(w, "i"), best[0]); }
    });
    return { q: fixed, changes: changes };
  }
  function ask(q, exact) {
    q = q.trim(); if (!q) return;
    document.body.classList.add("talking");
    var thread = $("thread");
    thread.appendChild(el("div", { class: "bubble you", text: q }));
    var talk = smallTalk(q);
    if (talk) { say(talk, ["Maternal mortality", "Child stunting", "Antenatal care coverage"].map(function (c) { return [c, function () { ask(c); }]; })); return; }
    var turn = el("section", { class: "turn" }); thread.appendChild(turn);
    setState("thinking");
    loadDocs().then(function () {
      var searched = q;
      if (!exact) {
        var fix = correct(q);
        if (fix.changes.length) {
          searched = fix.q;
          turn.appendChild(el("p", { class: "sub" }, ["Showing results for ", el("strong", { text: searched }), ". ", el("a", { href: "#", text: "Search for exactly “" + q + "” instead", onclick: function (e) { e.preventDefault(); ask(q, true); } })]));
        }
      }
      // A follow-up ("and in Karnali?", "why is that?") leans on the previous question; a new topic does not.
      var follow = S.history.length && (terms(searched).length === 0 || FOLLOW.test(searched));
      var probe = follow ? S.history[S.history.length - 1].q + " " + searched : searched;
      var inds = search(probe, { kind: "indicator", limit: 3 }), papers = search(probe, { kind: "literature", limit: 5 });
      var qt = terms(probe), invs = (S.site.investigations || []).filter(function (c) { var hay = (c.title + " " + (c.concern || "")).toLowerCase(); return qt.some(function (t) { return hay.indexOf(t) >= 0; }); });
      var nothing = !inds.length && !papers.length && !invs.length;
      if (nothing) {
        var near = vocabulary().filter(function (v) { return qt.some(function (t) { return v[0].indexOf(t.slice(0, 4)) === 0; }); }).sort(function (a, b) { return b[1] - a[1]; }).slice(0, 5);
        turn.appendChild(el("p", { text: "I could not find “" + searched + "” in the data here." + (S.token ? " I am asking Claude anyway: you will get a general answer, clearly marked as such, and a task will be opened to look for data on it." : " The search is by keyword, so other words may work.") }));
        var options = (near.length ? near.map(function (v) { return v[0]; }) : ["maternal mortality", "stunting", "immunization", "tuberculosis", "sanitation"]);
        turn.appendChild(el("p", { class: "sub", text: "Did you mean one of these?" }));
        turn.appendChild(el("div", { class: "chips inline" }, options.map(function (o) { return el("button", { type: "button", class: "chip", text: o, onclick: function () { ask(o); } }); })));
      }
      if (inds.length) { turn.appendChild(el("h4", {}, ["From the data ", el("span", { class: "origin", text: "From the record" })])); turn.appendChild(el("div", { class: "cards" }, inds.map(function (d) { return seriesCard(d, true); }))); }
      if (qt.length <= 1 && inds.length >= 3) {
        // One broad word matches many things: ask which is meant instead of guessing.
        var others = search(probe, { kind: "indicator", limit: 9 }).slice(3, 8);
        if (others.length) { turn.appendChild(el("p", { class: "sub", text: "That is a broad word. Did you mean something more specific?" })); turn.appendChild(el("div", { class: "chips inline" }, others.map(function (d) { return el("button", { type: "button", class: "chip", text: d.t.length > 60 ? d.t.slice(0, 57) + "…" : d.t, onclick: function () { ask(d.t, true); } }); }))); }
      }
      if (papers.length) { turn.appendChild(el("h4", { text: "Research in the corpus" })); turn.appendChild(el("ul", { class: "papers" }, papers.map(paperItem))); }
      if (invs.length) { turn.appendChild(el("h4", { text: "Investigations" })); turn.appendChild(el("ul", { class: "papers" }, invs.map(function (c) { return el("li", { class: "paper" }, [el("a", { href: c.slug + "/index.html", text: c.title }), el("span", { class: "sub", text: " " + (c.place || "") })]); }))); }
      if (!nothing) turn.appendChild(el("p", { class: "sub" }, [el("a", { href: "#/explore?q=" + encodeURIComponent(searched), text: "See all matches in Explore" })]));
      if (S.token) askClaude(searched, turn);
      else {
        setState("idle");
        S.history.push({ q: searched, a: "" });
        turn.appendChild(el("div", { class: "notice n-info" }, [el("span", { class: "n-icon", text: "i" }), el("span", {}, [
          "For a written answer from Claude, connect GitHub once in ", el("a", { href: "#", text: "Settings", onclick: function (e) { e.preventDefault(); openSettings(); } }), ". Charts and sources above need no sign-in."])]));
      }
      turn.scrollIntoView({ behavior: "smooth", block: "start" });
    }).catch(function (e) { setState("idle"); turn.appendChild(el("p", { class: "warn-text", text: "The data could not be loaded: " + e.message })); });
  }

  // ---------- voice
  var Rec = window.SpeechRecognition || window.webkitSpeechRecognition, rec = null;
  function toggleMic() {
    if (!Rec) { toast("Voice input is not available in this browser. Type instead."); return; }
    if (rec) { rec.stop(); return; }
    rec = new Rec(); rec.lang = "en-US"; rec.interimResults = true;
    var finalText = "";
    rec.onstart = function () { setState("listening"); };
    rec.onresult = function (e) { var t = ""; for (var i = 0; i < e.results.length; i++) { t += e.results[i][0].transcript; if (e.results[i].isFinal) finalText = t; } $("q").value = t; };
    rec.onerror = function (e) { toast(e.error === "not-allowed" ? "Microphone access was refused." : "Voice input stopped: " + e.error); };
    rec.onend = function () { rec = null; setState("idle"); if (finalText.trim()) { $("q").value = ""; ask(finalText); } };
    rec.start();
  }
  function toast(msg) { var t = $("toast"); t.textContent = msg; t.hidden = false; clearTimeout(toast.t); toast.t = setTimeout(function () { t.hidden = true; }, 5000); }

  // ---------- explore
  function renderExplore(q) {
    var list = $("results"), detail = $("detail");
    if (q !== undefined) $("xq").value = q;
    q = $("xq").value.trim();
    var country = S.filter.country || S.site.primary;
    $("xcount").textContent = "Loading " + countryName(country) + "…";
    loadDocs(country).then(function (docs) {
      var kind = S.filter.kind === "all" ? undefined : S.filter.kind, hits;
      if (S.filter.year) hits = (q ? search(q, { docs: docs, kind: "literature", limit: 400 }) : docs.filter(function (d) { return d.s === "lit"; })).filter(function (d) { return d.y[0] === S.filter.year; }).slice(0, 60);
      else if (q) hits = search(q, { docs: docs, kind: kind, source: S.filter.source || undefined, limit: 40 });
      else hits = docs.filter(function (d) { return (S.filter.source ? d.s === S.filter.source : d.s !== "lit" && d.s !== "dhs") && (d.v || d.s === "lit") && (!kind || (kind === "indicator") === (d.s !== "lit")); }).slice(0, 40);
      $("xcount").textContent = countryName(country) + " · " + hits.length + (hits.length >= 40 ? "+" : "") + " shown" + (S.filter.year ? " · published " + S.filter.year : "");
      list.textContent = "";
      hits.forEach(function (d, i) {
        var lit = d.s === "lit";
        var b = el("button", { class: "result", type: "button", onclick: function () {
          Array.prototype.forEach.call(list.children, function (c) { c.removeAttribute("aria-current"); }); b.setAttribute("aria-current", "true");
          detail.textContent = "";
          if (lit) detail.appendChild(el("article", { class: "card" }, [el("h4", { text: d.t }), el("p", { class: "sub", text: d.y[0] + (d.j ? " · " + d.j : "") }), d.x ? el("p", { class: "sub", text: d.x }) : null,
            el("p", { text: d.a ? "The abstract is stored in the repository." : "The abstract is not stored in the repository. Claude reads it from the source when it answers." }),
            d.u ? el("p", {}, [el("a", { href: d.u, target: "_blank", rel: "noopener noreferrer", text: "Open the record at its source" })]) : null]));
          else detail.appendChild(seriesCard(d, false));
          if (window.matchMedia("(max-width: 900px)").matches) detail.scrollIntoView({ behavior: "smooth" });
        } }, [el("strong", { text: d.t }), el("span", { class: "sub", text: (SOURCE[d.s] || d.s) + " · " + d.y[0] + (d.y[1] && d.y[1] !== d.y[0] ? "–" + d.y[1] : "") + (lit && d.j ? " · " + d.j : "") })]);
        list.appendChild(b);
        if (i === 0 && !window.matchMedia("(max-width: 900px)").matches) b.click();
      });
      if (!hits.length) { list.appendChild(el("p", { class: "none", text: "No matches. The search is by keyword; try other terms." })); detail.textContent = ""; }
    }).catch(function (e) { $("xcount").textContent = "Could not load " + countryName(country) + ": " + e.message; });
  }
  function paintYears() {
    var country = S.filter.country || S.site.primary, pairs = (S.site.literature_by_year || {})[country] || [];
    pairs = pairs.filter(function (p) { return p[0] >= 1990; });
    $("lit-title").textContent = "Research on " + countryName(country) + " by publication year";
    if (pairs.length) barChart($("lit-years"), pairs, "Papers in the corpus by publication year", function (year) { S.filter.year = year; renderExplore(); $("results").scrollIntoView({ behavior: "smooth" }); });
    else $("lit-years").textContent = "";
  }
  function segmented(host, options, current, onPick) {
    host.textContent = "";
    options.forEach(function (o) { host.appendChild(el("button", { type: "button", "aria-pressed": String(o[0] === current), text: o[1], onclick: function () { onPick(o[0]); segmented(host, options, o[0], onPick); } })); });
  }

  // ---------- investigations and history
  function renderInvestigations() {
    var host = $("inv-list"); host.textContent = "";
    (S.site.investigations || []).forEach(function (c) {
      host.appendChild(el("li", { class: "inv-card" }, [
        el("h3", {}, [el("a", { href: c.slug + "/index.html", text: c.title }), c.example ? el("span", { class: "badge", text: "Worked example" }) : null]),
        c.error ? el("p", { class: "warn-text", text: c.error }) : el("p", { text: c.concern }),
        c.error ? null : el("p", { class: "sub" }, [el("span", { text: c.place }), el("span", { class: "pips" }, (c.statuses || []).map(function (s) { return el("span", { class: "dot s-" + (s.status || "none"), title: s.title }); })),
          el("span", { text: c.model_ready ? "Generated analysis included" : "Structured checks only" }), el("span", { text: "Updated " + c.generated })])]));
    });
    if (!host.children.length) host.appendChild(el("p", { class: "none", text: "No investigations yet." }));
  }
  function startInvestigation(e) {
    e.preventDefault();
    var f = e.target, v = function (n) { return (f.elements[n].value || "").trim(); };
    var sections = [["Reported public health concern", v("concern")], ["Who reported or identified it?", v("reported_by")], ["Target population", v("population")], ["Country", v("country")],
      ["Province / state", v("province")], ["District", v("district")], ["Municipality", v("municipality")], ["Ward or community", v("community")], ["Research objectives", v("objectives")],
      ["Previous interventions tried here", v("history")], ["If none are known, where did you look?", v("history_none")]];
    var body = sections.map(function (s) { return "### " + s[0] + "\n\n" + (s[1] || "_No response_"); }).join("\n\n");
    var title = "Investigation: " + v("concern").slice(0, 70), out = $("inv-status");
    if (!S.token) { window.open("https://github.com/" + REPO + "/issues/new?template=investigation.yml", "_blank", "noopener"); out.textContent = "Connect GitHub in Settings to submit from this page. The GitHub form has been opened instead."; return; }
    out.textContent = "Creating the investigation on GitHub…"; setState("thinking");
    gh("/issues", { method: "POST", body: { title: title, body: body, labels: ["investigation"] } }).then(function (issue) {
      setState("idle"); f.reset(); out.textContent = "";
      out.appendChild(el("span", {}, ["Created. GitHub is running the pipeline now; the report appears here in a few minutes. ", el("a", { href: issue.html_url, target: "_blank", rel: "noopener noreferrer", text: "Follow progress" })]));
    }).catch(function (err) { setState("idle"); out.textContent = err.message; });
  }
  function renderHistory() {
    var host = $("history-list"); host.textContent = ""; host.appendChild(el("p", { class: "sub", text: "Loading questions from GitHub…" }));
    gh("/issues?labels=question&state=all&per_page=30").then(function (issues) {
      host.textContent = "";
      issues.filter(function (i) { return !i.pull_request; }).forEach(function (i) {
        var d = el("details", { class: "past" }, [el("summary", {}, [el("strong", { text: i.title }), el("span", { class: "sub", text: " " + i.created_at.slice(0, 10) + (i.state === "open" ? " · waiting" : "") })])]);
        d.addEventListener("toggle", function () {
          if (!d.open || d.dataset.loaded) return; d.dataset.loaded = "1";
          gh("/issues/" + i.number + "/comments").then(function (cs) { var a = latestAnswer(cs); d.appendChild(a ? renderAnswer(a) : el("p", { class: "none", text: "No answer has been posted yet." })); }).catch(function (e) { d.appendChild(el("p", { class: "warn-text", text: e.message })); });
        });
        host.appendChild(d);
      });
      if (!host.children.length) host.appendChild(el("p", { class: "none", text: "No questions have been asked yet." }));
    }).catch(function (e) { host.textContent = e.message; });
  }

  // ---------- settings
  function openSettings() { $("token").value = S.token; $("speak").checked = S.speak; $("settings-status").textContent = S.token ? "Connected on this device." : ""; $("settings").showModal(); }
  function saveSettings(e) {
    e.preventDefault();
    var t = $("token").value.trim(); S.speak = $("speak").checked; localStorage.setItem("chi.speak", S.speak ? "1" : "0");
    if (!t) { S.token = ""; localStorage.removeItem("chi.token"); $("settings").close(); paintConnection(); return; }
    // Catch a wrong paste here, with a message that says what is wrong, instead of sending it to GitHub.
    if (!/^(github_pat_|gh[pousr]_)[A-Za-z0-9_]{20,}$/.test(t)) {
      $("token").value = "";
      $("settings-status").textContent = "That is not a GitHub token" + (/\s/.test(t) ? " (it is " + t.length + " characters of text, so something else was on the clipboard)" : "") + ". A token is one unbroken string starting with github_pat_. On GitHub, press the copy button beside the new token, then paste here.";
      return;
    }
    var prev = S.token; S.token = t; $("settings-status").textContent = "Checking with GitHub…";
    gh("").then(function (repo) {
      if (!repo.permissions || !(repo.permissions.push || repo.permissions.triage || repo.permissions.admin)) throw new Error("That account cannot open labelled issues on this repository. Ask the owner to add it as a collaborator.");
      localStorage.setItem("chi.token", t); $("settings").close(); paintConnection(); toast("GitHub connected on this device.");
    }).catch(function (err) { S.token = prev; $("settings-status").textContent = err.message; });
  }
  function paintConnection() { var b = $("connect"); b.textContent = S.token ? "Connected" : "Connect GitHub"; b.classList.toggle("on", !!S.token); }

  // ---------- routing and start-up
  function route() {
    var hash = location.hash.replace(/^#\/?/, ""), name = hash.split("?")[0] || "ask", query = new URLSearchParams(hash.split("?")[1] || "");
    if (!$("view-" + name)) name = "ask";
    Array.prototype.forEach.call(document.querySelectorAll(".view"), function (v) { v.hidden = v.id !== "view-" + name; });
    Array.prototype.forEach.call(document.querySelectorAll(".topbar nav a"), function (a) { if (a.getAttribute("href") === "#/" + (name === "ask" ? "" : name)) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
    if (name === "explore") renderExplore(query.get("q") === null ? undefined : query.get("q"));
    if (name === "investigations") renderInvestigations();
    if (name === "history") renderHistory();
    window.scrollTo(0, 0);
  }
  function start(site) {
    S.site = site;
    var others = (site.countries || []).filter(function (c) { return c.iso3 !== site.primary && c.total; });
    $("lede").textContent = "Answers come from the data stored in this repository: " + site.corpus.total.toLocaleString() + " documents, " + site.corpus.year_min + "–" + site.corpus.year_max + ". " +
      site.corpus.primary_total.toLocaleString() + " on " + (site.corpus.country || "the country") + (others.length ? ", the rest on " + others.map(function (c) { return c.name; }).join(", ") + " for comparison" : "") +
      ". Charts and sources appear at once. Claude’s written answer follows.";
    segmented($("mode"), MODES, "answer", setMode);
    ["Maternal mortality", "Antenatal care coverage", "Child stunting", "Diarrhoea in children under five", "Tuberculosis incidence", "Out-of-pocket health spending"].forEach(function (c) { $("chips").appendChild(el("button", { type: "button", class: "chip", text: c, onclick: function () { ask(c); } })); });
    $("ask-form").addEventListener("submit", function (e) { e.preventDefault(); var q = $("q").value; $("q").value = ""; ask(q); });
    $("q").addEventListener("keydown", function (e) { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("ask-form").requestSubmit(); } });
    $("mic").addEventListener("click", toggleMic); $("orb").addEventListener("click", toggleMic);
    $("connect").addEventListener("click", openSettings); $("settings-form").addEventListener("submit", saveSettings);
    $("settings-cancel").addEventListener("click", function () { $("settings").close(); });
    $("xform").addEventListener("submit", function (e) { e.preventDefault(); S.filter.year = null; renderExplore(); });
    segmented($("xkind"), [["all", "Everything"], ["indicator", "Indicators"], ["literature", "Research"]], "all", function (k) { S.filter.kind = k; S.filter.year = null; renderExplore(); });
    segmented($("xsource"), [["", "All sources"], ["worldbank", "World Bank"], ["who_gho", "WHO"], ["dhs", "DHS"], ["lit", "Research"]], "", function (s) { S.filter.source = s; S.filter.year = null; renderExplore(); });
    segmented($("xcountry"), (site.countries || []).filter(function (c) { return c.total; }).map(function (c) { return [c.iso3 === site.primary ? "" : c.iso3, c.name + " " + c.total.toLocaleString()]; }), "", function (c) { S.filter.country = c; S.filter.year = null; paintYears(); renderExplore(); });
    paintYears();
    $("inv-form").addEventListener("submit", startInvestigation);
    paintConnection(); window.addEventListener("hashchange", route); route();
    loadDocs();
  }
  fetch("data/site.json", { cache: "no-cache" }).then(function (r) { if (!r.ok) throw new Error("site.json " + r.status); return r.json(); }).then(start).catch(function (e) { $("lede").textContent = "The site data could not be loaded: " + e.message; });
})();
