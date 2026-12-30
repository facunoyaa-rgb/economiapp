// Comportamientos de interfaz que no necesitan ir al servidor.
(function () {
  "use strict";

  // ------------------------------------------------------------------------
  // Panel de estado de los datos: se cierra al hacer clic fuera o con Esc
  // ------------------------------------------------------------------------
  function openPanels() {
    return document.querySelectorAll("details.status-details[open]");
  }
  document.addEventListener("click", function (ev) {
    openPanels().forEach(function (d) {
      if (!d.contains(ev.target)) d.removeAttribute("open");
    });
  });
  document.addEventListener("keydown", function (ev) {
    if (ev.key !== "Escape") return;
    openPanels().forEach(function (d) {
      d.removeAttribute("open");
      var s = d.querySelector("summary");
      if (s) s.focus();
    });
  });

  // ------------------------------------------------------------------------
  // Barra de herramientas de Plotly fuera del orden de tabulación
  // (cada gráfico agrega ~6 botones; con el teclado había que atravesar decenas)
  // ------------------------------------------------------------------------
  function untabModebars(root) {
    (root || document).querySelectorAll(".modebar-btn:not([tabindex='-1'])").forEach(function (b) {
      b.setAttribute("tabindex", "-1");
    });
  }
  new MutationObserver(function () { untabModebars(); })
    .observe(document.documentElement, { childList: true, subtree: true });

  // ------------------------------------------------------------------------
  // Exportación por gráfico: CSV con los datos y PNG con fondo claro
  // ------------------------------------------------------------------------
  var LIGHT = { bg: "#ffffff", text: "#161616", muted: "#525252", grid: "#e0e0e0", border: "#8d8d8d" };
  var COLORWAY = ["#6929c4", "#1192e8", "#005d5d", "#9f1853", "#fa4d56", "#520408", "#198038"];
  // Paleta oscura del tablero (ui/theme.py) -> equivalente legible sobre blanco
  var DARK_TO_LIGHT = {
    "#8a3ffc": "#6929c4", "#33b1ff": "#1192e8", "#007d79": "#005d5d", "#ff7eb6": "#9f1853",
    "#fa4d56": "#fa4d56", "#fff1f1": "#520408", "#6fdc8c": "#198038", "#161616": "#f4f4f4",
    "#262626": "#ffffff", "#393939": "#e0e0e0", "#6f6f6f": "#8d8d8d", "#f4f4f4": "#161616",
    "#c6c6c6": "#525252", "#4589ff": "#0f62fe", "#78a9ff": "#0f62fe", "#42be65": "#198038",
    "#ff8389": "#da1e28", "#f1c21b": "#8e6a00", "#ffffff": "#161616",
  };
  function lightColor(c) {
    if (Array.isArray(c)) return c.map(lightColor);
    // En el tema claro la figura ya viene traducida (#161616 es ahí el texto, no el fondo oscuro)
    if (document.documentElement.getAttribute("data-theme") === "light") return c;
    if (typeof c !== "string") return c;
    // rellenos con transparencia: se traduce el color base y se conserva la opacidad
    var m = /^rgba\((\d+), (\d+), (\d+), ([\d.]+)\)$/.exec(c);
    if (!m) return DARK_TO_LIGHT[c.toLowerCase()] || c;
    var base = "#" + [m[1], m[2], m[3]].map(function (n) { return Number(n).toString(16).padStart(2, "0"); }).join("");
    var to = DARK_TO_LIGHT[base];
    if (!to) return c;
    var rgb = [1, 3, 5].map(function (i) { return parseInt(to.slice(i, i + 2), 16); });
    return "rgba(" + rgb.join(", ") + ", " + m[4] + ")";
  }

  function slug(text) {
    return (text || "grafico").toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "")
      .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60) || "grafico";
  }
  function today() {
    var d = new Date();
    return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  }
  function download(blob, filename) {
    var a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  }
  function cardParts(btn) {
    var card = btn.closest(".card");
    var gd = card && card.querySelector(".js-plotly-plot");
    var title = card && card.querySelector(".card-title");
    var footer = card && card.querySelector(".card-footer");
    return {
      gd: gd,
      title: title ? title.textContent.trim() : "Gráfico",
      footer: footer ? footer.textContent.trim() : "",
    };
  }
  function toArray(v) {
    if (v == null) return [];
    return Array.prototype.slice.call(v);
  }
  function csvCell(v) {
    if (v == null || (typeof v === "number" && isNaN(v))) return "";
    // hasta 6 decimales, sin ceros de relleno
    var s = typeof v === "number" ? String(Math.round(v * 1e6) / 1e6) : String(v);
    return /[",\n;]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  }
  function cleanDate(v) {
    // "2024-01-01T00:00:00" o "2024-01-01 00:00:00" -> "2024-01-01"
    return typeof v === "string" ? v.replace(/[T ]00:00:00(\.0+)?$/, "") : v;
  }

  function exportCsv(parts) {
    var traces = (parts.gd._fullData || []).filter(function (t) { return t.visible !== false && (t.x || t.y); });
    if (!traces.length) return;
    var horizontal = traces.every(function (t) { return t.orientation === "h"; });
    var keyAxis = horizontal ? "y" : "x";
    var valAxis = horizontal ? "x" : "y";
    var keys = [], index = {}, cols = [];
    traces.forEach(function (t, ti) {
      var raw = t[valAxis];
      // Las series largas viajan en float32: se redondean a 7 dígitos significativos para no
      // exportar ruido de precisión (1545.4000244 -> 1545.4)
      var f32 = typeof Float32Array !== "undefined" && raw instanceof Float32Array;
      var ks = toArray(t[keyAxis]).map(cleanDate);
      var vs = toArray(raw).map(function (v) {
        return (f32 && typeof v === "number" && isFinite(v)) ? Number(v.toPrecision(7)) : v;
      });
      var axTitle = (parts.gd._fullLayout[valAxis + "axis"] || {}).title;
      var generic = !t.name || /^(trace|traza) \d+$/i.test(t.name);
      cols.push(generic ? ((axTitle && axTitle.text) || parts.title || ("Serie " + (ti + 1))) : t.name);
      ks.forEach(function (k, i) {
        if (!(k in index)) { index[k] = keys.length; keys.push({ k: k, vals: [] }); }
        keys[index[k]].vals[ti] = vs[i];
      });
    });
    var head = [horizontal ? "Categoría" : "Fecha"].concat(cols).map(csvCell).join(",");
    var lines = keys.map(function (row) {
      return [row.k].concat(cols.map(function (_, ti) { return row.vals[ti]; })).map(csvCell).join(",");
    });
    // BOM para que Excel reconozca los acentos
    var blob = new Blob(["﻿" + [head].concat(lines).join("\n")], { type: "text/csv;charset=utf-8" });
    download(blob, slug(parts.title) + "_" + today() + ".csv");
  }

  function lightLayout(layout, parts) {
    var L = JSON.parse(JSON.stringify(layout || {}));
    delete L.template;
    L.paper_bgcolor = LIGHT.bg;
    L.plot_bgcolor = LIGHT.bg;
    L.separators = ",.";
    L.colorway = COLORWAY;
    L.font = { family: "'IBM Plex Sans', 'Segoe UI', Roboto, Arial, sans-serif", size: 14, color: LIGHT.text };
    L.legend = Object.assign({}, L.legend || {}, {
      font: { color: LIGHT.text, size: 12 }, bgcolor: "rgba(0,0,0,0)",
      orientation: "h", yanchor: "bottom", y: 1.02, xanchor: "left", x: 0,
    });
    Object.keys(L).forEach(function (k) {
      if (!/^[xy]axis\d*$/.test(k)) return;
      var ax = L[k];
      ax.gridcolor = LIGHT.grid;
      ax.linecolor = LIGHT.border;
      ax.tickcolor = LIGHT.border;
      ax.zerolinecolor = LIGHT.border;
      ax.tickfont = Object.assign({}, ax.tickfont || {}, { color: LIGHT.muted });
      ax.automargin = true;
      if (ax.title) {
        ax.title = typeof ax.title === "string" ? { text: ax.title } : ax.title;
        ax.title.font = Object.assign({}, ax.title.font || {}, { color: LIGHT.muted });
      }
    });
    if (!L.xaxis) L.xaxis = {};
    if (!L.yaxis) L.yaxis = { gridcolor: LIGHT.grid, tickfont: { color: LIGHT.muted }, automargin: true };
    L.title = { text: "<b>" + parts.title + "</b>", x: 0.01, xanchor: "left", y: 0.97, font: { size: 16, color: LIGHT.text } };
    L.margin = { l: 60, r: 40, t: 110, b: 110 };
    // Fuente al pie, en píxeles desde el borde inferior del área de trazado (debajo de las fechas del eje)
    L.annotations = (L.annotations || []).concat([{
      text: (parts.footer ? parts.footer + " · " : "") + "Elaborado con EconomiApp",
      xref: "paper", yref: "paper", x: 0, y: 0, yshift: -62,
      xanchor: "left", yanchor: "top", showarrow: false, font: { size: 12, color: LIGHT.muted },
    }]);
    (L.shapes || []).forEach(function (s) { if (s.line) s.line.color = LIGHT.border; });
    return L;
  }

  function exportPng(parts, btn) {
    if (!window.Plotly) return;
    var data = (parts.gd.data || []).map(function (t) {
      var c = JSON.parse(JSON.stringify(t));
      if (c.line && c.line.color) c.line.color = lightColor(c.line.color);
      if (c.marker && c.marker.color) c.marker.color = lightColor(c.marker.color);
      if (c.fillcolor) c.fillcolor = lightColor(c.fillcolor);
      c.textfont = Object.assign({}, c.textfont || {}, { color: LIGHT.text });
      return c;
    });
    var label = btn.textContent;
    btn.disabled = true;
    btn.textContent = "…";
    window.Plotly.toImage({ data: data, layout: lightLayout(parts.gd.layout, parts) },
      { format: "png", width: 1400, height: 720, scale: 2 })
      .then(function (url) { return fetch(url).then(function (r) { return r.blob(); }); })
      .then(function (blob) { download(blob, slug(parts.title) + "_" + today() + ".png"); })
      .catch(function (err) { console.error("No se pudo exportar el gráfico", err); })
      .then(function () { btn.disabled = false; btn.textContent = label; });
  }

  // ------------------------------------------------------------------------
  // Catálogo de series: filtro, orden por columna y copia del ID
  // ------------------------------------------------------------------------
  function norm(t) {
    return (t || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  }
  document.addEventListener("input", function (ev) {
    // dcc.Input envuelve el <input> en un div con la clase
    if (!ev.target.closest || !ev.target.closest(".catalog-filter")) return;
    var root = ev.target.closest(".catalog");
    var terms = norm(ev.target.value).split(/\s+/).filter(Boolean);
    var rows = root.querySelectorAll("tbody tr");
    var shown = 0;
    rows.forEach(function (tr) {
      var text = norm(tr.textContent + " " + (tr.title || ""));
      var ok = terms.every(function (t) { return text.indexOf(t) !== -1; });
      tr.hidden = !ok;
      if (ok) shown++;
    });
    var count = root.querySelector(".catalog-count");
    if (count) count.textContent = terms.length ? shown + " de " + rows.length + " series" : rows.length + " series";
  });

  function sortKey(td) {
    var v = td.dataset.sort !== undefined ? td.dataset.sort : td.textContent.trim();
    var n = Number(v);
    return v !== "" && !isNaN(n) ? n : norm(v);
  }
  function sortCatalog(btn) {
    var th = btn.closest("th");
    var table = btn.closest("table");
    var col = Number(btn.dataset.col);
    var dir = btn.dataset.dir === "asc" ? "desc" : "asc";
    table.querySelectorAll(".sort-btn").forEach(function (b) {
      delete b.dataset.dir;
      b.closest("th").setAttribute("aria-sort", "none");
    });
    btn.dataset.dir = dir;
    th.setAttribute("aria-sort", dir === "asc" ? "ascending" : "descending");
    var tbody = table.tBodies[0];
    var rows = Array.prototype.slice.call(tbody.rows);
    rows.sort(function (a, b) {
      var x = sortKey(a.cells[col]), y = sortKey(b.cells[col]);
      var r = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y), "es");
      return dir === "asc" ? r : -r;
    });
    rows.forEach(function (r) { tbody.appendChild(r); });
  }
  function copyId(btn) {
    var text = btn.dataset.copy;
    var done = function () {
      var label = btn.textContent;
      btn.textContent = "Copiado";
      setTimeout(function () { btn.textContent = label; }, 1200);
    };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(done).catch(function () {});
    } else {
      var ta = document.createElement("textarea");
      ta.value = text; document.body.appendChild(ta); ta.select();
      try { document.execCommand("copy"); done(); } catch (e) { /* sin portapapeles */ }
      ta.remove();
    }
  }

  document.addEventListener("click", function (ev) {
    var t = ev.target.closest && ev.target.closest(".sort-btn, .copy-id");
    if (t && t.classList.contains("sort-btn")) { sortCatalog(t); return; }
    if (t && t.classList.contains("copy-id")) { copyId(t); return; }
    var btn = ev.target.closest && ev.target.closest(".chart-action");
    if (!btn) return;
    var parts = cardParts(btn);
    if (!parts.gd) return;
    if (btn.dataset.action === "csv") exportCsv(parts);
    if (btn.dataset.action === "png") exportPng(parts, btn);
  });
})();
