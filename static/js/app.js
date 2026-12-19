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
})();
