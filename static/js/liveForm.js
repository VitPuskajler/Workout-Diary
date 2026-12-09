/* --------------------------------------------------------------------------
   liveForm.js - Training Session's buttons without a reload, and without
   waiting

   A POST form marked data-wd-live="#region" is sent in the background
   (fetch) instead of as a page load. The server answers such a send with the
   page itself, straight away (training_session() in server.py - one trip,
   not a redirect and a second one). Only #region is taken from it and
   swapped in; the rest of the page (the stopwatch bar above all, its clock
   and its buttons) stays as it was: no flash, no jump to the top.

   Sets do not wait at all. Before anything is sent a "wd-live-sending"
   event goes out on the form, {detail: {button, form, data}}; the page
   (Training Session) puts a set into the queue (static/js/outbox.js), draws
   it like a logged one and says so with detail.queued = true. The queue
   sends it, here or from any other page, and hands the answer for the last
   set back here (wdOutbox.foreground) to swap in. Everything else - the
   arrows, a delete, the order - is sent from here, one at a time (a tap
   while one is on its way is ignored), with the loader.

   Every send carries an id made in the browser (wd_request_id), so a send
   that fails on the way is sent again by itself - after 1, 2, 4... up to 15
   seconds, at once when the phone is back online or the screen comes back
   on - and the server still does it once (_claim_request). After SEND_FOR
   it gives up and says so.

   After a swap:
     - the stopwatch gets the new #wd-sw-state (window.wdStopwatch.update),
       as if the page had loaded with it;
     - a "wd-swapped" event on document, for the scripts that set up the
       elements inside the region (rowExpand.js, the page's own).

   Falls back to the plain form submit wherever it cannot do this (no fetch),
   and to a page load when the answer is some other page - the login, say -
   or has no #region in it.

   Load it AFTER partials/_stopwatch.html: that one adds its hidden fields
   (sw_start, sset) on the same submit event, and listeners on one element
   run in the order they were added.
-------------------------------------------------------------------------- */
(function () {
  "use strict";

  if (!window.fetch || !window.DOMParser || !window.URLSearchParams) return;

  var wdT = window.wdT || function (text) { return text; };
  var busy = false;          // a send is on its way (or waiting for a signal)
  var waiting = null;        // the send waiting to be tried again: {run, timer}
  var directAt = 0;          // when the last send from here started
  var parked = null;         // a set's answer that came while one from here was on its way

  var TIMEOUT = 20000;                 // one try: past this it is tried again
  var SEND_FOR = 15 * 60 * 1000;       // then it gives up (SET_AGE_LIMIT_MS on the server)

  // The button that sent the form. e.submitter is missing on older Safari,
  // so remember the last submit button pressed as well.
  var lastButton = null;
  document.addEventListener("click", function (e) {
    var button = e.target.closest && e.target.closest("button[type=submit], input[type=submit]");
    if (button && button.form && button.form.hasAttribute("data-wd-live")) lastButton = button;
  }, true);

  function hideLoader() {
    if (window.hideLoader) window.hideLoader();
  }

  function newId() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    return Date.now().toString(36) + "-" + Math.random().toString(36).slice(2) + Math.random().toString(36).slice(2);
  }

  function warn(region, text) {
    var old = document.getElementById("wd-live-error");
    if (old) old.remove();
    var note = document.createElement("div");
    note.id = "wd-live-error";
    note.className = "alert alert-warning alert-dismissible fade show mx-auto my-2 py-2";
    note.style.maxWidth = "540px";
    note.setAttribute("role", "alert");
    note.textContent = text;
    var close = document.createElement("button");
    close.type = "button";
    close.className = "btn-close py-2";
    close.setAttribute("data-bs-dismiss", "alert");
    close.setAttribute("aria-label", wdT("Close"));
    note.appendChild(close);
    region.insertBefore(note, region.firstChild);
  }

  // Back online, or the phone woken up: try the waiting send now.
  function retryNow() {
    if (!waiting) return;
    clearTimeout(waiting.timer);
    var run = waiting.run;
    waiting = null;
    run();
  }
  window.addEventListener("online", retryNow);
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible") retryNow();
  });

  function swapIn(selector, html) {
    var region = document.querySelector(selector);
    var doc = new DOMParser().parseFromString(html, "text/html");
    var fresh = doc.querySelector(selector);
    // No region, or one that swallowed the stopwatch (an unclosed tag in
    // the template makes the browser end it later than it looks): a
    // plain reload - the set is saved already, so it is a safe GET.
    if (!region || !fresh || fresh.querySelector("#wd-sw") || region.querySelector("#wd-sw")) {
      location.reload();
      return;
    }
    region.replaceWith(document.importNode(fresh, true));

    var state = doc.getElementById("wd-sw-state");
    if (state && window.wdStopwatch) {
      try { window.wdStopwatch.update(JSON.parse(state.textContent)); } catch (err) { }
    }
    document.dispatchEvent(new CustomEvent("wd-swapped"));
  }

  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form || !form.matches || !form.matches("form[data-wd-live]") || e.defaultPrevented) return;
    if (String(form.method).toLowerCase() !== "post") return;
    var selector = form.getAttribute("data-wd-live");
    var region = document.querySelector(selector);
    if (!region || !region.contains(form)) return;

    e.preventDefault();

    var data = new FormData(form);
    var button = e.submitter || lastButton;
    if (button && button.name) data.append(button.name, button.value || "");
    lastButton = null;

    // A set: the page queues it and shows it (outbox.js) - nothing to wait for.
    var detail = { button: button, form: form, data: data, queued: false };
    form.dispatchEvent(new CustomEvent("wd-live-sending", { bubbles: true, detail: detail }));
    if (detail.queued) { hideLoader(); return; }

    if (busy) return;                     // a second tap while the first is on its way
    busy = true;
    directAt = Date.now();
    data.append("wd_request_id", newId());
    var action = form.action;
    var tappedAt = Date.now();

    // The phone's keyboard closes as it would on a reload.
    if (document.activeElement && document.activeElement.blur) document.activeElement.blur();

    var attempt = 0;

    function done() {
      busy = false;
      hideLoader();
    }

    function giveUp() {
      done();
      var now = document.querySelector(selector);
      if (now) warn(now, wdT("No connection. Reload the page to see whether the set was saved."));
    }

    function send() {
      var body = new URLSearchParams(data);
      body.set("wd_age_ms", String(Math.max(0, Date.now() - tappedAt)));
      var controller = window.AbortController ? new AbortController() : null;
      var timer = controller ? setTimeout(function () { controller.abort(); }, TIMEOUT) : null;

      fetch(action, {
        method: "POST",
        body: body,
        credentials: "same-origin",
        headers: { "X-Requested-With": "fetch" },
        signal: controller ? controller.signal : undefined,
      })
        .then(function (response) {
          clearTimeout(timer);
          // Some other page (logged out, no workout plan) or an error: go
          // there - a page load shows what the server has.
          if (!response.ok || new URL(response.url).pathname !== new URL(action, location.href).pathname) {
            busy = false;
            location.href = response.url;
            return null;
          }
          return response.text();
        }, function () {
          // Never got an answer: no signal, or it took too long. The same
          // id goes again, so whether the first copy arrived or not, the
          // set is logged once.
          clearTimeout(timer);
          attempt += 1;
          if (Date.now() - tappedAt > SEND_FOR) { giveUp(); return null; }
          var delay = Math.min(15000, 1000 * Math.pow(2, attempt - 1));
          waiting = { run: send, timer: setTimeout(retryNow, delay) };
          return null;
        })
        .then(function (html) {
          if (html === null || html === undefined) return;
          done();
          swapIn(selector, html);
          // A set's answer drawn after this send started is newer still.
          var later = parked;
          parked = null;
          if (later && later.sentAt > directAt) swapIn(selector, later.html);
        })
        .catch(function () {
          // The answer came but could not be put in: show the page as saved.
          done();
          location.reload();
        });
    }

    send();
  });

  // The answer for the last set of the queue (outbox.js): swapped in unless
  // something sent from here since - an arrow to the next exercise, say -
  // is on its way or already showing a newer page.
  if (window.wdOutbox) {
    window.wdOutbox.foreground = function (html, sentAt) {
      if (directAt > sentAt) return;
      if (busy) { parked = { html: html, sentAt: sentAt }; return; }
      var form = document.querySelector("form[data-wd-live]");
      if (form) swapIn(form.getAttribute("data-wd-live"), html);
    };
  }
})();
