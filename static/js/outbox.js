/* --------------------------------------------------------------------------
   outbox.js - sets on their way to the server, from any page

   Training Session puts a confirmed set here (liveForm.js) and shows it at
   once; this script sends it in the background. The queue lives in
   localStorage, so a set not yet at the server is not lost when the user
   moves on - to Progress, say - or closes the tab: every page of the app
   loads this script (partials/_js_translations.html) and sends what is
   left, and leaving a page sends the next one with keepalive.

   Sending twice is harmless. Every set has its own id (wd_request_id) and
   the server logs an id once (_claim_request in server.py), so a copy sent
   on leaving, a retry after the signal dropped and another tab sending the
   same queue all end in one set. wd_age_ms says how long ago it was tapped,
   so the set is logged at the tap.

   One set at a time, oldest first - the sets keep their order. No signal:
   tried again after 1, 2, 4... up to 30 seconds, at once when the phone is
   online again or the screen comes back on. Logged out (the answer is the
   login page): kept, and sent after the next login. A set the server turns
   down (4xx) or that is older than KEEP is dropped.

   window.wdOutbox:
     add({body, url, meta})   queue a set (body: URLSearchParams)
     items()                  what still waits, oldest first
     foreground = fn(html, sentAt)  set by the page that can show the answer
                              (Training Session): the last set of the
                              queue is then sent for the page itself and
                              fn gets it; the others, and on every other
                              page all of them, are sent for nothing back.
   Events on document: "wd-outbox-change" (the queue changed).
-------------------------------------------------------------------------- */
(function () {
  "use strict";

  var user = window.WD_USER;
  if (!user || !window.fetch || !window.localStorage || !window.URLSearchParams) return;

  var KEY = "wd_outbox_" + user;
  var KEEP = 24 * 60 * 60 * 1000;     // a set this old is dropped unsent
  var TIMEOUT = 20000;                // one try: past this it is tried again
  var sending = false, retryTimer = null, attempt = 0;

  function load() {
    try { return JSON.parse(localStorage.getItem(KEY)) || []; } catch (e) { return []; }
  }
  function store(list) {
    try {
      if (list.length) localStorage.setItem(KEY, JSON.stringify(list)); else localStorage.removeItem(KEY);
    } catch (e) { }
    document.dispatchEvent(new CustomEvent("wd-outbox-change"));
  }
  function drop(id) {
    store(load().filter(function (item) { return item.id !== id; }));
  }
  function newId() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    return Date.now().toString(36) + "-" + Math.random().toString(36).slice(2) + Math.random().toString(36).slice(2);
  }

  function bodyOf(item) {
    var body = new URLSearchParams(item.body);
    body.set("wd_request_id", item.id);
    body.set("wd_age_ms", String(Math.max(0, Date.now() - item.tappedAt)));
    return body;
  }

  function later() {
    attempt += 1;
    clearTimeout(retryTimer);
    retryTimer = setTimeout(kick, Math.min(30000, 1000 * Math.pow(2, attempt - 1)));
  }

  function kick() {
    clearTimeout(retryTimer);
    if (sending) return;
    var list = load().filter(function (item) { return Date.now() - item.tappedAt < KEEP; });
    if (list.length !== load().length) store(list);
    if (!list.length) { attempt = 0; return; }
    var item = list[0];
    // The page shows the answer only for the last set: the ones before it
    // would draw a page that is out of date by the time it arrives.
    var forPage = !!api.foreground && list.length === 1;
    sending = true;
    var sentAt = Date.now();
    var controller = window.AbortController ? new AbortController() : null;
    var timer = controller ? setTimeout(function () { controller.abort(); }, TIMEOUT) : null;
    var headers = forPage ? { "X-Requested-With": "fetch" } : { "X-WD-Background": "1" };

    fetch(item.url, {
      method: "POST",
      body: bodyOf(item),
      credentials: "same-origin",
      headers: headers,
      signal: controller ? controller.signal : undefined,
    }).then(function (response) {
      clearTimeout(timer);
      var path = new URL(response.url).pathname;
      if (path !== new URL(item.url, location.href).pathname) {
        // Logged out: the login page. Kept for after the next login.
        sending = false;
        return;
      }
      if (response.status >= 500) { sending = false; later(); return; }
      if (!response.ok) { sending = false; drop(item.id); kick(); return; }
      return (forPage ? response.text() : Promise.resolve(null)).then(function (html) {
        sending = false;
        attempt = 0;
        drop(item.id);
        if (forPage && html && api.foreground) {
          try { api.foreground(html, sentAt); } catch (e) { }
        }
        kick();
      });
    }).catch(function () {
      // No answer: no signal, or too slow. Sent again later, same id.
      clearTimeout(timer);
      sending = false;
      later();
    });
  }

  var api = {
    foreground: null,
    add: function (entry) {
      var list = load();
      var item = { id: newId(), url: entry.url, body: entry.body.toString(), tappedAt: Date.now(), meta: entry.meta || {} };
      list.push(item);
      store(list);
      attempt = 0;
      kick();
      return item;
    },
    items: function () { return load(); },
    kick: kick,
  };
  window.wdOutbox = api;

  // Leaving the page: the next set goes with keepalive, which the browser
  // finishes even after the page is gone. It stays queued all the same -
  // the next page sends it again if this copy did not make it, and the
  // server logs it once either way.
  window.addEventListener("pagehide", function () {
    var list = load();
    if (!list.length) return;
    try {
      fetch(list[0].url, {
        method: "POST", body: bodyOf(list[0]), credentials: "same-origin",
        headers: { "X-WD-Background": "1" }, keepalive: true,
      }).catch(function () { });
    } catch (e) { }
  });

  window.addEventListener("online", function () { attempt = 0; kick(); });
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible") { attempt = 0; kick(); }
  });
  // Another tab added a set or sent one.
  window.addEventListener("storage", function (e) {
    if (e.key === KEY) document.dispatchEvent(new CustomEvent("wd-outbox-change"));
  });

  // After the page's own scripts have run, so Training Session has set
  // foreground first.
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", kick);
  else setTimeout(kick, 0);
})();
