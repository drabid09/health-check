/* The in-page assistant. Everything here runs in the browser against files published from the
   repository; the only network calls are to this site and to api.github.com. Text from data and
   from GitHub is always inserted as text, never as HTML. */
(function () {
  "use strict";
  var REPO = document.body.dataset.repo;
  var API = "https://api.github.com/repos/" + REPO;
  var S = { site: null, docs: null, idf: {}, token: localStorage.getItem("chi.token") || "", speak: localStorage.getItem("chi.speak") === "1",
            filter: { kind: "all", source: "" } };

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
  function getJSON(url) { return fetch(url).then(function (r) { if (!r.ok) throw new Error(url + " " + r.status); return r.json(); }); }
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
  function loadDocs() {
    if (S.docs) return Promise.resolve(S.docs);
    return getJSON("data/search.json").then(function (docs) {
      docs.forEach(function (d) { d._t = d.t.toLowerCase(); d._x = (d.x || "").toLowerCase() + " " + (d.j || "").toLowerCase(); });
      S.docs = docs;
      return docs;
    });
  }
  function search(q, opts) {
    opts = opts || {};
    var ts = terms(q), docs = S.docs || [], n = docs.length, out = [];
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
    return fetch(API + path, { method: opts.method || "GET", headers: headers, body: opts.body ? JSON.stringify(opts.body) : undefined }).then(function (r) {
      if (r.status === 401) throw new Error("GitHub rejected the access token. Open Settings and connect again.");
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
  function waitForAnswer(number, onTick) {
    var started = Date.now();
    return new Promise(function (resolve, reject) {
      (function poll() {
        gh("/issues/" + number + "/comments").then(function (comments) {
          for (var i = 0; i < comments.length; i++) { var a = decodeAnswer(comments[i].body); if (a) return resolve(a); }
          var secs = Math.round((Date.now() - started) / 1000);
          if (secs > 600) return reject(new Error("No answer after ten minutes. Check the Actions tab of the repository."));
          onTick(secs); setTimeout(poll, S.token ? 5000 : 15000);
        }).catch(reject);
      })();
    });
  }

  // ---------- the conversation
  var BASIS = { evidence: ["b-evidence", "Evidence-backed"], recorded_input: ["b-recorded", "From the record"], ai_hypothesis: ["b-hypothesis", "Hypothesis, not validated"] };
  function renderAnswer(a) {
    var box = el("div", { class: "written" });
    box.appendChild(el("h4", {}, ["Written answer ", el("span", { class: "origin ai", text: a.model_ready ? "Generated analysis" : "Retrieval only" })]));
    if (a.answer && a.answer.length) {
      box.appendChild(el("ul", { class: "findings" }, a.answer.map(function (f) {
        var b = BASIS[f.basis] || ["", f.basis];
        return el("li", { class: "finding f-" + f.basis }, [el("p", { text: f.statement }),
          el("div", { class: "meta" }, [el("span", { class: "basis " + b[0], text: b[1] }), el("span", { class: "refs" }, (f.refs || []).map(function (r) { return el("span", { class: "ref", text: r }); })), el("span", { text: "Confidence: " + f.confidence })]),
          f.caveat ? el("p", { class: "caveat", text: f.caveat }) : null]);
      })));
    }
    if (a.note) box.appendChild(el("div", { class: "notice n-info" }, [el("span", { class: "n-icon", text: "i" }), el("span", { text: a.note })]));
    if (a.not_answerable && a.not_answerable.length) { box.appendChild(el("h4", { text: "Not answerable from the sources" })); box.appendChild(el("ul", { class: "plain" }, a.not_answerable.map(function (x) { return el("li", { text: x }); }))); }
    if (a.sources && a.sources.length) box.appendChild(el("details", {}, [el("summary", { text: "Sources Claude was given (" + a.sources.length + ")" }), el("ol", { class: "references" }, a.sources.map(function (s) {
      var href = /^https?:/.test(s.url) ? s.url : s.url;
      return el("li", {}, [el("span", { class: "ref", text: s.ref }), " ", href ? el("a", { href: href, target: "_blank", rel: "noopener noreferrer", text: s.title }) : s.title, el("span", { class: "sub", text: " · " + s.source })]);
    }))]));
    if (a.flags && a.flags.length) box.appendChild(el("details", {}, [el("summary", { text: "Evidence verification (" + a.flags.length + ")" }), el("ul", { class: "plain" }, a.flags.map(function (x) { return el("li", { text: x }); }))]));
    box.appendChild(el("p", { class: "sub", text: (a.model_ready ? a.model : "No model was used") + " · " + a.generated + " · Population-level decision support, not medical advice." }));
    return box;
  }
  function speak(a) {
    if (!S.speak || !window.speechSynthesis || !a.answer || !a.answer.length) return;
    var u = new SpeechSynthesisUtterance(a.answer.slice(0, 3).map(function (f) { return f.statement; }).join(" "));
    u.onstart = function () { setState("speaking"); }; u.onend = function () { setState("idle"); };
    window.speechSynthesis.cancel(); window.speechSynthesis.speak(u);
  }
  function askClaude(q, turn) {
    var status = el("div", { class: "pending", role: "status" }, [el("span", { class: "mini-orb" }), el("span", { text: "Sending the question to GitHub…" })]);
    turn.appendChild(status); setState("thinking");
    function fail(err) { status.className = "notice n-warn"; status.textContent = err.message; setState("idle"); }
    gh("/issues", { method: "POST", body: { title: q.length > 90 ? q.slice(0, 87) + "…" : q, body: q, labels: ["question"] } }).then(function (issue) {
      status.lastChild.textContent = "Claude is reading the sources on GitHub. This usually takes about a minute.";
      return waitForAnswer(issue.number, function (secs) { status.lastChild.textContent = "Claude is writing the answer on GitHub… " + secs + " s"; });
    }).then(function (a) { status.remove(); turn.appendChild(renderAnswer(a)); setState("idle"); speak(a); }).catch(fail);
  }
  function ask(q) {
    q = q.trim(); if (!q) return;
    document.body.classList.add("talking");
    var thread = $("thread"), turn = el("section", { class: "turn" });
    thread.appendChild(el("div", { class: "bubble you", text: q })); thread.appendChild(turn);
    setState("thinking");
    loadDocs().then(function () {
      var inds = search(q, { kind: "indicator", limit: 3 }), papers = search(q, { kind: "literature", limit: 5 });
      var qt = terms(q), invs = (S.site.investigations || []).filter(function (c) { var hay = (c.title + " " + (c.concern || "")).toLowerCase(); return qt.some(function (t) { return hay.indexOf(t) >= 0; }); });
      if (!inds.length && !papers.length && !invs.length) turn.appendChild(el("p", { class: "none", text: "Nothing in the repository matches those words. Try other terms; the search is by keyword." }));
      if (inds.length) { turn.appendChild(el("h4", {}, ["From the data ", el("span", { class: "origin", text: "From the record" })])); turn.appendChild(el("div", { class: "cards" }, inds.map(function (d) { return seriesCard(d, true); }))); }
      if (papers.length) { turn.appendChild(el("h4", { text: "Research in the corpus" })); turn.appendChild(el("ul", { class: "papers" }, papers.map(paperItem))); }
      if (invs.length) { turn.appendChild(el("h4", { text: "Investigations" })); turn.appendChild(el("ul", { class: "papers" }, invs.map(function (c) { return el("li", { class: "paper" }, [el("a", { href: c.slug + "/index.html", text: c.title }), el("span", { class: "sub", text: " " + (c.place || "") })]); }))); }
      turn.appendChild(el("p", { class: "sub" }, [el("a", { href: "#/explore?q=" + encodeURIComponent(q), text: "See all matches in Explore" })]));
      if (S.token) askClaude(q, turn);
      else {
        setState("idle");
        turn.appendChild(el("div", { class: "notice n-info" }, [el("span", { class: "n-icon", text: "i" }), el("span", {}, [
          "For a written answer from Claude, connect GitHub once in ", el("a", { href: "#", text: "Settings", onclick: function (e) { e.preventDefault(); openSettings(); } }), ". Charts and sources above need no sign-in."])]));
      }
      turn.scrollIntoView({ behavior: "smooth", block: "start" });
    });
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
    loadDocs().then(function () {
      var kind = S.filter.kind === "all" ? undefined : S.filter.kind, hits;
      if (q) hits = search(q, { kind: kind, source: S.filter.source || undefined, limit: 40 });
      else hits = S.docs.filter(function (d) { return (S.filter.source ? d.s === S.filter.source : d.s !== "lit" && d.s !== "dhs") && d.v && (!kind || (kind === "indicator") === (d.s !== "lit")); }).slice(0, 40);
      if (S.filter.year) hits = (q ? search(q, { kind: "literature", limit: 400 }) : S.docs.filter(function (d) { return d.s === "lit"; })).filter(function (d) { return d.y[0] === S.filter.year; }).slice(0, 60);
      $("xcount").textContent = hits.length + (hits.length >= 40 ? "+" : "") + " shown" + (S.filter.year ? " · published " + S.filter.year : "");
      list.textContent = "";
      hits.forEach(function (d, i) {
        var lit = d.s === "lit";
        var b = el("button", { class: "result", type: "button", onclick: function () {
          Array.prototype.forEach.call(list.children, function (c) { c.removeAttribute("aria-current"); }); b.setAttribute("aria-current", "true");
          detail.textContent = "";
          if (lit) detail.appendChild(el("article", { class: "card" }, [el("h4", { text: d.t }), el("p", { class: "sub", text: d.y[0] + (d.j ? " · " + d.j : "") }), d.x ? el("p", { class: "sub", text: d.x }) : null,
            el("p", { text: d.a ? "The abstract is stored in the repository corpus." : "The abstract is not stored because the article is not openly licensed." }), el("p", {}, [el("a", { href: d.u, target: "_blank", rel: "noopener noreferrer", text: "Open the record at Europe PMC" })])]));
          else detail.appendChild(seriesCard(d, false));
          if (window.matchMedia("(max-width: 900px)").matches) detail.scrollIntoView({ behavior: "smooth" });
        } }, [el("strong", { text: d.t }), el("span", { class: "sub", text: (SOURCE[d.s] || d.s) + " · " + d.y[0] + (d.y[1] && d.y[1] !== d.y[0] ? "–" + d.y[1] : "") + (lit && d.j ? " · " + d.j : "") })]);
        list.appendChild(b);
        if (i === 0 && !window.matchMedia("(max-width: 900px)").matches) b.click();
      });
      if (!hits.length) { list.appendChild(el("p", { class: "none", text: "No matches. The search is by keyword; try other terms." })); detail.textContent = ""; }
    });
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
          gh("/issues/" + i.number + "/comments").then(function (cs) { var a = null; cs.forEach(function (c) { a = a || decodeAnswer(c.body); }); d.appendChild(a ? renderAnswer(a) : el("p", { class: "none", text: "No answer has been posted yet." })); }).catch(function (e) { d.appendChild(el("p", { class: "warn-text", text: e.message })); });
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
    $("lede").textContent = "Answers come from the data stored in this repository: " + site.corpus.total.toLocaleString() + " documents for " + (site.corpus.country || "the country") + ", " + site.corpus.year_min + "–" + site.corpus.year_max +
      ". Charts and sources appear at once. Claude’s written answer follows in about a minute.";
    ["Maternal mortality", "Antenatal care coverage", "Child stunting", "Diarrhoea in children under five", "Tuberculosis incidence", "Out-of-pocket health spending"].forEach(function (c) { $("chips").appendChild(el("button", { type: "button", class: "chip", text: c, onclick: function () { ask(c); } })); });
    $("ask-form").addEventListener("submit", function (e) { e.preventDefault(); var q = $("q").value; $("q").value = ""; ask(q); });
    $("q").addEventListener("keydown", function (e) { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("ask-form").requestSubmit(); } });
    $("mic").addEventListener("click", toggleMic); $("orb").addEventListener("click", toggleMic);
    $("connect").addEventListener("click", openSettings); $("settings-form").addEventListener("submit", saveSettings);
    $("settings-cancel").addEventListener("click", function () { $("settings").close(); });
    $("xform").addEventListener("submit", function (e) { e.preventDefault(); S.filter.year = null; renderExplore(); });
    segmented($("xkind"), [["all", "Everything"], ["indicator", "Indicators"], ["literature", "Research"]], "all", function (k) { S.filter.kind = k; S.filter.year = null; renderExplore(); });
    segmented($("xsource"), [["", "All sources"], ["worldbank", "World Bank"], ["who_gho", "WHO"], ["dhs", "DHS"], ["lit", "Research"]], "", function (s) { S.filter.source = s; S.filter.year = null; renderExplore(); });
    if (site.literature_by_year.length) barChart($("lit-years"), site.literature_by_year, "Papers in the corpus by publication year", function (year) { S.filter.year = year; renderExplore(); $("results").scrollIntoView({ behavior: "smooth" }); });
    $("inv-form").addEventListener("submit", startInvestigation);
    paintConnection(); window.addEventListener("hashchange", route); route();
    loadDocs();
  }
  getJSON("data/site.json").then(start).catch(function (e) { $("lede").textContent = "The site data could not be loaded: " + e.message; });
})();
