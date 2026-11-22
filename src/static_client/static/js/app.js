/* The one external script (MOD-016): no inline script, no inline handler, no inline style.
   Every feature is an enhancement; pages and forms work without it. */
(function () {
  "use strict";

  // Times (NFR-012): show the browser's zone, keep the UTC text as title and fallback.
  function localiseTimes(root) {
    root.querySelectorAll("time[datetime]").forEach(function (el) {
      var utc = el.textContent;
      var date = new Date(el.getAttribute("datetime"));
      if (isNaN(date.getTime())) { return; }
      el.setAttribute("title", "UTC " + utc);
      el.textContent = date.toLocaleString();
    });
  }

  // CSRF token for HTMX requests (ADR-003).
  document.addEventListener("htmx:configRequest", function (event) {
    var meta = document.querySelector('meta[name="csrf-token"]');
    if (meta) { event.detail.headers["X-CSRFToken"] = meta.getAttribute("content"); }
  });

  // Refusals (DC-004): swap a notice fragment into the notice area, show a fixed text otherwise.
  document.addEventListener("htmx:beforeSwap", function (event) {
    var xhr = event.detail.xhr;
    if (xhr.status < 400) { return; }
    if (xhr.getResponseHeader("X-Error-Fragment") === "1") {
      event.detail.shouldSwap = true;
      event.detail.isError = false;
      event.detail.target = document.getElementById("notice-area") || event.detail.target;
      event.detail.swapOverride = "outerHTML";
    } else {
      event.detail.shouldSwap = false;
      var area = document.getElementById("notice-area");
      if (area) { area.textContent = "The request failed, reload the page"; }
    }
  });

  // Account menu: Escape closes the <details> and returns focus to the summary.
  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape") { return; }
    var open = document.querySelector("details[open]");
    if (open) {
      open.open = false;
      var summary = open.querySelector("summary");
      if (summary) { summary.focus(); }
    }
  });

  // Double-submit guard: a convenience only; single-use tokens and the item version are the
  // real protection. Buttons are disabled in a deferred task so name and value are still sent.
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (form.hasAttribute("data-submitting")) {
      event.preventDefault();
      return;
    }
    form.setAttribute("data-submitting", "");
    setTimeout(function () {
      form.querySelectorAll("button[type=submit], input[type=submit]").forEach(function (b) {
        b.disabled = true;
        b.classList.add("is-submitting");
      });
    }, 0);
  });

  function releaseForms() {
    document.querySelectorAll("form[data-submitting]").forEach(function (form) {
      form.removeAttribute("data-submitting");
      form.querySelectorAll(".is-submitting").forEach(function (b) {
        b.disabled = false;
        b.classList.remove("is-submitting");
      });
    });
  }
  document.addEventListener("htmx:afterRequest", releaseForms);
  window.addEventListener("pageshow", releaseForms);

  document.addEventListener("DOMContentLoaded", function () { localiseTimes(document); });
  document.addEventListener("htmx:afterSwap", function (event) { localiseTimes(event.target); });
})();
