(function () {
  "use strict";

  var THEME_KEY = "clockbench-theme";
  var DURATION_UNITS = [
    { label: "ms", div: 1, max: 1000 },
    { label: "sec", div: 1000, max: 60 },
    { label: "min", div: 60000, max: 60 },
    { label: "hr", div: 3600000, max: Infinity },
  ];
  var state = {
    data: null,
    dataPath: "",
    metric: "cold",
    horizons: {},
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

  function selectedHorizons() {
    return Object.keys(state.horizons).filter(function (key) {
      return state.horizons[key];
    });
  }

  function writeHash() {
    var parts = [
      "data=" + encodeURIComponent(state.dataPath),
      "metric=" + encodeURIComponent(state.metric),
    ];
    var selected = selectedHorizons();
    var all = Object.keys(state.horizons);
    if (selected.length && selected.length !== all.length) {
      parts.push("horizons=" + encodeURIComponent(selected.join(",")));
    }
    if (state.theme === "light") parts.push("theme=light");
    var next = "#" + parts.join("&");
    if (location.hash !== next) history.replaceState(null, "", next);
  }

  function setStatus(message, kind) {
    var element = $("status");
    element.textContent = message || "";
    if (kind) element.setAttribute("data-kind", kind);
    else element.removeAttribute("data-kind");
  }

  function fmtNumber(value, digits) {
    if (value == null || Number.isNaN(value)) return "n/a";
    return Number(value).toFixed(digits);
  }

  function fmtInteger(value) {
    if (value == null || Number.isNaN(value)) return "n/a";
    return Math.round(value).toLocaleString("en-US");
  }

  function fmtDurationMs(value) {
    if (value == null || Number.isNaN(value)) return "n/a";
    for (var i = 0; i < DURATION_UNITS.length; i++) {
      var unit = DURATION_UNITS[i];
      var scaled = Number((value / unit.div).toFixed(2));
      if (Math.abs(scaled) < unit.max || i === DURATION_UNITS.length - 1) {
        return scaled.toFixed(2) + " " + unit.label;
      }
    }
  }

  function fmtDurationS(value) {
    return value == null ? "n/a" : fmtDurationMs(value * 1000);
  }

  function fmtRatio(value) {
    return value == null ? "n/a" : fmtNumber(value, 3) + "x";
  }

  function fmtGiB(value) {
    return value == null ? "n/a" : fmtNumber(value / Math.pow(2, 30), 1) + " GiB";
  }

  function fmtPercent(previous, current) {
    if (!previous || current == null) return "n/a";
    var value = ((current - previous) / previous) * 100;
    return (value >= 0 ? "+" : "") + fmtNumber(value, 1) + "%";
  }

  function sourceUrl(source) {
    if (!source) return null;
    var match = /(https?:\/\/[^\s)]+)/.exec(source);
    return match ? match[1] : null;
  }

  function heatColor(value) {
    if (value == null) return "transparent";
    var red = 0;
    var green = 0;
    var blue = 0;
    if (value < 1) {
      red = 232;
      green = 255;
      blue = 232;
    } else if (value <= 2) {
      green = 255;
      red = (value - 1) * 255;
    } else if (value <= 10) {
      green = ((10 - value) / 8) * 255;
      red = 255;
    } else {
      red = (1 - (value - 10) / (value - 10 + 1000)) * 255;
    }
    return "rgb(" + red + ", " + green + ", " + blue + ")";
  }

  function heatTextColor(value) {
    return value == null || value > 10 ? "#fff" : "#000";
  }

  function applyTheme() {
    document.documentElement.setAttribute("data-theme", state.theme === "light" ? "light" : "dark");
    var button = $("theme-toggle");
    button.textContent = state.theme === "light" ? "☾" : "☀";
    button.setAttribute("aria-label", state.theme === "light" ? "Use dark theme" : "Use light theme");
    button.setAttribute("aria-pressed", state.theme === "light" ? "true" : "false");
    try {
      localStorage.setItem(THEME_KEY, state.theme);
    } catch (error) {}
  }

  function pill(label, selected, onClick) {
    var button = document.createElement("button");
    button.type = "button";
    button.className = "pill";
    button.textContent = label;
    button.setAttribute("role", "radio");
    button.setAttribute("aria-checked", selected ? "true" : "false");
    button.addEventListener("click", onClick);
    return button;
  }

  function renderMetricPills() {
    var host = $("metric-pills");
    host.innerHTML = "";
    [
      { id: "cold", label: "Cold" },
      { id: "warm", label: "Warm" },
    ].forEach(function (metric) {
      host.appendChild(
        pill(metric.label, state.metric === metric.id, function () {
          state.metric = metric.id;
          writeHash();
          render();
        })
      );
    });
  }

  function renderHorizonPills() {
    var host = $("horizon-pills");
    host.innerHTML = "";
    (state.data.summary.horizons || []).forEach(function (horizon) {
      var button = pill(horizon, !!state.horizons[horizon], function () {
        state.horizons[horizon] = !state.horizons[horizon];
        if (!selectedHorizons().length) state.horizons[horizon] = true;
        writeHash();
        render();
      });
      button.removeAttribute("role");
      button.removeAttribute("aria-checked");
      button.setAttribute("aria-pressed", state.horizons[horizon] ? "true" : "false");
      host.appendChild(button);
    });
  }

  function metadataLabel(run) {
    var parts = [run.date || "unknown date", run.version || "unknown version"];
    return parts.join(" · ");
  }

  function renderMeta() {
    var data = state.data;
    $("comparison-title").textContent = data.system + " run comparison";
    $("comparison-meta").textContent = [
      "machine " + data.machine,
      "previous " + metadataLabel(data.previous),
      "current " + metadataLabel(data.current),
      "samples " + fmtInteger(data.current.total_samples),
    ].join(" · ");
  }

  function appendCell(row, text, className) {
    var cell = document.createElement("td");
    cell.textContent = text;
    if (className) cell.className = className;
    row.appendChild(cell);
    return cell;
  }

  function renderRunSummary() {
    var host = $("run-summary");
    host.innerHTML = "";
    var table = document.createElement("table");
    table.className = "comparison-summary";
    var header = document.createElement("tr");
    ["metric", "previous", "current", "delta"].forEach(function (label) {
      var cell = document.createElement("th");
      cell.textContent = label;
      header.appendChild(cell);
    });
    table.appendChild(header);
    var previous = state.data.previous;
    var current = state.data.current;
    [
      ["load time", previous.load_time_s, current.load_time_s, fmtDurationS],
      ["ingest", previous.samples_per_sec, current.samples_per_sec, function (v) { return v == null ? "n/a" : fmtInteger(v) + "/s"; }],
      ["data size", previous.data_size_bytes, current.data_size_bytes, fmtGiB],
      ["bytes/sample", previous.bytes_per_sample, current.bytes_per_sample, function (v) { return fmtNumber(v, 2); }],
    ].forEach(function (item) {
      var row = document.createElement("tr");
      var name = document.createElement("th");
      name.textContent = item[0];
      row.appendChild(name);
      appendCell(row, item[3](item[1]));
      appendCell(row, item[3](item[2]));
      appendCell(row, fmtPercent(item[1], item[2]));
      table.appendChild(row);
    });
    var coverage = document.createElement("tr");
    var coverageName = document.createElement("th");
    coverageName.textContent = "PromQL coverage";
    coverage.appendChild(coverageName);
    appendCell(coverage, previous.promql_ok + "/" + previous.promql_total);
    appendCell(coverage, current.promql_ok + "/" + current.promql_total);
    appendCell(coverage, current.promql_ok - previous.promql_ok >= 0 ? "+" + (current.promql_ok - previous.promql_ok) : String(current.promql_ok - previous.promql_ok));
    table.appendChild(coverage);
    host.appendChild(table);
  }

  function renderGeomeans() {
    var host = $("geomean-summary");
    host.innerHTML = "";
    var table = document.createElement("table");
    table.className = "comparison-summary";
    var header = document.createElement("tr");
    ["scope", "cold", "warm", "combined", "queries"].forEach(function (label) {
      var cell = document.createElement("th");
      cell.textContent = label;
      header.appendChild(cell);
    });
    table.appendChild(header);
    var scopes = [["overall", state.data.summary.overall]];
    selectedHorizons().forEach(function (horizon) {
      scopes.push([horizon, state.data.summary.by_horizon[horizon]]);
    });
    scopes.forEach(function (scope) {
      var row = document.createElement("tr");
      var name = document.createElement("th");
      name.textContent = scope[0];
      row.appendChild(name);
      ["cold_slowdown", "warm_slowdown", "combined_slowdown"].forEach(function (key) {
        var cell = appendCell(row, fmtRatio(scope[1][key]));
        cell.style.background = heatColor(scope[1][key]);
        cell.style.color = heatTextColor(scope[1][key]);
      });
      appendCell(row, String(scope[1].n_queries));
      table.appendChild(row);
    });
    host.appendChild(table);
  }

  function activeRows() {
    var horizons = selectedHorizons();
    return state.data.rows.filter(function (row) {
      return !row.horizon || horizons.indexOf(row.horizon) !== -1;
    });
  }

  function renderComparisonTable() {
    var host = $("comparison-table");
    host.innerHTML = "";
    var metric = state.metric;
    var table = document.createElement("table");
    table.className = "heatmap comparison-table";
    var header = document.createElement("tr");
    ["query", "horizon", "previous", "current", "current / previous"].forEach(function (label) {
      var cell = document.createElement("th");
      cell.textContent = label;
      header.appendChild(cell);
    });
    var thead = document.createElement("thead");
    thead.appendChild(header);
    table.appendChild(thead);
    var tbody = document.createElement("tbody");
    activeRows().forEach(function (dataRow) {
      var row = document.createElement("tr");
      var name = document.createElement("th");
      var href = sourceUrl(dataRow.source);
      if (href) {
        var link = document.createElement("a");
        link.href = href;
        link.textContent = dataRow.query;
        name.appendChild(link);
      } else {
        name.textContent = dataRow.query;
      }
      row.appendChild(name);
      appendCell(row, dataRow.horizon || "");
      var previousValue = dataRow["prev_" + metric + "_ms"];
      var currentValue = dataRow["cur_" + metric + "_ms"];
      appendCell(row, dataRow.prev_missing ? "missing" : dataRow.prev_error ? "err" : fmtDurationMs(previousValue), dataRow.prev_error ? "cell-miss" : "");
      appendCell(row, dataRow.cur_missing ? "missing" : dataRow.cur_error ? "err" : fmtDurationMs(currentValue), dataRow.cur_error ? "cell-miss" : "");
      var slowdown = dataRow[metric + "_slowdown"];
      var ratioCell = appendCell(row, fmtRatio(slowdown), slowdown == null ? "cell-na" : "cell-ok");
      ratioCell.style.background = heatColor(slowdown);
      ratioCell.style.color = heatTextColor(slowdown);
      if (dataRow.prev_error) ratioCell.title = "previous: " + dataRow.prev_error;
      if (dataRow.cur_error) ratioCell.title = "current: " + dataRow.cur_error;
      tbody.appendChild(row);
    });
    table.appendChild(tbody);
    host.appendChild(table);
    $("comparison-table-heading").textContent =
      "Per-query " + (metric === "warm" ? "warm" : "cold") + " latency";
  }

  function render() {
    if (!state.data) return;
    renderMetricPills();
    renderHorizonPills();
    renderMeta();
    renderRunSummary();
    renderGeomeans();
    renderComparisonTable();
    document.body.setAttribute("data-render-ready", "true");
  }

  function boot() {
    var hash = parseHash();
    var stored = null;
    try {
      stored = localStorage.getItem(THEME_KEY);
    } catch (error) {}
    state.theme = hash.theme === "light" || stored === "light" ? "light" : "dark";
    state.metric = hash.metric === "warm" ? "warm" : "cold";
    state.dataPath = hash.data || "";
    applyTheme();
    $("theme-toggle").addEventListener("click", function () {
      state.theme = state.theme === "light" ? "dark" : "light";
      applyTheme();
      writeHash();
    });
    if (!state.dataPath) {
      setStatus("Set the data hash parameter to a comparison JSON file.", "error");
      return;
    }
    setStatus("Loading comparison…");
    fetch(state.dataPath)
      .then(function (response) {
        if (!response.ok) throw new Error("HTTP " + response.status);
        return response.json();
      })
      .then(function (data) {
        state.data = data;
        (data.summary.horizons || []).forEach(function (horizon) {
          state.horizons[horizon] = true;
        });
        if (hash.horizons) {
          var selected = hash.horizons.split(",").filter(Boolean);
          Object.keys(state.horizons).forEach(function (horizon) {
            state.horizons[horizon] = selected.indexOf(horizon) !== -1;
          });
        }
        writeHash();
        render();
        setStatus("");
      })
      .catch(function (error) {
        setStatus("Failed to load comparison: " + error.message, "error");
      });
  }

  boot();
})();
