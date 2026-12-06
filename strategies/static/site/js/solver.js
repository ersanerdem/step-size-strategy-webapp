/* Solver page: examples, live formula preview, solving without reload, charts and table. */
(function () {
  "use strict";

  var configEl = document.getElementById("solver-config");
  var form = document.getElementById("solver-form");
  if (!configEl || !form) { return; }

  var config = JSON.parse(configEl.textContent);
  var textEl = document.getElementById("solver-text");
  var text = textEl ? JSON.parse(textEl.textContent) : {};
  var PAGE_SIZE = 50;

  var els = {
    solve: document.getElementById("solve-button"),
    alert: document.getElementById("form-alert"),
    presetSelect: document.getElementById("preset-select"),
    presetDescription: document.getElementById("preset-description"),
    empty: document.getElementById("results-empty"),
    results: document.getElementById("results"),
    notice: document.getElementById("result-notice"),
    lesson: document.getElementById("result-lesson"),
    exact: document.getElementById("result-exact"),
    exactTitle: document.getElementById("result-exact-title"),
    exactType: document.getElementById("result-exact-type"),
    exactFormula: document.getElementById("result-exact-formula"),
    exactMessage: document.getElementById("result-exact-message"),
    summary: document.getElementById("result-summary"),
    charts: document.getElementById("charts"),
    tableHead: document.querySelector("#result-table thead"),
    tableBody: document.querySelector("#result-table tbody"),
    tableInfo: document.getElementById("table-info"),
    prev: document.getElementById("page-prev"),
    next: document.getElementById("page-next"),
    tabCharts: document.getElementById("tab-charts"),
    compare: document.getElementById("result-compare"),
    compareNotes: document.getElementById("result-compare-notes"),
    compareNote: document.getElementById("result-compare-note"),
    compareSummary: document.getElementById("result-compare-summary"),
    tabTable: document.getElementById("tab-table"),
    python: document.getElementById("result-python"),
    pythonCode: document.getElementById("python-code"),
    colabOpen: document.getElementById("colab-open"),
    colabHint: document.getElementById("colab-hint"),
    reportButton: document.getElementById("report-button"),
    csvButton: document.getElementById("csv-button"),
    reportProblem: document.getElementById("report-problem"),
    reportParams: document.getElementById("report-params"),
    reportSteps: document.getElementById("report-steps"),
    reportStepsNote: document.getElementById("report-steps-note"),
    reportDate: document.getElementById("report-date"),
    reportUrl: document.getElementById("report-url")
  };

  var state = { rows: [], columns: [], page: 0, charts: [], tabShown: false, report: null };

  /* ------------------------------------------------------------------ helpers */

  function format(text, values) {
    return String(text || "").replace(/\{(\w+)\}/g, function (_m, key) {
      return values[key] !== undefined ? values[key] : "";
    });
  }

  function typeset(elements) {
    var mj = window.MathJax;
    if (!mj || !mj.startup || !mj.startup.promise || !mj.typesetPromise) { return; }
    mj.startup.promise.then(function () {
      if (mj.typesetClear) { mj.typesetClear(elements); }
      return mj.typesetPromise(elements);
    }).catch(function () { /* a typesetting problem must not break the page */ });
  }

  function formatNumber(value, isIndex) {
    if (value === null || value === undefined) { return "—"; }  /* the h of the last point t_N = T */
    if (typeof value !== "number") { return String(value); }
    if (isIndex) { return String(value); }
    if (value === 0) { return "0"; }
    return String(Number(value.toPrecision(8)));
  }

  function field(name) {
    return form.elements.namedItem(name);
  }

  /* ------------------------------------------------------------------ errors */

  function clearErrors() {
    Array.prototype.forEach.call(form.querySelectorAll(".is-invalid"), function (el) { el.classList.remove("is-invalid"); });
    Array.prototype.forEach.call(form.querySelectorAll("[data-error-for]"), function (el) { el.textContent = ""; });
    var group = form.querySelector("[data-error-group]");
    if (group) { group.textContent = ""; }
    els.alert.classList.add("d-none");
    els.alert.textContent = "";
  }

  function showErrors(data) {
    var first = null;
    var groupMessages = [];
    Object.keys(data.errors || {}).forEach(function (name) {
      var input = field(name);
      var message = data.errors[name].join(" ");
      if (input) {
        input.classList.add("is-invalid");
        if (!first) { first = input; }
      }
      var target = form.querySelector('[data-error-for="' + name + '"]');
      if (target) {
        target.textContent = message;
      } else {
        groupMessages.push(name + ": " + message);
      }
    });
    var group = form.querySelector("[data-error-group]");
    if (group) { group.textContent = groupMessages.join("  "); }
    if (data.non_field_errors && data.non_field_errors.length) {
      els.alert.textContent = data.non_field_errors.join(" ");
      els.alert.classList.remove("d-none");
      if (!first) { first = els.alert; }
    }
    if (first && first.focus) {
      first.focus({ preventScroll: true });
      first.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }

  function showFailure(message) {
    els.alert.textContent = message;
    els.alert.classList.remove("d-none");
  }

  /* ------------------------------------------------------------------ charts */

  /* Colour, line style, width and marker of every series come from one file (strategies/palette.json, handed
     over in the page's JSON config as config.palette); nothing is written twice. The server names the series
     of every trace (strategy, rk45, fixed_guarantee ...). Okabe-Ito colours, so they stay apart for
     colour-blind readers, and none is near the teal of the site. Line style and marker follow the series too,
     so they can be told apart without colour. */
  var PALETTE = config.palette || { series: {}, delta: {}, alert: {}, chart: {}, surface: {} };
  if (PALETTE.surface && PALETTE.surface.light) { /* the sticky first column of the tables */
    document.documentElement.style.setProperty("--sticky-bg", PALETTE.surface.light);
    document.documentElement.style.setProperty("--sticky-bg-dark", PALETTE.surface.dark);
  }
  var CHART = PALETTE.chart || {};

  function seriesStyle(name, light) {
    var style = PALETTE.series[name] || PALETTE.series.strategy || {};
    var dark = !light && document.documentElement.getAttribute("data-bs-theme") === "dark";
    return {
      color: dark ? style.dark : style.light,
      dash: style.dash || "solid", width: style.width || 3, marker: style.marker || "circle"
    };
  }

  /* light = true: the light colours whatever the theme (downloaded images go into papers). */
  function chartColors(light) {
    var dark = !light && document.documentElement.getAttribute("data-bs-theme") === "dark";
    var theme = dark ? "dark" : "light";
    var report = light ? (CHART.report || {}) : {}; /* images (report, PNG/SVG) are always light, with their own text and grid colours */
    var grid = (CHART.grid || {})[theme];
    return {
      font: report.font || (CHART.font || {})[theme],
      surface: PALETTE.surface[theme],
      grid: report.grid || grid,
      gridWidth: (CHART.grid || {}).width || 1,
      alert: PALETTE.alert[theme] /* steps whose local error is above δ_L */
    };
  }

  function seriesColor(name, light) {
    return seriesStyle(name, light).color;
  }

  var SCREEN_CHART_WIDTH = 640; /* px; assumed width of a chart on the page, to count the lines of its legend */

  /* the real width of the charts on the page (they are narrower beside the form), to count the lines of a legend */
  function screenChartWidth() {
    return (els.charts && els.charts.clientWidth) || SCREEN_CHART_WIDTH;
  }
  var MAX_MARKED_POINTS = 50; /* a series with more points than this is a thin line, without markers */

  /* the δ_L reference line: thin, dashed, in the palette's grey; it has its own entry ("δ_L") in the legend */
  function deltaStyle(light) {
    var d = PALETTE.delta || {};
    var dark = !light && document.documentElement.getAttribute("data-bs-theme") === "dark";
    return { color: dark ? d.dark : d.light, dash: d.dash || "dash", width: d.width || 2, label: d.label || "δ_L" };
  }

  function styledTraces(chart, light) {
    var c = chartColors(light);
    var drawn = (chart.traces || []).map(function (trace) {
      var copy = {};
      Object.keys(trace).forEach(function (key) {
        if (key !== "series" && key !== "flag" && key !== "thin") { copy[key] = trace[key]; }
      });
      if (trace.type === "scatter3d") {
        copy.line = { color: seriesColor(trace.series, light), width: 4 };
        return copy;
      }
      if (trace.flag === "exceed") { /* the steps above δ_L: red crosses, however many there are */
        copy.mode = "markers";
        copy.marker = { color: c.alert, size: 5, symbol: "x", line: { color: c.alert, width: 1.5 } };
        return copy;
      }
      var style = seriesStyle(trace.series, light);
      var onlyMarkers = (trace.mode || "") === "markers";
      var many = (trace.x || []).length > MAX_MARKED_POINTS;
      if (many) { copy.mode = "lines"; }
      if (trace.thin) { copy.mode = "lines"; } /* a curve without markers: a fixed step, SciPy's continuous curve */
      copy.line = { color: style.color, width: style.width, dash: style.dash };
      var lineMarker = style.marker === "x" || style.marker === "cross"; /* drawn by their stroke: it keeps the series colour */
      copy.marker = {
        color: style.color, size: CHART.marker_size || 7, symbol: style.marker,
        line: lineMarker ? { color: style.color, width: 2 } : { color: c.surface, width: 1 }
      };
      return copy;
    });
    if (chart.hline) {
      /* an empty trace that only gives the line its legend entry; first in the list, so the strategy stays last */
      var d = deltaStyle(light);
      drawn.unshift({
        type: "scatter", mode: "lines", x: [null], y: [null], name: chart.hline.label || d.label, hoverinfo: "skip",
        legendrank: 2000, line: { color: d.color, width: d.width, dash: d.dash }
      });
    }
    return drawn;
  }

  /* The legend sits under the plot, in one horizontal block that wraps onto rows; the plot keeps the full width.
     Every row needs LEGEND_ROW px more below the plot. */
  var LEGEND_ROW = 22;

  /* the traces that have an entry in the legend (the step points of a curve share the curve's; δ_L has its own) */
  function legendTraces(chart) {
    var list = (chart.traces || []).filter(function (trace) { return trace.showlegend !== false; });
    if (chart.hline) { list.push({ name: chart.hline.label }); }
    return list;
  }

  function legendRows(chart, width) {
    var rows = 1, used = 0, limit = width - 80;
    legendTraces(chart).forEach(function (trace) {
      var w = 44 + 6.3 * String(trace.name || "").length; /* marker + text + gap */
      if (used > 0 && used + w > limit) { rows += 1; used = 0; }
      used += w;
    });
    return rows;
  }

  function chartHeight(chart, base, width) {
    return legendTraces(chart).length > 1 ? base + LEGEND_ROW * (legendRows(chart, width) - 1) : base;
  }

  function chartLayout(chart, light, width) {
    var c = chartColors(light);
    var axis = function (spec) {
      return {
        title: { text: (spec && spec.title) || "" },
        type: (spec && spec.type) || "linear",
        gridcolor: c.grid, gridwidth: c.gridWidth, zerolinecolor: c.grid, zerolinewidth: c.gridWidth,
        linecolor: c.font, tickfont: { color: c.font, size: 11 }, automargin: true
      };
    };
    var layout = {
      title: { text: chart.title, font: { size: 15 } },
      paper_bgcolor: "rgba(0,0,0,0)",
      plot_bgcolor: "rgba(0,0,0,0)",
      font: { color: c.font, family: "Inter, system-ui, sans-serif" },
      margin: { l: 60, r: 20, t: 48, b: 48 },
      hovermode: "closest",
      legend: { orientation: "h", x: 0, xanchor: "left", y: 0, yref: "container", yanchor: "bottom", font: { color: c.font, size: 11 } }
    };
    if (legendTraces(chart).length > 1) {
      layout.margin.b = 64 + LEGEND_ROW * legendRows(chart, width || screenChartWidth()); /* ticks, axis title, then the legend */
    }
    if (chart.hline) {
      var d = deltaStyle(light);
      layout.shapes = [{
        type: "line", xref: "paper", x0: 0, x1: 1, yref: "y", y0: chart.hline.y, y1: chart.hline.y,
        line: { color: d.color, width: d.width, dash: d.dash }, layer: "below"
      }];
    }
    if (chart.scene) {
      layout.scene = {
        xaxis: axis(chart.scene.xaxis), yaxis: axis(chart.scene.yaxis), zaxis: axis(chart.scene.zaxis)
      };
      layout.margin = { l: 0, r: 0, t: 48, b: 0 };
    } else {
      layout.xaxis = axis(chart.xaxis);
      layout.yaxis = axis(chart.yaxis);
      if (layout.yaxis.type === "log") {
        /* Label only powers of ten (10⁻², 10⁻¹, 10⁰ …); every second one when the data span many decades. */
        var low = Infinity, high = -Infinity;
        (chart.traces || []).forEach(function (trace) {
          (trace.y || []).forEach(function (v) {
            if (typeof v === "number" && v > 0) { low = Math.min(low, v); high = Math.max(high, v); }
          });
        });
        if (chart.hline) { low = Math.min(low, chart.hline.y); high = Math.max(high, chart.hline.y); }
        var decades = isFinite(low) ? Math.log10(high) - Math.log10(low) : 0;
        layout.yaxis.dtick = decades > 8 ? 4 : decades > 4 ? 2 : 1; /* 10⁻¹⁶, 10⁻¹², 10⁻⁸, 10⁻⁴, 1 */
        if (chart.hline) {
          /* the local error / δ_L chart spans many decades: a label every 4 (1, 10⁻⁴, 10⁻⁸ …), and the range always
             holds the line at 1 (a shape does not widen the axis by itself) */
          if (decades >= 6) { layout.yaxis.dtick = 4; layout.yaxis.tick0 = 0; }
          layout.yaxis.range = [Math.floor(Math.log10(low) - 0.3), Math.ceil(Math.log10(high) + 0.3)];
        }
        layout.yaxis.exponentformat = "power";
        layout.yaxis.minor = { showgrid: false };
      }
    }
    return layout;
  }

  function saveFile(url, name) {
    var link = document.createElement("a");
    link.href = url;
    link.download = name;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
  }

  /* PNG (2x) or SVG of one chart, always light on white, at the size it has on the page. */
  function exportChart(chart, format) {
    var div = document.getElementById("chart-" + chart.id);
    var width = Math.max(div ? div.clientWidth : 0, 640);
    var height = Math.max(div ? div.clientHeight : 0, 360);
    var layout = chartLayout(chart, true);
    layout.paper_bgcolor = PALETTE.surface.light;
    layout.plot_bgcolor = PALETTE.surface.light;
    layout.width = width;
    layout.height = height;
    window.Plotly.toImage({ data: styledTraces(chart, true), layout: layout },
      { format: format, width: width, height: height, scale: format === "png" ? 2 : 1 })
      .then(function (url) { saveFile(url, config.slug + "-" + chart.id + "." + format); });
    if (window.siteCount) { window.siteCount(format, config.slug); }
  }

  function plotConfig(chart) {
    var icons = window.Plotly.Icons || {};
    return {
      responsive: true,
      displaylogo: false,
      modeBarButtonsToRemove: ["lasso2d", "select2d", "toImage"],
      modeBarButtonsToAdd: [
        { name: "png", title: text.png || "PNG", icon: icons.camera, click: function () { exportChart(chart, "png"); } },
        { name: "svg", title: text.svg || "SVG", icon: icons.disk, click: function () { exportChart(chart, "svg"); } }
      ]
    };
  }

  /* The table of steps as CSV: comma separated, decimal point, full precision. */
  function csvCell(value) {
    var text = String(value);
    return /[",\n]/.test(text) ? '"' + text.replace(/"/g, '""') + '"' : text;
  }

  function downloadCsv() {
    var head = state.columns.map(function (c) { return csvCell(c.plain); }).join(",");
    var lines = state.rows.map(function (row) { return row.map(function (v) { return v === null ? "" : String(v); }).join(","); });
    var blob = new Blob([head + "\n" + lines.join("\n") + "\n"], { type: "text/csv;charset=utf-8" });
    var url = URL.createObjectURL(blob);
    saveFile(url, config.slug + ".csv");
    window.setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
    if (window.siteCount) { window.siteCount("csv", config.slug); }
  }

  /* On the report page the charts are pictures (SVG, light on white, at print width): they scale to
     any screen, print the same in every browser and need no redrawing before printing.
     Returns a promise that settles when every picture has loaded. */
  function renderChartImages(charts) {
    state.charts = charts || [];
    els.charts.innerHTML = "";
    if (!window.Plotly) { return Promise.resolve(); }
    return Promise.all(state.charts.map(function (chart) {
      var block = document.createElement("div");
      block.className = "chart-block";
      var img = document.createElement("img");
      img.className = "chart-image";
      img.alt = chart.title || "";
      img.width = PRINT_CHART_WIDTH;
      img.height = PRINT_CHART_HEIGHT;
      block.appendChild(img);
      appendNote(block, chart);
      els.charts.appendChild(block);
      var height = reportChartHeight();
      img.height = height;
      var layout = chartLayout(chart, true, PRINT_CHART_WIDTH);
      layout.paper_bgcolor = PALETTE.surface.light;
      layout.plot_bgcolor = PALETTE.surface.light;
      layout.width = PRINT_CHART_WIDTH;
      layout.height = height;
      return window.Plotly.toImage({ data: styledTraces(chart, true), layout: layout },
        { format: "svg", width: PRINT_CHART_WIDTH, height: height })
        .then(function (url) {
          return new Promise(function (resolve) {
            img.onload = resolve;
            img.onerror = resolve;
            img.src = url;
          });
        })
        .catch(function () { /* a chart that cannot be drawn must not block printing */ });
    }));
  }

  /* A sentence under a chart (what the global error does not say; why there is no exact solution). */
  function appendNote(block, chart) {
    if (!chart.note) { return; }
    var note = document.createElement("p");
    note.className = "chart-note";
    note.textContent = chart.note;
    block.appendChild(note);
  }

  function renderCharts(charts) {
    if (config.reportView) {
      state.chartsReady = renderChartImages(charts);
      return;
    }
    state.charts = charts || [];
    if (window.Plotly) {
      Array.prototype.forEach.call(els.charts.querySelectorAll(".chart"), function (div) { window.Plotly.purge(div); });
    }
    els.charts.innerHTML = "";
    if (!window.Plotly) {
      els.charts.innerHTML = '<p class="text-body-secondary small">Plotly could not be loaded.</p>';
      return;
    }
    state.charts.forEach(function (chart) {
      var block = document.createElement("div");
      block.className = "chart-block";
      var div = document.createElement("div");
      div.className = "chart";
      div.id = "chart-" + chart.id;
      if (chartHeight(chart, 360, screenChartWidth()) > 360) { div.style.height = chartHeight(chart, 360, screenChartWidth()) + "px"; }
      block.appendChild(div);
      appendNote(block, chart);
      els.charts.appendChild(block);
      window.Plotly.newPlot(div, styledTraces(chart), chartLayout(chart), plotConfig(chart));
    });
  }

  function restyleCharts() {
    if (!window.Plotly) { return; }
    state.charts.forEach(function (chart) {
      var div = document.getElementById("chart-" + chart.id);
      if (div) { window.Plotly.react(div, styledTraces(chart), chartLayout(chart), plotConfig(chart)); }
    });
  }

  function resizeCharts() {
    if (!window.Plotly) { return; }
    Array.prototype.forEach.call(els.charts.querySelectorAll(".chart"), function (div) { window.Plotly.Plots.resize(div); });
  }

  /* ------------------------------------------------------------------ table */

  /* What a component stands for in a ready-made example (prey, velocity, ...), under its name. */
  function addColumnNote(th, column) {
    if (!column.note) { return; }
    var note = document.createElement("span");
    note.className = "col-note";
    note.textContent = column.note;
    th.appendChild(document.createElement("br"));
    th.appendChild(note);
  }

  function renderTableHead() {
    var tr = document.createElement("tr");
    state.columns.forEach(function (column) {
      var th = document.createElement("th");
      th.scope = "col";
      th.textContent = "\\(" + column.latex + "\\)";
      addColumnNote(th, column);
      tr.appendChild(th);
    });
    els.tableHead.innerHTML = "";
    els.tableHead.appendChild(tr);
    typeset([els.tableHead]);
  }

  function renderTablePage() {
    var pages = Math.max(1, Math.ceil(state.rows.length / PAGE_SIZE));
    state.page = Math.min(Math.max(state.page, 0), pages - 1);
    var start = state.page * PAGE_SIZE;
    var fragment = document.createDocumentFragment();
    state.rows.slice(start, start + PAGE_SIZE).forEach(function (row) {
      var tr = document.createElement("tr");
      row.forEach(function (value, index) {
        var td = document.createElement("td");
        var column = state.columns[index] || {};
        td.textContent = column.sci && typeof value === "number" ? value.toExponential(3) : formatNumber(value, index === 0);
        tr.appendChild(td);
      });
      fragment.appendChild(tr);
    });
    els.tableBody.innerHTML = "";
    els.tableBody.appendChild(fragment);
    els.tableInfo.textContent = format(text.pageInfo, { page: state.page + 1, pages: pages, rows: Math.max(state.rows.length - 1, 0), points: state.rows.length });
    els.prev.disabled = state.page === 0;
    els.next.disabled = state.page >= pages - 1;
  }

  /* ------------------------------------------------------------------ result */

  function renderSummary(items) {
    els.summary.innerHTML = "";
    (items || []).forEach(function (item) {
      var box = document.createElement("div");
      box.className = "summary-item";
      var label = document.createElement("div");
      label.className = "label";
      label.textContent = item.label;
      var value = document.createElement("div");
      value.className = "value";
      value.textContent = item.value;
      box.appendChild(label);
      box.appendChild(value);
      els.summary.appendChild(box);
    });
  }

  /* The exact-solution box: the type of the equation and the formula, or why there is none. */
  function renderExact(box) {
    if (!els.exact) { return; }
    els.exact.classList.toggle("d-none", !box);
    if (!box) { return; }
    els.exactTitle.textContent = box.title;
    var typeText = [box.type, box.label].filter(Boolean).join(" · ");
    els.exactType.textContent = typeText;
    els.exactType.classList.toggle("d-none", !typeText);
    els.exactFormula.textContent = box.latex ? "\\[ " + box.latex + " \\]" : "";
    els.exactFormula.classList.toggle("d-none", !box.latex);
    els.exactMessage.textContent = box.message || "";
    els.exactMessage.classList.toggle("d-none", !box.message);
    if (box.latex) { typeset([els.exactFormula]); }
  }

  function showTab(name) {
    var trigger = name === "table" ? els.tabTable : els.tabCharts;
    if (trigger && window.bootstrap && window.bootstrap.Tab) {
      window.bootstrap.Tab.getOrCreateInstance(trigger).show();
    }
  }

  function renderResult(result) {
    els.empty.classList.add("d-none");
    els.empty.classList.remove("d-flex");
    els.results.classList.remove("d-none");

    var lesson = result.lesson || [];
    els.lesson.textContent = lesson.join(" ");
    els.lesson.classList.toggle("d-none", lesson.length === 0);
    /* the lesson already carries the reason for an early stop: the notice stays for a result without one */
    if (result.notice && lesson.length === 0) {
      els.notice.textContent = result.notice;
      els.notice.classList.remove("d-none");
    } else {
      els.notice.classList.add("d-none");
    }
    renderSummary(result.summary);
    renderExact(result.exact_box);

    state.columns = result.columns || [];
    state.rows = result.rows || [];
    state.page = 0;
    renderTableHead();
    renderTablePage();

    if (!state.tabShown) {
      showTab(config.defaultTab);
      state.tabShown = true;
    }
    renderCharts(result.charts);
    renderComparison(result.comparison);
    renderPython(result.python, result.colab);
    renderReport(result.report);
    renderExample(result.example);
  }

  function renderComparison(table) {
    if (!els.compare) { return; }
    if (!table) {
      els.compare.classList.add("d-none");
      return;
    }
    var head = els.compare.querySelector("thead");
    var body = els.compare.querySelector("tbody");
    head.innerHTML = "";
    body.innerHTML = "";
    var tr = document.createElement("tr");
    table.columns.forEach(function (label, index) {
      var th = document.createElement("th");
      th.scope = "col";
      th.textContent = label;
      if (index > 0) { th.className = "text-end"; }
      tr.appendChild(th);
    });
    head.appendChild(tr);
    var highlighted = (table.highlight || []).map(function (pair) { return pair[0] + ":" + pair[1]; });
    table.rows.forEach(function (row, rowIndex) {
      var series = (table.series || [])[rowIndex];
      var line = document.createElement("tr");
      row.forEach(function (value, index) {
        var cell = document.createElement(index === 0 ? "th" : "td");
        if (index === 0) {
          cell.scope = "row";
          var swatch = document.createElement("span");
          swatch.className = "series-swatch";
          swatch.setAttribute("data-series", series || "strategy");
          swatch.style.backgroundColor = seriesColor(series);
          cell.appendChild(swatch);
          cell.appendChild(document.createTextNode(value));
        } else {
          cell.className = "text-end";
          cell.textContent = value;
          if (highlighted.indexOf(rowIndex + ":" + index) >= 0) { /* stressed: bold, red when above zero */
            cell.classList.add("compare-stress");
            if (Number(value) > 0) { cell.classList.add("compare-stress-alert"); }
          }
        }
        line.appendChild(cell);
      });
      body.appendChild(line);
    });
    if (els.compareSummary) {
      els.compareSummary.textContent = table.summary || "";
      els.compareSummary.classList.toggle("d-none", !table.summary);
    }
    if (els.compareNote) { els.compareNote.textContent = table.note || ""; }
    var notes = table.notes || [];
    els.compareNotes.textContent = notes.join(" ");
    els.compareNotes.classList.toggle("d-none", notes.length === 0);
    els.compare.classList.toggle("has-final", table.columns.length > 6); /* the extra column: method names may wrap in the report */
    els.compare.classList.remove("d-none");
    syncMethodBoxes(table.methods);
  }

  /* "Methods to compare" shows what the table really contains: a method that has a row is ticked, one that has none
     (not chosen, or left out because it needed too many steps) is not. "My own h" can only be ticked with a step. */
  function syncMethodBoxes(methods) {
    if (!methods || config.reportView) { return; }
    ["m_g", "m_s", "m_u", "m_r", "m_d"].forEach(function (name) {
      var box = field(name);
      if (!box) { return; }
      box.checked = methods.indexOf(name) >= 0;
    });
    var hu = field("hu"), own = field("m_u");
    if (hu && own) { own.disabled = hu.value.trim() === ""; }
  }

  function recolorSwatches() {
    if (!els.compare) { return; }
    Array.prototype.forEach.call(els.compare.querySelectorAll(".series-swatch"), function (swatch) {
      swatch.style.backgroundColor = seriesColor(swatch.getAttribute("data-series"));
    });
  }

  /* ------------------------------------------------------------------ printed report */

  /* first and last steps in the printed table: 6 + 6 for one equation (two pages), 8 + 8 for a system */
  var REPORT_STEPS = config.family === "scalar" ? 6 : 8;
  var PRINT_CHART_WIDTH = 680;  /* px; fits A4 and Letter with the default margins */
  var PRINT_CHART_HEIGHT = 215;
  /* every chart of the report has the height of the tallest one (the legend rows differ), so they look alike */
  function reportChartHeight() {
    return Math.max.apply(null, [PRINT_CHART_HEIGHT].concat(state.charts.map(function (chart) {
      return chartHeight(chart, PRINT_CHART_HEIGHT, PRINT_CHART_WIDTH);
    })));
  }
  var printState = null;

  function renderReport(report) {
    state.report = report || null;
    if (els.reportButton) { els.reportButton.classList.toggle("d-none", !report); }
    if (els.csvButton) { els.csvButton.classList.toggle("d-none", !state.rows.length); }
    if (!report || !els.reportProblem) { return; }
    /* the equation and its conditions are two displays: a phone's screen holds neither the two together nor (for
       a system) the matrices; each one scrolls inside its own box instead of widening the page */
    els.reportProblem.textContent = "\\[" + report.problem + "\\]" + (report.conditions ? "\\[" + report.conditions + "\\]" : "");
    els.reportParams.textContent = report.params.map(function (p) {
      return "\\(" + p[0] + " = " + p[1] + "\\)";
    }).join(",  ");
    renderParamTable(report.param_table || []);
    renderFirstStep(report.first_step);
    var reading = document.getElementById("report-interpretation");
    if (reading) {
      reading.textContent = report.interpretation || "";
      reading.classList.toggle("d-none", !report.interpretation);
    }
    typeset([els.reportProblem, els.reportParams, document.getElementById("report-param-table"),
             document.getElementById("report-first-step")]);
    renderReportSteps();
  }

  /* The parameter table of the report: Symbol | Value | Meaning | In this model (the last column only for a ready-made example). */
  function renderParamTable(rows) {
    var table = document.getElementById("report-param-table");
    if (!table) { return; }
    var withModel = rows.some(function (row) { return row.model; });
    table.classList.toggle("no-model-col", !withModel);
    var body = table.querySelector("tbody");
    body.textContent = "";
    rows.forEach(function (row) {
      var tr = document.createElement("tr");
      [["\\(" + row.symbol + "\\)", false], ["\\(" + row.value + "\\)", false], [row.meaning, true], [row.model, true]].forEach(function (cell, i) {
        var td = document.createElement("td");
        td.textContent = cell[0];
        if (i === 3) { td.className = "report-model-col"; }
        tr.appendChild(td);
      });
      body.appendChild(tr);
    });
  }

  /* The "First step" box: the formula with the numbers of this run. */
  function renderFirstStep(box) {
    var holder = document.getElementById("report-first-step");
    if (!holder) { return; }
    holder.classList.toggle("d-none", !box);
    if (!box) { return; }
    document.getElementById("report-first-step-title").textContent = box.title;
    document.getElementById("report-first-step-body").textContent = box.lines.map(function (line) {
      return "\\[" + line + "\\]";
    }).join("");
  }

  function firstSentence(text) {
    var m = /^.*?[.!?](?=\s|$)/.exec(text || "");
    return m ? m[0] : (text || "");
  }

  /* The ready-made example the result belongs to (only when its values were not changed): the "Model" section of
     the report, and its title and one-sentence story in the band at the top. */
  function renderExample(example) {
    var box = document.getElementById("report-example");
    if (!box) { return; }
    box.classList.toggle("d-none", !example);
    var line = document.getElementById("report-story-line");
    if (line) {
      line.classList.toggle("d-none", !example);
      line.textContent = example ? example.title : "";  /* the story is in the Model section: not said twice */
    }
    document.getElementById("report-example-title").textContent = example ? example.title : "";
    document.getElementById("report-example-story").textContent = example ? example.story : "";
    document.getElementById("report-example-ic").textContent = example ? example.ic_meaning : "";
    var table = document.getElementById("report-variables");
    if (table) {
      var body = table.querySelector("tbody");
      body.textContent = "";
      (example ? example.variables : []).forEach(function (v) {
        var tr = document.createElement("tr");
        [v.symbol, v.meaning, v.unit].forEach(function (text, i) {
          var td = document.createElement("td");
          /* a symbol like "T_a = 20" is typeset (T with a subscript a), not shown with its underscore */
          td.textContent = i === 0 && /_/.test(text) ? "\\(" + text.replace(/_(\w)/g, "_{$1}") + "\\)" : text;
          tr.appendChild(td);
        });
        body.appendChild(tr);
      });
      table.classList.toggle("d-none", !example);
      if (example) { typeset([table]); }
    }
  }

  function renderReportSteps() {
    var table = els.reportSteps;
    var head = table.querySelector("thead");
    var body = table.querySelector("tbody");
    head.innerHTML = "";
    body.innerHTML = "";
    var tr = document.createElement("tr");
    state.columns.forEach(function (column) {
      var th = document.createElement("th");
      th.textContent = "\\(" + column.latex + "\\)";
      addColumnNote(th, column);
      tr.appendChild(th);
    });
    head.appendChild(tr);
    table.classList.toggle("cols-many", state.columns.length > 8); /* a wide table gets a smaller font, no column is dropped */
    table.classList.toggle("cols-very-many", state.columns.length > 11);
    var rows = state.rows;
    var cut = rows.length > 2 * REPORT_STEPS;
    var shown = cut ? rows.slice(0, REPORT_STEPS).concat([null], rows.slice(-REPORT_STEPS)) : rows;
    shown.forEach(function (row) {
      var line = document.createElement("tr");
      if (row === null) {
        var gap = document.createElement("td");
        gap.colSpan = state.columns.length;
        gap.className = "text-center";
        gap.textContent = "⋮";
        line.appendChild(gap);
      } else {
        row.forEach(function (value, index) {
          var td = document.createElement("td");
          td.textContent = (state.columns[index] || {}).sci && typeof value === "number"
            ? value.toExponential(3) : formatNumber(value, index === 0);
          line.appendChild(td);
        });
      }
      body.appendChild(line);
    });
    els.reportStepsNote.textContent = cut
      ? format(text.reportSteps, { first: REPORT_STEPS, last: REPORT_STEPS, rows: rows.length - 1, points: rows.length })
      : format(text.reportAll, { rows: Math.max(rows.length - 1, 0), points: rows.length });
    typeset([head]);
  }

  /* Before printing: light theme, charts at page width, the code box open, date and address
     filled in. Also runs for Ctrl+P (beforeprint); undone after printing. */
  function preparePrint() {
    if (printState || !state.report) { return; }
    printState = {
      theme: document.documentElement.getAttribute("data-bs-theme"),
      pythonOpen: els.python ? els.python.open : false
    };
    var lang = document.documentElement.lang || undefined;
    setReportDate(lang);
    els.reportUrl.textContent = window.location.href.split("#")[0];
    if (els.python) { els.python.open = true; }
    if (printState.theme === "dark") {
      document.documentElement.setAttribute("data-bs-theme", "light");
      restyleCharts();
      recolorSwatches();
    }
    if (window.Plotly) {
      Array.prototype.forEach.call(els.charts.querySelectorAll(".chart"), function (div, index) {
        window.Plotly.relayout(div, { width: PRINT_CHART_WIDTH,
          height: reportChartHeight() });
      });
    }
  }

  function restoreAfterPrint() {
    if (!printState) { return; }
    var saved = printState;
    printState = null;
    if (els.python) { els.python.open = saved.pythonOpen; }
    if (saved.theme === "dark") {
      document.documentElement.setAttribute("data-bs-theme", "dark");
      restyleCharts();
      recolorSwatches();
    }
    if (window.Plotly) {
      Array.prototype.forEach.call(els.charts.querySelectorAll(".chart"), function (div) {
        window.Plotly.relayout(div, { width: null, height: null, autosize: true });
      });
    }
  }

  if (els.csvButton) { els.csvButton.addEventListener("click", downloadCsv); }
  /* The report opens as a page of its own in the same tab (?view=report&<inputs>): no pop-up, and
     printing waits until everything is drawn. This works in Android Chrome and iOS Safari too. */
  function reportQuery(data) {
    var params = new URLSearchParams();
    data.forEach(function (value, key) {
      if (key !== "csrfmiddlewaretoken" && key !== "action" && typeof value === "string") { params.append(key, value); }
    });
    params.set("view", "report");
    return params.toString();
  }

  /* The address shows the inputs of the result on the page (same as the report's, without view=report): a reload,
     a shared link and the back button from the report bring back the form and the result as they were. */
  function keepAddress(data) {
    if (!window.history || !window.history.replaceState) { return; }
    var params = new URLSearchParams(reportQuery(data));
    params.delete("view");
    try { window.history.replaceState(null, "", window.location.pathname + "?" + params.toString()); } catch (e) { /* e.g. a sandboxed frame */ }
  }

  if (els.reportButton) {
    els.reportButton.addEventListener("click", function () {
      /* the inputs of the shown result, not what has been typed since */
      window.location.href = window.location.pathname + "?" + (state.query || reportQuery(new FormData(form)));
    });
  }
  window.addEventListener("beforeprint", preparePrint);
  window.addEventListener("afterprint", restoreAfterPrint);

  /* Apps' built-in browsers (Instagram, Facebook, LinkedIn, WhatsApp, …) usually cannot print or
     save a PDF: there the page asks to be opened in the real browser instead. */
  var IN_APP_BROWSER = /FBAN|FBAV|FB_IAB|FBIOS|Instagram|LinkedInApp|WhatsApp|Snapchat|TikTok|musical_ly|BytedanceWebview|MicroMessenger|Line\/|Twitter|; wv\)/i;

  function isInAppBrowser() {
    return IN_APP_BROWSER.test(navigator.userAgent || "");
  }

  /* MathJax is loaded with defer, so it may not exist yet when this script runs. */
  function mathReady(elements) {
    return new Promise(function (resolve) {
      var waited = 0;
      (function check() {
        var mj = window.MathJax;
        if (mj && mj.startup && mj.startup.promise && mj.typesetPromise) {
          mj.startup.promise
            .then(function () { return mj.typesetPromise(elements); })
            .then(resolve, resolve);
        } else if (waited > 15000) {
          resolve(); /* MathJax could not be loaded: print without it rather than never */
        } else {
          waited += 100;
          window.setTimeout(check, 100);
        }
      })();
    });
  }

  function nextFrame() {
    return new Promise(function (resolve) {
      window.requestAnimationFrame(function () { window.requestAnimationFrame(resolve); });
    });
  }

  /* Large systems give formulas wider than the paper (a 4×4 matrix with φ and X is about 1000 px):
     shrink each displayed formula to the printable width so nothing is cut off in the PDF. */
  function fitWideMath() {
    Array.prototype.forEach.call(els.results.querySelectorAll('mjx-container[display="true"]'), function (box) {
      var math = box.firstElementChild;
      if (!math) { return; }
      /* MathJax sets its own scale (e.g. 123.5%) on the container: shrink relative to that */
      if (!box.hasAttribute("data-base-size")) { box.setAttribute("data-base-size", parseFloat(box.style.fontSize) || 100); }
      var base = parseFloat(box.getAttribute("data-base-size"));
      box.style.fontSize = base + "%";
      var width = math.getBoundingClientRect().width;
      if (width > PRINT_CHART_WIDTH) {
        box.style.fontSize = Math.max(base * 0.5, Math.floor(base * PRINT_CHART_WIDTH / width)) + "%";
      }
    });
  }

  function setupReportView() {
    var printButton = document.getElementById("report-print");
    var back = document.getElementById("report-back");
    var root = document.documentElement;
    var ready = false;

    var lang = root.lang || undefined;
    setReportDate(lang);
    els.reportUrl.textContent = window.location.href.split("#")[0];
    if (els.python) { els.python.open = true; }

    if (back) {
      back.addEventListener("click", function (event) {
        /* came from the solver page: go back to it with its result still there */
        var from = document.referrer ? document.referrer.split("?")[0].split("#")[0] : "";
        if (from === window.location.origin + window.location.pathname && window.history.length > 1) {
          event.preventDefault();
          window.history.back();
        }
      });
    }

    if (isInAppBrowser()) {
      document.getElementById("report-inapp").classList.remove("d-none");
      document.getElementById("report-hint").classList.add("d-none");
      if (printButton) { printButton.classList.add("d-none"); }
    }
    if (!printButton) { return; }

    printButton.addEventListener("click", function () {
      if (ready) { window.print(); } /* called straight from the tap: mobile browsers require that */
    });

    var fonts = document.fonts && document.fonts.ready ? document.fonts.ready : Promise.resolve();
    Promise.all([state.chartsReady || Promise.resolve(), mathReady([els.results]), fonts])
      .then(fitWideMath)
      .then(nextFrame)
      .then(function () {
        ready = true;
        printButton.disabled = false;
        var spinner = printButton.querySelector(".spinner-border");
        var icon = printButton.querySelector(".bi");
        var label = printButton.querySelector(".report-print-label");
        if (spinner) { spinner.classList.add("d-none"); }
        if (icon) { icon.classList.remove("d-none"); }
        if (label) { label.textContent = printButton.getAttribute("data-ready"); }
        document.body.setAttribute("data-report-ready", "1");
      });
  }

  /* ------------------------------------------------------------------ Python code */

  /* The date of the report, at its top and in the footer of the printed page. */
  function setReportDate(lang) {
    var when = new Date().toLocaleString(lang, { dateStyle: "long", timeStyle: "short" });
    els.reportDate.textContent = when;
    var foot = document.getElementById("report-date-foot");
    if (foot) { foot.textContent = when; }
  }

  var pythonSource = "";

  /* colabUrl: the example's cell in the examples notebook, or empty for the visitor's own problem
     (then the button copies the code and opens the empty notebook). */
  function renderPython(code, colabUrl) {
    if (!els.python) { return; }
    pythonSource = code || "";
    els.pythonCode.innerHTML = highlightPython(code || "");
    els.python.classList.toggle("d-none", !code);
    if (els.colabOpen) {
      els.colabOpen.href = colabUrl || config.colabBlank;
      els.colabOpen.setAttribute("data-mode", colabUrl ? "example" : "own");
      els.colabHint.textContent = colabUrl ? text.colabExample : text.colabOwn;
      els.colabHint.classList.remove("text-success");
    }
  }

  if (els.colabOpen) {
    els.colabOpen.addEventListener("click", function (event) {
      if (window.siteCount) { window.siteCount("colab", config.slug); }
      if (els.colabOpen.getAttribute("data-mode") !== "own" || !window.siteCopy) { return; }
      /* own problem: copy first (the click still counts as the user's gesture), then open the notebook */
      event.preventDefault();
      var url = els.colabOpen.href;
      window.siteCopy(pythonSource).then(function () {
        els.colabHint.textContent = text.colabCopied;
        els.colabHint.classList.add("text-success");
      }).catch(function () { /* the code stays in the box: copy it by hand */ });
      window.open(url, "_blank", "noopener");
    });
  }

  /* Small Python highlighter for the generated code (comments, strings, numbers, keywords,
     calls). The copy button reads textContent, so the spans never reach the clipboard. */
  var PY_TOKENS = /(#[^\n]*)|("[^"\n]*"|'[^'\n]*')|(\b\d+(?:\.\d*)?(?:e[+-]?\d+)?\b)|\b(import|from|as|def|return|for|in|if|else|None|True|False|lambda)\b|\b(print|len|range)\b|\b([A-Za-z_]\w*)(?=\()/g;

  function escapeHtml(text) {
    return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  }

  function highlightPython(code) {
    var kinds = ["", "py-comment", "py-string", "py-number", "py-keyword", "py-builtin", "py-call"];
    var html = "";
    var last = 0;
    code.replace(PY_TOKENS, function (match) {
      var offset = arguments[arguments.length - 2];
      var kind = 1;
      while (kind < kinds.length && arguments[kind] === undefined) { kind += 1; }
      html += escapeHtml(code.slice(last, offset));
      html += '<span class="' + kinds[kind] + '">' + escapeHtml(match) + "</span>";
      last = offset + match.length;
      return match;
    });
    return html + escapeHtml(code.slice(last));
  }

  /* ------------------------------------------------------------------ solving */

  function setBusy(busy) {
    if (!els.solve) { return; }
    els.solve.disabled = busy;
    var spinner = els.solve.querySelector(".spinner-border");
    var icon = els.solve.querySelector(".bi");
    if (spinner) { spinner.classList.toggle("d-none", !busy); }
    if (icon) { icon.classList.toggle("d-none", busy); }
  }

  function solve() {
    clearErrors();
    setBusy(true);
    var data = new FormData(form);
    data.set("action", "run");
    fetch(window.location.pathname, {
      method: "POST",
      body: data,
      credentials: "same-origin",
      headers: { "X-Requested-With": "XMLHttpRequest" }
    }).then(function (response) {
      if (!response.ok) { throw new Error("status " + response.status); }
      return response.json();
    }).then(function (payload) {
      if (payload.ok) {
        state.query = reportQuery(data);
        keepAddress(data);
        renderResult(payload);
        if (window.matchMedia("(max-width: 1199.98px)").matches) {
          els.results.scrollIntoView({ behavior: "smooth", block: "start" });
        }
      } else {
        showErrors(payload);
      }
    }).catch(function (error) {
      showFailure(error && error.message && error.message.indexOf("status") === 0 ? text.server : text.network);
    }).then(function () {
      setBusy(false);
    });
  }

  form.addEventListener("submit", function (event) {
    var submitter = event.submitter;
    if (submitter && (submitter.value === "download" || submitter.value === "notebook")) { return; } /* normal POST -> file download */
    if (!window.fetch || !window.FormData) { return; }
    event.preventDefault();
    solve();
  });

  /* ------------------------------------------------------------------ live preview */

  var previewTimers = {};
  var previewSerial = {};

  function updatePreview(name) {
    var input = field(name);
    var box = form.querySelector('[data-preview-for="' + name + '"]');
    if (!input || !box) { return; }
    var value = input.value.trim();
    var serial = (previewSerial[name] || 0) + 1;
    previewSerial[name] = serial;
    if (!value) {
      box.textContent = "";
      box.classList.remove("is-error");
      return;
    }
    var url = config.previewUrl + "?problem=" + encodeURIComponent(config.slug) +
      "&field=" + encodeURIComponent(name) + "&expr=" + encodeURIComponent(value);
    fetch(url, { credentials: "same-origin" }).then(function (response) {
      return response.json();
    }).then(function (data) {
      if (previewSerial[name] !== serial) { return; } /* an older answer arrived late */
      if (data.ok) {
        box.classList.remove("is-error");
        box.textContent = data.latex ? "\\(" + (config.expressions[name] || "") + " " + data.latex + "\\)" : "";
        typeset([box]);
      } else {
        box.classList.add("is-error");
        box.textContent = data.error || "";
      }
    }).catch(function () { /* the preview is optional */ });
  }

  Object.keys(config.expressions || {}).forEach(function (name) {
    var input = field(name);
    if (!input) { return; }
    input.addEventListener("input", function () {
      window.clearTimeout(previewTimers[name]);
      previewTimers[name] = window.setTimeout(function () { updatePreview(name); }, 350);
    });
    if (input.value.trim()) { updatePreview(name); }
  });

  /* ------------------------------------------------------------------ comparison options */

  /* The choice of the methods shows with the comparison box; "my own h" can be ticked once a step is
     entered (entering one ticks it, emptying the field unticks it). */
  (function () {
    var master = field("cmp"), box = document.getElementById("compare-options");
    var hu = field("hu"), own = field("m_u");
    if (master && box) {
      master.addEventListener("change", function () { box.classList.toggle("d-none", !master.checked); });
    }
    if (hu && own) {
      hu.addEventListener("input", function () {
        var has = hu.value.trim() !== "";
        if (has && own.disabled) { own.checked = true; }
        own.disabled = !has;
        if (!has) { own.checked = false; }
      });
    }
  })();

  /* ------------------------------------------------------------------ examples */

  /* The card under the example list: the model's story and its variables, briefly. */
  function showPresetCard(preset) {
    var card = els.presetDescription;
    card.textContent = "";
    var story = document.createElement("p");
    story.className = "mb-1";
    story.textContent = preset.story || preset.description;
    card.appendChild(story);
    if (preset.variables && preset.variables.length) {
      var list = document.createElement("p");
      list.className = "mb-1";
      list.textContent = preset.variables.map(function (v) {
        return v.symbol + ": " + v.meaning + (v.unit && v.unit !== config.noneLabel ? " (" + v.unit + ")" : "");
      }).join(" · ");
      card.appendChild(list);
    }
    if (preset.ic_meaning) {
      var ic = document.createElement("p");
      ic.className = "mb-0";
      ic.textContent = preset.ic_meaning;
      card.appendChild(ic);
    }
  }

  if (els.presetSelect) {
    els.presetSelect.addEventListener("change", function () {
      var preset = (config.presets || []).filter(function (p) { return p.id === els.presetSelect.value; })[0];
      if (!preset) {
        els.presetDescription.textContent = "";
        return;
      }
      showPresetCard(preset);
      Object.keys(preset.values).forEach(function (name) {
        var input = field(name);
        if (input) { input.value = preset.values[name]; }
      });
      var own = field("hu"); /* a ready-made example has no step of the user's own */
      if (own && own.value) { own.value = ""; own.dispatchEvent(new Event("input")); }
      Object.keys(config.expressions || {}).forEach(updatePreview);
      solve();
    });
  }

  /* ------------------------------------------------------------------ misc */

  if (els.prev) { els.prev.addEventListener("click", function () { state.page -= 1; renderTablePage(); }); }
  if (els.next) { els.next.addEventListener("click", function () { state.page += 1; renderTablePage(); }); }
  if (els.tabCharts) { els.tabCharts.addEventListener("shown.bs.tab", resizeCharts); }
  document.addEventListener("themechange", restyleCharts);
  document.addEventListener("themechange", recolorSwatches);

  if (config.result) {
    /* the report is always light (colours of the comparison swatches are taken while rendering) */
    if (config.reportView) { document.documentElement.setAttribute("data-bs-theme", "light"); }
    renderResult(config.result);
    if (config.reportView) { setupReportView(); }
  } else if (config.initialPreset && els.presetSelect) {
    /* Opened from an example card (?example=...): load that example and solve it. */
    els.presetSelect.value = config.initialPreset;
    els.presetSelect.dispatchEvent(new Event("change"));
  }
})();
