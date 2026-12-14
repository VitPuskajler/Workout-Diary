// Activities outside the gym on Training Session (templates/partials/_activity.html):
// pick a sport from the tiles, then only the fields it uses show. The
// stopwatch runs by the clock (localStorage), so it survives the phone
// locking, a reload or another page; stopped, it fills in the time.
// Everything is bound on document: on a gym day the form sits inside
// #wd-live, which a logged set replaces.
(function () {
  "use strict";
  var wdT = window.wdT || function (s) { return s; };
  var catalogEl = document.getElementById("wdActCatalog");
  if (!catalogEl) return;
  var catalog = {};
  try { JSON.parse(catalogEl.textContent).forEach(function (a) { catalog[a.key] = a; }); } catch (e) { return; }
  var SW_KEY = "wd_act_sw_" + (window.WD_USER || "");
  var ICONS = catalogEl.dataset.icons || "";
  var MOVING = !!catalogEl.dataset.moving && window.matchMedia &&
    window.matchMedia("(prefers-reduced-motion: no-preference)").matches;

  function forms() { return document.querySelectorAll("form[data-wd-act]"); }
  function field(form, name) { return form.querySelector('[name="' + name + '"]'); }

  function pick(form, key) {
    var a = catalog[key];
    if (!a) return;
    field(form, "activity").value = key;
    form.querySelector(".wd-act-pick").hidden = true;
    form.querySelector(".wd-act-fields").hidden = false;
    form.querySelector(".wd-act-head-icon").src = ICONS + (MOVING ? "anim/" : "") + key + ".svg";
    form.querySelector(".wd-act-head-label").textContent = a.label;
    var box = form.querySelector(".wd-act-variants");
    box.textContent = "";
    var hidden = field(form, "variant");
    if (!hidden) {
      hidden = document.createElement("input");
      hidden.type = "hidden"; hidden.name = "variant";
      form.appendChild(hidden);
    }
    hidden.value = "";
    a.variants.forEach(function (v) {
      var chip = document.createElement("button");
      chip.type = "button"; chip.className = "wd-act-chip";
      chip.setAttribute("role", "radio"); chip.setAttribute("aria-checked", "false");
      chip.dataset.variant = v.key; chip.textContent = v.label;
      box.appendChild(chip);
    });
    var shows = { name: a.name, distance: !!a.distance, elevation: a.elevation, climbs: a.climbs };
    form.querySelectorAll("[data-field]").forEach(function (row) { row.hidden = !shows[row.dataset.field]; });
    var unit = form.querySelector(".wd-act-unit");
    if (unit) unit.textContent = a.distance || "";
    var distance = field(form, "distance");
    if (distance) distance.placeholder = a.distance === "m" ? "1500" : "5,0";
    form.querySelector(".wd-act-msg").textContent = "";
  }

  // --- fixing a logged entry: its card fills the form (pop-up on a gym day)
  function setEditing(form, on) {
    form.classList.toggle("is-editing", on);
    if (!on) field(form, "activity_id").value = "";
    var save = form.querySelector(".wd-act-save");
    save.textContent = on ? save.dataset.edit : save.dataset.new;
    document.querySelectorAll(".wd-act-heading").forEach(function (h) { h.textContent = on ? h.dataset.edit : h.dataset.new; });
    var row = form.querySelector(".wd-act-edit-row");
    if (row) row.classList.remove("asking");
  }

  function edit(form, v) {
    pick(form, v.activity);
    ["name", "hours", "minutes", "distance", "elevation", "climbs", "grade", "avg_hr", "max_hr", "notes"].forEach(function (n) {
      var el = field(form, n);
      if (el) el.value = v[n] === null || v[n] === undefined ? "" : v[n];
    });
    form.querySelectorAll(".wd-act-chip").forEach(function (c) {
      c.setAttribute("aria-checked", c.dataset.variant === v.variant ? "true" : "false");
    });
    field(form, "variant").value = v.variant || "";
    field(form, "rpe").value = v.rpe || 5;
    field(form, "rpe_set").value = v.rpe ? "1" : "";
    renderRpe(form);
    var more = form.querySelector(".wd-act-more");
    if (more) more.open = !!(v.avg_hr || v.max_hr);
    field(form, "activity_id").value = v.id;
    var del = document.querySelector('#wdActDelete [name="activity_id"]');
    if (del) del.value = v.id;
    setEditing(form, true);
    var modal = form.closest(".modal");
    if (modal && window.bootstrap) window.bootstrap.Modal.getOrCreateInstance(modal).show();
    else form.querySelector(".wd-act-fields").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function cancelEdit(form) {
    form.reset();
    form.querySelectorAll(".wd-act-chip").forEach(function (c) { c.setAttribute("aria-checked", "false"); });
    field(form, "variant") && (field(form, "variant").value = "");
    field(form, "rpe_set").value = "";
    renderRpe(form);
    setEditing(form, false);
    back(form);
  }

  function back(form) {
    form.querySelector(".wd-act-pick").hidden = false;
    form.querySelector(".wd-act-fields").hidden = true;
    field(form, "activity").value = "";
  }

  // How hard: 1 (easy) green through yellow to 10 (all out) red.
  function rpeColor(v) {
    var hue = Math.round(130 - (v - 1) / 9 * 130);
    return "hsl(" + hue + ", 65%, 42%)";
  }
  function renderRpe(form) {
    var range = field(form, "rpe"), set = field(form, "rpe_set").value === "1";
    var v = Number(range.value), label = form.querySelector(".wd-act-rpe-value");
    range.style.setProperty("--wd-p", ((v - 1) / 9 * 100) + "%");
    range.style.setProperty("--wd-color", set ? rpeColor(v) : "#adb5bd");
    label.style.setProperty("--wd-color", rpeColor(v));
    range.classList.toggle("is-set", set);
    label.classList.toggle("is-set", set);
    label.textContent = set ? v + " / 10" : label.dataset.hint;
  }

  // --- stopwatch
  function swState() { try { return JSON.parse(localStorage.getItem(SW_KEY) || "null"); } catch (e) { return null; } }
  function swSave(state) { try { state ? localStorage.setItem(SW_KEY, JSON.stringify(state)) : localStorage.removeItem(SW_KEY); } catch (e) { } }
  function clock(ms) {
    var s = Math.max(0, Math.floor(ms / 1000)), h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60);
    s = s % 60;
    return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(s).padStart(2, "0");
  }
  function renderSw() {
    var state = swState();
    document.querySelectorAll(".wd-act-sw").forEach(function (btn) {
      var running = !!(state && state.start);
      btn.classList.toggle("running", running);
      btn.querySelector(".wd-act-sw-text").textContent = running ? clock(Date.now() - state.start) : btn.dataset.start;
    });
  }
  setInterval(function () { if (swState()) renderSw(); }, 1000);

  document.addEventListener("click", function (e) {
    var t = e.target;
    var card = t.closest && t.closest("[data-act-edit]");
    if (card) {
      var target = forms()[0], values;
      try { values = JSON.parse(card.dataset.actEdit); } catch (err) { return; }
      if (target && values) edit(target, values);
      return;
    }
    var form = t.closest && t.closest("form[data-wd-act]");
    var tile = t.closest && t.closest(".wd-act-tile");
    if (tile && form) { pick(form, tile.dataset.act); return; }
    if (form && t.closest(".wd-act-change")) { back(form); return; }
    var chip = t.closest && t.closest(".wd-act-chip");
    if (chip && form) {
      var on = chip.getAttribute("aria-checked") !== "true";
      form.querySelectorAll(".wd-act-chip").forEach(function (c) { c.setAttribute("aria-checked", "false"); });
      chip.setAttribute("aria-checked", on ? "true" : "false");
      field(form, "variant").value = on ? chip.dataset.variant : "";
      return;
    }
    var sw = t.closest && t.closest(".wd-act-sw");
    if (sw && form) {
      var state = swState();
      if (state && state.start) {
        var minutes = Math.max(1, Math.round((Date.now() - state.start) / 60000));
        field(form, "hours").value = Math.floor(minutes / 60) || "";
        field(form, "minutes").value = minutes % 60;
        field(form, "started_at").value = state.start;
        swSave(null);
      } else {
        swSave({ start: Date.now(), activity: field(form, "activity").value });
      }
      renderSw();
      return;
    }
    if (form && t.closest(".wd-act-cancel")) {
      var modalEl = form.closest(".modal");
      cancelEdit(form);
      if (modalEl && window.bootstrap) window.bootstrap.Modal.getOrCreateInstance(modalEl).hide();
      return;
    }
    var ask = t.closest && t.closest(".wd-act-del-ask");
    if (ask) { ask.closest(".wd-act-edit-row").classList.add("asking"); return; }
    document.querySelectorAll(".wd-act-edit-row.asking").forEach(function (d) {
      if (!d.contains(t)) d.classList.remove("asking");
    });
  });

  document.addEventListener("input", function (e) {
    var form = e.target.closest && e.target.closest("form[data-wd-act]");
    if (form && e.target.name === "rpe") { field(form, "rpe_set").value = "1"; renderRpe(form); }
  });
  document.addEventListener("pointerdown", function (e) {
    var form = e.target.closest && e.target.closest("form[data-wd-act]");
    if (form && e.target.name === "rpe") { field(form, "rpe_set").value = "1"; renderRpe(form); }
  });

  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form.matches || !form.matches("form[data-wd-act]")) return;
    var a = catalog[field(form, "activity").value];
    var msg = form.querySelector(".wd-act-msg");
    var minutes = (parseInt(field(form, "hours").value, 10) || 0) * 60 + (parseInt(field(form, "minutes").value, 10) || 0);
    var problem = !a ? wdT("Pick an activity.")
      : a.name && !field(form, "name").value.trim() ? wdT("Write what you did.")
      : !(minutes > 0) ? (swState() ? wdT("Stop the stopwatch first.") : wdT("Enter how long it took."))
      : "";
    if (problem) {
      e.preventDefault();
      e.stopImmediatePropagation();
      msg.textContent = problem;
      if (window.hideLoader) window.hideLoader();
    }
  }, true);

  // The pop-up closed while fixing an entry: next time it opens as "add".
  document.addEventListener("hidden.bs.modal", function (e) {
    var form = e.target.querySelector && e.target.querySelector("form.is-editing[data-wd-act]");
    if (form) cancelEdit(form);
  });

  function init() {
    forms().forEach(function (form) {
      renderRpe(form);
      // A stopwatch still running from before: back on its sport, ticking.
      var state = swState();
      if (state && state.start && catalog[state.activity] && !form.closest(".modal")) pick(form, state.activity);
    });
    renderSw();
  }
  init();
  document.addEventListener("wd-swapped", init);
})();
