(function () {
  "use strict";

  var TIME_ADD_S = 0.01;
  var MISSING_FLOOR_S = 300;
  var MISSING_PENALTY = 2;
  var SUMMARY_MAX_RATIO = 10000;
  var THEME_KEY = "clockbench-theme";
  var DURATION_UNITS = [
    { label: "ms", div: 1, max: 1000 },
    { label: "sec", div: 1000, max: 60 },
    { label: "min", div: 60000, max: 60 },
    { label: "hr", div: 3600000, max: Infinity },
  ];
  var METRICS = [
    { id: "cold", label: "Cold relative" },
    { id: "warm", label: "Warm relative" },
    { id: "ingest", label: "Ingest" },
    { id: "storage", label: "Storage" },
    { id: "coverage", label: "PromQL coverage" },
  ];

  var state = {
    catalog: null,
    dashboard: null,
    size: null,
    metric: "cold",
    horizons: {},
    systems: {},
    theme: "dark",
  };

  function $(id) {
    return document.getElementById(id);
  }

  function parseHash() {
    var raw = (location.hash || "").replace(/^#/, "");
    var out = {};
    raw.split("&").forEach(function (part) {
      if (!part) return;
      var kv = part.split("=");
      out[decodeURIComponent(kv[0])] = decodeURIComponent(kv.slice(1).join("=") || "");
    });
    return out;
  }

  function writeHash() {
    var parts = ["size=" + encodeURIComponent(state.size || "")];
    parts.push("metric=" + encodeURIComponent(state.metric));
    var hz = selectedKeys(state.horizons);
    var allHz = Object.keys(state.horizons);
    if (hz.length && hz.length !== allHz.length) {
      parts.push("horizons=" + encodeURIComponent(hz.join(",")));
    }
    var sys = selectedKeys(state.systems);
    var allSys = Object.keys(state.systems);
    if (sys.length && sys.length !== allSys.length) {
      parts.push("systems=" + encodeURIComponent(sys.join(",")));
    }
    if (state.theme === "light") parts.push("theme=light");
    var next = "#" + parts.join("&");
    if (location.hash !== next) history.replaceState(null, "", next);
  }

  function selectedKeys(map) {
    return Object.keys(map).filter(function (k) {
      return map[k];
    });
  }

  function setStatus(msg, kind) {
    var el = $("status");
    el.textContent = msg || "";
    if (kind) el.setAttribute("data-kind", kind);
    else el.removeAttribute("data-kind");
  }

  function pill(label, opts) {
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "pill";
    btn.textContent = label;
    if (opts.radio) {
      btn.setAttribute("role", "radio");
      btn.setAttribute("aria-checked", opts.on ? "true" : "false");
    } else {
      btn.setAttribute("aria-pressed", opts.on ? "true" : "false");
    }
    if (opts.disabled) btn.disabled = true;
    btn.addEventListener("click", opts.onClick);
    return btn;
  }

  function fillPills(host, items, radio) {
    host.innerHTML = "";
    items.forEach(function (item) {
      host.appendChild(
        pill(item.label, {
          radio: radio,
          on: item.on,
          disabled: item.disabled,
          onClick: item.onClick,
        })
      );
    });
  }

  function geomean(values) {
    var vals = values.filter(function (v) {
      return v && v > 0;
    });
    if (!vals.length) return null;
    var sum = 0;
    vals.forEach(function (v) {
      sum += Math.log(v);
    });
    return Math.exp(sum / vals.length);
  }

  function penaltyS(successTimes) {
    var floor = MISSING_FLOOR_S;
    successTimes.forEach(function (t) {
      if (t > floor) floor = t;
    });
    return MISSING_PENALTY * floor;
  }

  function ratio(curr, best) {
    if (curr == null || best == null || best <= 0) return null;
    return (TIME_ADD_S + curr) / (TIME_ADD_S + best);
  }

  function fmtInt(n) {
    if (n == null || Number.isNaN(n)) return "n/a";
    return Math.round(n).toLocaleString("en-US");
  }

  function fmtNum(n, digits) {
    if (n == null || Number.isNaN(n)) return "n/a";
    return n.toFixed(digits);
  }

  function fmtDays(n) {
    if (n == null || Number.isNaN(n)) return "n/a";
    return String(Math.ceil(n));
  }

  function fmtDurationMs(ms) {
    if (ms == null || Number.isNaN(ms)) return "n/a";
    for (var i = 0; i < DURATION_UNITS.length; i++) {
      var unit = DURATION_UNITS[i];
      var scaled = Number((ms / unit.div).toFixed(2));
      if (Math.abs(scaled) < unit.max || i === DURATION_UNITS.length - 1) {
        return scaled.toFixed(2) + " " + unit.label;
      }
    }
  }

  function fmtDurationS(seconds) {
    if (seconds == null) return "n/a";
    return fmtDurationMs(seconds * 1000);
  }

  function sourceUrl(source) {
    if (!source) return null;
    var match = /(https?:\/\/[^\s)]+)/.exec(source);
    return match ? match[1] : null;
  }

  function heatColor(rel) {
    if (rel == null) return "transparent";
    var r = 0;
    var g = 0;
    var b = 0;
    /// rel below 1 - green; 1 to 2 - green to yellow; 2 to 10 - yellow to
    /// red; 10 and beyond - red darkening towards black.
    if (rel < 1) {
      r = 232;
      g = 255;
      b = 232;
    } else if (rel <= 1) {
      g = 255;
    } else if (rel <= 2) {
      g = 255;
      r = (rel - 1) * 255;
    } else if (rel <= 10) {
      g = ((10 - rel) / 8) * 255;
      r = 255;
    } else {
      r = (1 - (rel - 10) / (rel - 10 + 1000)) * 255;
    }
    return "rgb(" + r + ", " + g + ", " + b + ")";
  }

  function heatTextColor(rel) {
    return rel == null || rel > 10 ? "#fff" : "#000";
  }

  function applyTheme() {
    document.documentElement.setAttribute("data-theme", state.theme === "light" ? "light" : "dark");
    var btn = $("theme-toggle");
    btn.textContent = state.theme === "light" ? "☾" : "☀";
    btn.setAttribute("aria-label", state.theme === "light" ? "Use dark theme" : "Use light theme");
    btn.setAttribute("aria-pressed", state.theme === "light" ? "true" : "false");
    try {
      localStorage.setItem(THEME_KEY, state.theme);
    } catch (e) {}
  }

  function catalogBySize() {
    var map = {};
    (state.catalog.sizes || []).forEach(function (e) {
      map[e.size] = e;
    });
    return map;
  }

  function chooseSize(requested) {
    var sizes = state.catalog.sizes || [];
    if (!sizes.length) return null;
    var ids = sizes.map(function (e) {
      return e.size;
    });
    if (requested && ids.indexOf(requested) !== -1) return requested;
    if (ids.indexOf(state.catalog.default) !== -1) return state.catalog.default;
    return ids[0];
  }

  function renderSizePills() {
    fillPills(
      $("size-pills"),
      (state.catalog.sizes || []).map(function (e) {
        return {
          label: e.size,
          on: e.size === state.size,
          onClick: function () {
            if (e.size !== state.size) loadSize(e.size);
          },
        };
      }),
      true
    );
  }

  function renderMetricPills() {
    fillPills(
      $("metric-pills"),
      METRICS.map(function (m) {
        return {
          label: m.label,
          on: m.id === state.metric,
          onClick: function () {
            state.metric = m.id;
            writeHash();
            renderBoard();
            renderMetricPills();
          },
        };
      }),
      true
    );
  }

  function renderHorizonPills() {
    var dash = state.dashboard;
    if (!dash) return;
    fillPills(
      $("horizon-pills"),
      (dash.horizons || []).map(function (h) {
        return {
          label: h,
          on: !!state.horizons[h],
          onClick: function () {
            state.horizons[h] = !state.horizons[h];
            if (!selectedKeys(state.horizons).length) state.horizons[h] = true;
            writeHash();
            renderHorizonPills();
            renderBoard();
          },
        };
      }),
      false
    );
  }

  function entryKey(s) {
    return s.entry || s.backend;
  }

  function systemVersionLabel(s) {
    return s.version || null;
  }

  function systemDisplayName(s) {
    var version = systemVersionLabel(s);
    return version ? s.backend + " (" + version + ")" : s.backend;
  }

  function systemHeaderLabel(s) {
    var version = systemVersionLabel(s);
    return version ? s.backend + "\n(" + version + ")" : s.backend;
  }

  function renderSystemPills() {
    var dash = state.dashboard;
    if (!dash) return;
    fillPills(
      $("system-pills"),
      (dash.systems || []).map(function (s) {
        var key = entryKey(s);
        return {
          label: systemDisplayName(s),
          on: !!state.systems[key],
          onClick: function () {
            state.systems[key] = !state.systems[key];
            if (!selectedKeys(state.systems).length) state.systems[key] = true;
            writeHash();
            renderSystemPills();
            renderBoard();
          },
        };
      }),
      false
    );
  }

  function activeQueries() {
    var dash = state.dashboard;
    var hz = selectedKeys(state.horizons);
    return (dash.queries || []).filter(function (q) {
      return !q.horizon || hz.indexOf(q.horizon) !== -1;
    });
  }

  function activeSystems() {
    return (state.dashboard.systems || []).filter(function (s) {
      return state.systems[entryKey(s)];
    });
  }

  function latencyKey() {
    return state.metric === "warm" ? "warm_s" : "cold_s";
  }

  function relativeScores(key) {
    var queries = activeQueries();
    var systems = activeSystems();
    var names = systems.map(entryKey);
    var scores = {};
    names.forEach(function (backend) {
      var success = [];
      queries.forEach(function (q) {
        var info = (q.systems || {})[backend] || {};
        if (info.ok && info[key] != null) success.push(info[key]);
      });
      var pen = penaltyS(success);
      var ratios = [];
      queries.forEach(function (q) {
        var best = null;
        names.forEach(function (other) {
          var info = (q.systems || {})[other] || {};
          if (info.ok && info[key] != null && (best == null || info[key] < best)) {
            best = info[key];
          }
        });
        if (best == null) return;
        var info = (q.systems || {})[backend] || {};
        var curr = info.ok && info[key] != null ? info[key] : pen;
        var r = ratio(curr, best);
        if (r != null) ratios.push(r);
      });
      scores[backend] = geomean(ratios);
    });
    return scores;
  }

  function metricValue(system, scores) {
    if (state.metric === "cold" || state.metric === "warm") {
      return { value: scores[entryKey(system)], better: "low", unit: "x" };
    }
    if (state.metric === "ingest") {
      return { value: system.samples_per_sec, better: "high", unit: "/s" };
    }
    if (state.metric === "storage") {
      return { value: system.bytes_per_sample, better: "low", unit: " B/sample" };
    }
    if (state.metric === "coverage") {
      if (!system.promql_total) return { value: null, better: "high", unit: "" };
      return {
        value: system.promql_ok / system.promql_total,
        better: "high",
        unit: "",
        label: system.promql_ok + "/" + system.promql_total,
      };
    }
    return { value: null, better: "low", unit: "" };
  }

  function formatMetric(item) {
    if (item.label) return item.label;
    if (item.value == null) return "n/a";
    if (state.metric === "cold" || state.metric === "warm") return fmtNum(item.value, 3) + "x";
    if (state.metric === "ingest") return fmtInt(item.value) + "/s";
    if (state.metric === "storage") return fmtNum(item.value, 2) + " B/sample";
    if (state.metric === "coverage") return fmtNum(item.value * 100, 0) + "%";
    return String(item.value);
  }

  function summaryBarRatio(item, ranked) {
    var vals = ranked
      .map(function (r) {
        return r.item.value;
      })
      .filter(function (v) {
        return v != null && v > 0;
      });
    if (!vals.length || item.value == null || item.value <= 0) return null;
    if (item.better === "low") {
      return item.value / Math.min.apply(null, vals);
    }
    return Math.max.apply(null, vals) / item.value;
  }

  function summaryBarBackground(relative) {
    if (relative == null) return "transparent";
    var percentage = (relative / SUMMARY_MAX_RATIO) * 100;
    var p1 = Math.min(100, percentage);
    var p10 = Math.min(100, percentage * 10);
    var p100 = Math.min(100, percentage * 100);
    var p1000 = Math.min(100, percentage * 1000);
    return (
      "linear-gradient(to right," +
      "var(--bar-color1) 0%," +
      "var(--bar-color1) " +
      p1 +
      "%," +
      "var(--bar-color2) " +
      p1 +
      "%," +
      "var(--bar-color2) " +
      p10 +
      "%," +
      "var(--bar-color3) " +
      p10 +
      "%," +
      "var(--bar-color3) " +
      p100 +
      "%," +
      "var(--bar-color4) " +
      p100 +
      "%," +
      "var(--bar-color4) " +
      p1000 +
      "%," +
      "transparent " +
      p1000 +
      "%," +
      "transparent 100%)"
    );
  }

  function machineLabel(d, cat) {
    var machines = (d.machines && d.machines.length ? d.machines : cat.machines) || [];
    if (machines.length) return machines.join(" + ");
    return d.machine || cat.machine || "n/a";
  }

  function renderMeta() {
    var d = state.dashboard;
    var cat = catalogBySize()[state.size] || {};
    var bits = [
      "size " + (d.size || state.size),
      "scale " + (d.scale != null ? d.scale : cat.scale),
      "step " + (d.step != null ? d.step + "s" : cat.step != null ? cat.step + "s" : "n/a"),
      "machine " + machineLabel(d, cat),
      "samples " + fmtInt(d.total_samples || cat.total_samples),
      "days " + fmtDays(d.days),
      (d.systems || []).length + " systems",
    ];
    $("board-meta").textContent = bits.join(" · ");
  }

  function renderSummary() {
    var host = $("summary");
    host.innerHTML = "";
    var systems = activeSystems();
    var scores = relativeScores(latencyKey());
    var ranked = systems.map(function (s) {
      return { system: s, item: metricValue(s, scores) };
    });
    ranked.sort(function (a, b) {
      var av = a.item.value;
      var bv = b.item.value;
      if (av == null && bv == null) return 0;
      if (av == null) return 1;
      if (bv == null) return -1;
      return a.item.better === "low" ? av - bv : bv - av;
    });
    var list = document.createElement("div");
    list.className = "rank-list";
    ranked.forEach(function (row, i) {
      var el = document.createElement("div");
      el.className = "rank-row";
      var rank = document.createElement("div");
      rank.className = "rank";
      rank.textContent = String(i + 1);
      var name = document.createElement("div");
      name.className = "name";
      if (row.system.result) {
        var a = document.createElement("a");
        a.href = "https://github.com/ClickHouse/ClickBench/blob/main/timeseries/" + row.system.result;
        a.textContent = systemDisplayName(row.system);
        name.appendChild(a);
      } else {
        name.textContent = systemDisplayName(row.system);
      }
      var track = document.createElement("div");
      track.className = "bar-track";
      var fill = document.createElement("div");
      fill.className = "bar-fill";
      var relative = summaryBarRatio(row.item, ranked);
      fill.style.background = summaryBarBackground(relative);
      if (relative != null) {
        track.title = fmtNum(relative, 3) + "x relative to the best selected system";
      }
      track.appendChild(fill);
      var score = document.createElement("div");
      score.className = "score";
      score.textContent = formatMetric(row.item);
      el.appendChild(rank);
      el.appendChild(name);
      el.appendChild(track);
      el.appendChild(score);
      list.appendChild(el);
    });
    host.appendChild(list);
  }

  function renderHeatmap() {
    var host = $("heatmap");
    host.innerHTML = "";
    var systems = activeSystems();
    var queries = activeQueries();
    var key = latencyKey();
    var table = document.createElement("table");
    table.className = "heatmap";
    var thead = document.createElement("thead");
    var hr = document.createElement("tr");
    ["query", "horizon"].concat(
      systems.map(function (s) {
        return systemHeaderLabel(s);
      })
    ).forEach(function (label) {
      var th = document.createElement("th");
      th.textContent = label;
      hr.appendChild(th);
    });
    thead.appendChild(hr);
    table.appendChild(thead);
    var tbody = document.createElement("tbody");
    queries.forEach(function (q) {
      var tr = document.createElement("tr");
      var name = document.createElement("th");
      var href = sourceUrl(q.source);
      var seriesLine = q.series_matched != null ? "matched series: " + fmtInt(q.series_matched) : null;
      var title = [q.source, seriesLine].filter(Boolean).join("\n");
      if (href) {
        var a = document.createElement("a");
        a.href = href;
        a.textContent = q.name;
        a.title = title;
        name.appendChild(a);
      } else {
        name.textContent = q.name;
        if (title) name.title = title;
      }
      tr.appendChild(name);
      var hz = document.createElement("td");
      hz.textContent = q.horizon || "";
      tr.appendChild(hz);
      var best = null;
      systems.forEach(function (s) {
        var info = (q.systems || {})[entryKey(s)] || {};
        if (info.ok && info[key] != null && (best == null || info[key] < best)) best = info[key];
      });
      systems.forEach(function (s) {
        var td = document.createElement("td");
        var info = (q.systems || {})[entryKey(s)] || {};
        if (!info.ok) {
          td.className = "cell-miss";
          td.textContent = info.error ? "err" : "n/a";
          td.title = info.error || "missing";
        } else if (info[key] == null) {
          td.className = "cell-na";
          td.textContent = "n/a";
        } else {
          var rel = ratio(info[key], best);
          td.className = "cell-ok";
          td.textContent = fmtDurationS(info[key]) + " (×" + fmtNum(rel, 2) + ")";
          td.style.background = heatColor(rel);
          td.style.color = heatTextColor(rel);
          td.title = fmtNum(rel, 3) + "x vs best in this view";
        }
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    host.appendChild(table);
    $("heatmap-heading").textContent =
      state.metric === "warm"
        ? "Per-query warm latency and relative time"
        : "Per-query cold latency and relative time";
  }

  function renderBoard() {
    if (!state.dashboard) return;
    renderMeta();
    renderSummary();
    renderHeatmap();
  }

  function initFiltersFromHash(dash, hash) {
    state.horizons = {};
    (dash.horizons || []).forEach(function (h) {
      state.horizons[h] = true;
    });
    if (hash.horizons) {
      var want = hash.horizons.split(",").filter(Boolean);
      if (want.length) {
        Object.keys(state.horizons).forEach(function (h) {
          state.horizons[h] = want.indexOf(h) !== -1;
        });
      }
    }
    state.systems = {};
    (dash.systems || []).forEach(function (s) {
      state.systems[entryKey(s)] = true;
    });
    if (hash.systems) {
      var keep = hash.systems.split(",").filter(Boolean);
      if (keep.length) {
        Object.keys(state.systems).forEach(function (s) {
          state.systems[s] = keep.indexOf(s) !== -1;
        });
      }
    }
  }

  function loadSize(size) {
    var entry = catalogBySize()[size];
    if (!entry) {
      setStatus("No published board for size " + size + ".", "error");
      return;
    }
    setStatus("Loading " + size + "…");
    fetch(entry.dashboard)
      .then(function (res) {
        if (!res.ok) throw new Error("HTTP " + res.status);
        return res.json();
      })
      .then(function (dash) {
        state.size = dash.size || size;
        state.dashboard = dash;
        var hash = parseHash();
        initFiltersFromHash(dash, hash);
        writeHash();
        renderSizePills();
        renderMetricPills();
        renderHorizonPills();
        renderSystemPills();
        renderBoard();
        setStatus("");
      })
      .catch(function (err) {
        setStatus("Failed to load " + entry.dashboard + ": " + err.message, "error");
      });
  }

  function boot() {
    var stored = null;
    try {
      stored = localStorage.getItem(THEME_KEY);
    } catch (e) {}
    var hash = parseHash();
    state.theme = hash.theme === "light" || stored === "light" ? "light" : "dark";
    if (hash.metric) {
      var known = METRICS.some(function (m) {
        return m.id === hash.metric;
      });
      if (known) state.metric = hash.metric;
    }
    applyTheme();
    $("theme-toggle").addEventListener("click", function () {
      state.theme = state.theme === "light" ? "dark" : "light";
      applyTheme();
      writeHash();
    });
    fetch("sizes.json")
      .then(function (res) {
        if (!res.ok) throw new Error("HTTP " + res.status);
        return res.json();
      })
      .then(function (catalog) {
        state.catalog = catalog;
        if (!(catalog.sizes || []).length) {
          setStatus("No published size boards yet. Generate dashboard.json for a size.", "error");
          return;
        }
        var size = chooseSize(hash.size);
        renderSizePills();
        renderMetricPills();
        loadSize(size);
      })
      .catch(function (err) {
        setStatus("Failed to load sizes.json: " + err.message, "error");
      });
  }

  boot();
})();
