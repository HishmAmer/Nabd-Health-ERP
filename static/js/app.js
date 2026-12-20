/* Nabd UI glue: theme, sidebar, command palette, confirm modal, toasts, HTMX defaults. */
(function () {
  const root = document.documentElement;

  window.nabd = {
    toggleTheme() {
      const dark = !root.classList.contains("dark");
      root.classList.toggle("dark", dark);
      localStorage.setItem("nabd-theme", dark ? "dark" : "light");
      document.dispatchEvent(new CustomEvent("nabd:theme", { detail: { dark } }));
    },
    isDark: () => root.classList.contains("dark"),
    cssColor(name, alpha) {
      const v = getComputedStyle(root).getPropertyValue(`--c-${name}`).trim().split(/\s+/).join(",");
      return alpha === undefined ? `rgb(${v})` : `rgba(${v},${alpha})`;
    },
    toast(message, level) {
      window.dispatchEvent(new CustomEvent("toast", { detail: { message, level: level || "success" } }));
    },
  };

  document.addEventListener("htmx:configRequest", (e) => {
    const token = document.querySelector("meta[name=csrf-token]");
    if (token) e.detail.headers["X-CSRFToken"] = token.content;
  });

  document.addEventListener("htmx:responseError", (e) => {
    const status = e.detail.xhr.status;
    nabd.toast(status === 403 ? root.dataset.msgForbidden : root.dataset.msgError, "error");
  });

  // Server pushes Django messages through the HX-Trigger header.
  document.body && document.body.addEventListener("toast", (e) => {
    (e.detail.value || e.detail || []).forEach?.((t) => nabd.toast(t.message, t.level));
  });

  // Any form or button with data-confirm goes through the confirmation modal first.
  document.addEventListener("submit", (e) => {
    const form = e.target;
    const message = form.dataset.confirm || (e.submitter && e.submitter.dataset.confirm);
    if (!message || form.dataset.confirmed) return;
    e.preventDefault();
    window.dispatchEvent(new CustomEvent("confirm", {
      detail: {
        message,
        danger: form.dataset.danger !== undefined,
        onConfirm: () => {
          form.dataset.confirmed = "1";
          if (e.submitter && e.submitter.name) {
            const hidden = document.createElement("input");
            hidden.type = "hidden"; hidden.name = e.submitter.name; hidden.value = e.submitter.value;
            form.appendChild(hidden);
          }
          form.requestSubmit ? form.requestSubmit() : form.submit();
        },
      },
    }));
  }, true);

  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      window.dispatchEvent(new CustomEvent("open-search"));
    }
  });

  // Live in-app notifications over Channels.
  function connectNotifications() {
    if (!document.body || !document.body.dataset.ws) return;
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const socket = new WebSocket(`${proto}://${location.host}/ws/notifications/`);
    socket.onmessage = (ev) => {
      const data = JSON.parse(ev.data);
      nabd.toast(data.title + (data.body ? " — " + data.body : ""), data.level || "info");
      const counter = document.getElementById("notif-count");
      if (counter) { counter.textContent = (parseInt(counter.textContent || "0", 10) + 1).toString(); counter.hidden = false; }
    };
    socket.onclose = () => setTimeout(connectNotifications, 10000);
  }
  document.addEventListener("DOMContentLoaded", connectNotifications);

  // ECharts, themed from the CSS tokens. Elements: <div data-chart="id-of-json-script">.
  const ECHARTS_SRC = document.currentScript ? document.currentScript.src.replace(/js\/app\.js.*$/, "vendor/echarts.min.js") : "/static/vendor/echarts.min.js";
  let echartsLoading = null;
  function loadECharts() {
    if (window.echarts) return Promise.resolve(window.echarts);
    if (!echartsLoading) echartsLoading = new Promise((res) => {
      const s = document.createElement("script"); s.src = ECHARTS_SRC; s.onload = () => res(window.echarts); document.head.appendChild(s);
    });
    return echartsLoading;
  }
  function token(name, alpha) {
    const v = getComputedStyle(document.documentElement).getPropertyValue("--c-" + name).trim().split(/\s+/).join(",");
    return alpha == null ? `rgb(${v})` : `rgba(${v},${alpha})`;
  }
  const SERIES_TOKENS = ["primary", "info", "warning", "success", "danger", "muted"];
  function themed(option) {
    const rtl = document.documentElement.dir === "rtl";
    const axis = (a) => Object.assign({ axisLine: { lineStyle: { color: token("border") } }, axisLabel: { color: token("muted"), fontSize: 12 },
      splitLine: { lineStyle: { color: token("border", 0.7) } }, axisTick: { show: false } }, a || {});
    const base = {
      color: SERIES_TOKENS.map((t) => token(t)),
      textStyle: { fontFamily: "IBM Plex Sans Arabic, IBM Plex Sans, sans-serif", color: token("ink") },
      grid: { left: 8, right: 8, top: 36, bottom: 8, containLabel: true },
      legend: { top: 0, [rtl ? "right" : "left"]: 0, textStyle: { color: token("muted") }, icon: "roundRect", itemWidth: 10, itemHeight: 4 },
      tooltip: { trigger: "axis", backgroundColor: token("surface"), borderColor: token("border"), textStyle: { color: token("ink"), fontSize: 13 } },
    };
    const out = Object.assign({}, base, option);
    // A chart's own legend or tooltip settings add to the theme instead of dropping its colours.
    for (const key of ["legend", "tooltip"]) {
      if (option[key] && !Array.isArray(option[key])) out[key] = Object.assign({}, base[key], option[key]);
    }
    if (option.xAxis) out.xAxis = Array.isArray(option.xAxis) ? option.xAxis.map(axis) : axis(Object.assign({ inverse: rtl && option.xAxis.type !== "value" }, option.xAxis));
    if (option.yAxis) out.yAxis = Array.isArray(option.yAxis) ? option.yAxis.map(axis) : axis(Object.assign({ position: rtl ? "right" : "left" }, option.yAxis));
    return out;
  }
  function initCharts(root) {
    (root || document).querySelectorAll("[data-chart]:not([data-chart-ready])").forEach((el) => {
      el.dataset.chartReady = "1";
      el.dir = "ltr"; // ECharts measures text LTR; an inherited rtl dir makes legend labels overlap their icons.
      const src = document.getElementById(el.dataset.chart);
      if (!src) return;
      const option = JSON.parse(src.textContent);
      loadECharts().then((ec) => {
        const chart = ec.init(el, null, { renderer: "svg" });
        chart.setOption(themed(option));
        new ResizeObserver(() => chart.resize()).observe(el);
        document.addEventListener("nabd:theme", () => chart.setOption(themed(option), true));
      });
    });
  }
  window.nabd = window.nabd || {};
  window.nabd.initCharts = initCharts;
  window.nabd.themedChart = themed;
  document.addEventListener("DOMContentLoaded", () => initCharts());
  document.addEventListener("htmx:load", (e) => initCharts(e.target));
})();
