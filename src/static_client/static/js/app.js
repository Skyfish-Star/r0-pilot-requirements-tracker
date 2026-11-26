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

  // Fixed text for a failed request (msg.request_failed, DC-004). textContent only.
  function showRequestFailed() {
    var area = document.getElementById("notice-area");
    if (area) { area.textContent = "The request failed, reload the page"; }
  }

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
      showRequestFailed();
    }
  });

  // A request that never got a response (offline, connection refused, timeout) raises these
  // instead of htmx:beforeSwap (TC-272). The action area is left as it was.
  document.addEventListener("htmx:sendError", showRequestFailed);
  document.addEventListener("htmx:timeout", showRequestFailed);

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

  // Rank controls (UC-015, UC-016, REQ-061). Both are enhancements: the Up and Down buttons are
  // forms that work without this script. An arrow key on a focused move button presses the
  // matching button of the same row; focus returns to the same button after the swap.
  //
  // Focus rule (TC-111): after the level body is swapped, focus goes to the button the user was
  // on (same direction), in the row with the same item id. The row may have moved, so it is found
  // by item id, never by position or by the id of the button that was clicked. A key press clicks
  // the other button of the row, so the origin is recorded after that click, not by it. At the top
  // or bottom the server returns the same order with msg.rank_edge, and the same rule keeps focus.
  var pendingFocus = null;

  function moveOrigin(button) {
    var row = button.closest("tr");
    return row ? { item: row.getAttribute("data-item-id"),
                   move: button.getAttribute("data-move") } : null;
  }

  function restoreFocus() {
    if (!pendingFocus) { return; }
    var rows = document.querySelectorAll("tr[data-item-id]");
    for (var i = 0; i < rows.length; i++) {
      if (rows[i].getAttribute("data-item-id") === pendingFocus.item) {
        var target = null;
        rows[i].querySelectorAll("button[data-move]").forEach(function (b) {
          if (b.getAttribute("data-move") === pendingFocus.move) { target = b; }
        });
        if (target) { target.focus(); }
        return;
      }
    }
  }

  document.addEventListener("click", function (event) {
    var button = event.target.closest ? event.target.closest("button[data-move]") : null;
    if (button) { pendingFocus = moveOrigin(button); }
  });

  // A keyboard move goes through HTMX only: the form's submit event is triggered with
  // htmx.trigger, never a button click, so a form HTMX has not processed yet cannot be submitted
  // natively (a 302 and a full reload that loses focus, D-08). While a move is in flight a further
  // arrow key is ignored, so fast repeats cannot race the swap.
  var moveInFlight = false;

  document.addEventListener("keydown", function (event) {
    if (event.key !== "ArrowUp" && event.key !== "ArrowDown") { return; }
    var button = event.target.closest ? event.target.closest("button[data-move]") : null;
    if (!button || !window.htmx) { return; }
    var row = button.closest("tr");
    var wanted = row && row.querySelector(
      'button[data-move="' + (event.key === "ArrowUp" ? "up" : "down") + '"]');
    var form = wanted && wanted.form;
    if (!form) { return; }
    event.preventDefault();
    if (moveInFlight || form.hasAttribute("data-submitting")) { return; }
    moveInFlight = true;
    pendingFocus = moveOrigin(button);
    window.htmx.trigger(form, "submit");
  });

  function moveDone() { moveInFlight = false; }
  document.addEventListener("htmx:afterSettle", moveDone);
  document.addEventListener("htmx:afterRequest", function (event) {
    if (!event.detail || !event.detail.successful) { moveDone(); }
  });
  document.addEventListener("htmx:sendError", moveDone);
  document.addEventListener("htmx:timeout", moveDone);

  // Focus after the swap, and once more after settling (HTMX restores focus by id in between).
  document.addEventListener("htmx:afterSwap", restoreFocus);
  document.addEventListener("htmx:afterSettle", function () {
    restoreFocus();
    pendingFocus = null;
  });

  // Drag to reorder inside one level (each level is its own table body, so a drop into another
  // level is ignored). The drop sends the new 1-based position to API-016; the server answers
  // with the level's rows. Pointer only: the handle is a button, the Up and Down buttons are
  // the keyboard alternative.
  var dragged = null;

  document.addEventListener("pointerdown", function (event) {
    var handle = event.target.closest ? event.target.closest("[data-drag-handle]") : null;
    if (handle) { handle.closest("tr").setAttribute("draggable", "true"); }
  });

  document.addEventListener("dragstart", function (event) {
    var row = event.target.closest ? event.target.closest("tr[draggable=true]") : null;
    if (!row) { return; }
    dragged = row;
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", row.getAttribute("data-item-id"));
  });

  document.addEventListener("dragover", function (event) {
    var row = event.target.closest ? event.target.closest("tr[data-item-id]") : null;
    if (dragged && row && row.parentNode === dragged.parentNode) { event.preventDefault(); }
  });

  document.addEventListener("drop", function (event) {
    var target = event.target.closest ? event.target.closest("tr[data-item-id]") : null;
    if (!dragged || !target || target === dragged || target.parentNode !== dragged.parentNode) {
      return;
    }
    event.preventDefault();
    var box = target.getBoundingClientRect();
    var after = event.clientY > box.top + box.height / 2;
    var others = Array.prototype.filter.call(
      dragged.parentNode.querySelectorAll("tr[data-item-id]"),
      function (row) { return row !== dragged; });
    var position = others.indexOf(target) + (after ? 1 : 0) + 1;
    pendingFocus = { item: dragged.getAttribute("data-item-id"), move: "up" };
    window.htmx.ajax("POST", "/items/" + dragged.getAttribute("data-item-id") + "/rank", {
      target: dragged.parentNode,
      swap: "outerHTML",
      values: { position: String(position), version: dragged.getAttribute("data-version") }
    });
  });

  document.addEventListener("dragend", function () {
    if (dragged) { dragged.removeAttribute("draggable"); }
    dragged = null;
  });

  document.addEventListener("DOMContentLoaded", function () { localiseTimes(document); });
  document.addEventListener("htmx:afterSwap", function (event) { localiseTimes(event.target); });
})();
