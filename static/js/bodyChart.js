/* --------------------------------------------------------------------------
   bodyChart.js - the body weight chart on /body (body_measurement.html).

   Reads #bodyData (body_measurement() in server.py):
     {weights: [{id, date: "YYYY-MM-DD", weight}],
      measurements: [{id, date, values: {field: number}}],
      fields: [{name, label, unit}],
      creatine: ["YYYY-MM-DD", ...],   (the days creatine was taken)
      sleep: [{date, quality: 1-10 | null, hours: number | null}]}
   and draws the weight as a line over real time (a gap of a month looks like
   a month). The #bodyPeriod dropdown narrows it to the last N days.

   Tapping a point opens #detailModal: that day's weight and the measurements
   nearest to it (within NEAR_DAYS), each with its change since the
   measurement before. A day that has measurements of its own is drawn as a
   diamond. The newest measurements also sit under the chart, so they show
   even with no weight logged.

   Creatine days are a green strip along the bottom of the chart. The
   Creatine switch in
   Log today follows its date field: on when that day already has creatine.
   So does Sleep: the quality thermometer and the hours show what that day
   already has. The thermometer's ball starts at 5 and is gray until touched
   - only then is the quality saved (#sleepSet).

   Needs Chart.js (no date adapter: the x axis is plain epoch ms).
-------------------------------------------------------------------------- */
(function () {
  "use strict";

  var wdT = window.wdT || function (text) { return text; };

  var dataTag = document.getElementById("bodyData");
  if (!dataTag) return;
  var data = JSON.parse(dataTag.textContent);

  var DAY = 24 * 60 * 60 * 1000;
  var NEAR_DAYS = 14;

  // "2026-11-04" -> local midnight. new Date("2026-11-04") would be UTC
  // midnight, a day early west of Greenwich.
  function parseDay(text) {
    var p = text.split("-");
    return new Date(+p[0], +p[1] - 1, +p[2]).getTime();
  }

  function formatDay(ms) {
    var d = new Date(ms);
    return d.getDate() + "." + (d.getMonth() + 1) + "." + d.getFullYear();
  }

  function isoToday() {
    var d = new Date();
    var pad = function (n) { return (n < 10 ? "0" : "") + n; };
    return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate());
  }

  function number(value) {
    return (Math.round(value * 10) / 10).toString();
  }

  var weights = data.weights.map(function (w) {
    return { id: w.id, x: parseDay(w.date), y: w.weight, timeOfDay: w.time_of_day,
             weighedAt: w.weighed_at, fasted: w.fasted, afterBowel: w.after_bowel };
  });

  var TIMES = { morning: wdT("Morning"), noon: wdT("Noon"), evening: wdT("Evening") };

  // "Morning", or the exact time for a custom one - "" when not recorded.
  function timeText(point) {
    if (point.timeOfDay === "custom") return point.weighedAt || "";
    return TIMES[point.timeOfDay] || "";
  }

  function yesNo(value) {
    return value === true ? wdT("Yes") : value === false ? wdT("No") : null;
  }
  var measurements = data.measurements.map(function (m) {
    return { id: m.id, x: parseDay(m.date), values: m.values };
  });
  var measuredDays = {};
  measurements.forEach(function (m) { measuredDays[m.x] = true; });
  var creatineDays = {};
  (data.creatine || []).forEach(function (day) { creatineDays[parseDay(day)] = true; });

  // Custom time of day: the exact time, required then.
  var weighedAt = document.getElementById("weighedAt");
  document.querySelectorAll(".js-time-of-day").forEach(function (radio) {
    radio.addEventListener("change", function () {
      var custom = radio.value === "custom" && radio.checked;
      weighedAt.classList.toggle("d-none", !custom);
      weighedAt.required = custom;
      if (custom && !weighedAt.value) {
        // Now, to adjust - most people log right after stepping off the scale.
        var now = new Date();
        weighedAt.value = (now.getHours() < 10 ? "0" : "") + now.getHours() + ":" +
                          (now.getMinutes() < 10 ? "0" : "") + now.getMinutes();
      }
      if (custom) weighedAt.focus();
    });
  });

  // The forms: today's date (the browser's own day), and the latest value of
  // each measurement as its placeholder.
  document.querySelectorAll(".js-today").forEach(function (input) {
    input.value = isoToday();
    input.max = isoToday();
  });
  document.querySelectorAll(".js-max-today").forEach(function (input) {
    input.max = isoToday();
  });

  // The Creatine switch shows the chosen day as it is logged.
  var weightDate = document.getElementById("weightDate");
  var creatineSwitch = document.getElementById("creatineToday");
  function syncCreatine() {
    if (!weightDate.value) return;
    creatineSwitch.checked = !!creatineDays[parseDay(weightDate.value)];
  }
  if (weightDate && creatineSwitch) {
    weightDate.addEventListener("change", syncCreatine);
    syncCreatine();
  }

  // ---- Sleep: the quality thermometer (1-10) and the hours ----------------
  var sleepByDay = {};
  (data.sleep || []).forEach(function (s) { sleepByDay[parseDay(s.date)] = s; });
  var sleepRange = document.getElementById("sleepQuality");
  var sleepSet = document.getElementById("sleepSet");
  var sleepHours = document.getElementById("sleepHours");
  var sleepValue = document.getElementById("sleepQualityValue");
  var sleepHint = document.getElementById("sleepQualityHint");

  // Red at 1, through orange and yellow, to green at 10 - the bar's colours.
  function sleepColor(quality) {
    return "hsl(" + Math.round((quality - 1) / 9 * 155) + ", 72%, 42%)";
  }

  // "7/10 · 7.5 h" for the detail popup - null when nothing was logged.
  function sleepText(entry) {
    if (!entry) return null;
    var parts = [];
    if (entry.quality != null) parts.push(entry.quality + "/10");
    if (entry.hours != null) parts.push(number(entry.hours) + "\u00a0h");
    return parts.join(" · ") || null;
  }

  function renderSleep() {
    if (!sleepRange) return;
    var quality = +sleepRange.value;
    var set = sleepSet.value === "1";
    sleepRange.style.setProperty("--wd-p", (quality - 1) / 9);
    sleepRange.style.setProperty("--wd-color", sleepColor(quality));
    sleepRange.classList.toggle("is-set", set);
    sleepValue.firstChild.textContent = quality;
    sleepValue.style.setProperty("--wd-color", sleepColor(quality));
    sleepValue.classList.toggle("d-none", !set);
    sleepHint.classList.toggle("d-none", set);
  }

  // Touching the ball is the answer - even leaving it on 5.
  function touchSleep() {
    sleepSet.value = "1";
    renderSleep();
  }

  function syncSleep() {
    if (!sleepRange || !weightDate.value) return;
    var entry = sleepByDay[parseDay(weightDate.value)];
    var quality = entry && entry.quality != null ? entry.quality : null;
    sleepRange.value = quality === null ? 5 : quality;
    sleepSet.value = quality === null ? "" : "1";
    sleepHours.value = entry && entry.hours != null ? String(Math.round(entry.hours * 100) / 100) : "";
    renderSleep();
  }

  if (sleepRange && weightDate) {
    sleepRange.addEventListener("input", touchSleep);
    sleepRange.addEventListener("pointerdown", touchSleep);
    weightDate.addEventListener("change", syncSleep);
    syncSleep();
  }

  // ---- popups opened from Log today -> back to Log today -------------------
  // Measurements and Creatine for past days open from Log today, and X /
  // Cancel / Save all come back to it. Save reloads the page (?open=today), so
  // what was typed in Log today waits in sessionStorage meanwhile and is put
  // back after the reload.
  var weightModalEl = document.getElementById("weightModal");
  var weightForm = weightModalEl && weightModalEl.querySelector("form");
  var DRAFT_KEY = "wdBodyTodayDraft";

  function openToday() {
    if (window.bootstrap && weightModalEl) bootstrap.Modal.getOrCreateInstance(weightModalEl).show();
  }

  [["measureModal", "measureForm"], ["creatineModal", "creatineForm"]].forEach(function (ids) {
    var modalEl = document.getElementById(ids[0]);
    var form = document.getElementById(ids[1]);
    if (!modalEl || !form || !weightForm) return;
    var saving = false;
    form.addEventListener("submit", function () {
      saving = true;
      var draft = {};
      Array.prototype.forEach.call(weightForm.elements, function (el) {
        if (!el.name) return;
        if (el.type === "radio" || el.type === "checkbox") {
          if (el.checked) draft[el.name] = el.value;
        } else {
          draft[el.name] = el.value;
        }
      });
      try { sessionStorage.setItem(DRAFT_KEY, JSON.stringify(draft)); } catch (e) { /* no storage */ }
    });
    modalEl.addEventListener("hidden.bs.modal", function () {
      if (!saving) openToday();
    });
  });

  if (/[?&]open=today\b/.test(window.location.search)) {
    var draft = null;
    try {
      draft = JSON.parse(sessionStorage.getItem(DRAFT_KEY) || "null");
      sessionStorage.removeItem(DRAFT_KEY);
    } catch (e) { draft = null; }
    if (draft && weightForm) {
      Array.prototype.forEach.call(weightForm.elements, function (el) {
        if (!el.name) return;
        if (el.type === "radio") el.checked = draft[el.name] === el.value;
        else if (el.type === "checkbox") el.checked = draft[el.name] === el.value;
        else if (draft[el.name] !== undefined) el.value = draft[el.name];
      });
      // The custom time field shows only with Custom picked.
      var custom = document.getElementById("tod_custom");
      if (custom && custom.checked) custom.dispatchEvent(new Event("change"));
      renderSleep();
    }
    // A reload or Back should not open it again.
    if (window.history && history.replaceState) {
      history.replaceState(null, "", window.location.pathname);
    }
    openToday();
  }
  var latest = measurements.length ? measurements[measurements.length - 1] : null;

  // ---- Measurements: the figure, its bubbles and the pop-up ----------------
  // A bubble per body part beside the anatomy figure, a line from it to its
  // spot. Gray: the last value before the chosen day. Blue: typed in for that
  // day (with the change since the last one taken the same way - relaxed or
  // flexed). Tapping one opens #measurePop; the form posts the hidden
  // .js-measure / [data-flexed] inputs.
  var FIGURE_W = 820, FIGURE_H = 1562;            // static/pictures/body_anatomy.webp
  var SPOTS = {                                   // [x, y] on the picture, side of the bubble
    neck: [411, 210, "L"], chest: [324, 354, "L"], biceps_left: [207, 456, "L"],
    waist: [312, 576, "L"], thigh_left: [342, 870, "L"], calf_left: [336, 1230, "L"],
    shoulders: [636, 324, "R"], biceps_right: [612, 456, "R"], hips: [528, 720, "R"],
    thigh_right: [477, 870, "R"], calf_right: [483, 1230, "R"],
  };
  var CHIP_W = 76;
  var fieldByName = {};
  data.fields.forEach(function (field) { fieldByName[field.name] = field; });
  measurements.forEach(function (m, i) {
    var flexed = {};
    (data.measurements[i].flexed || []).forEach(function (name) { flexed[name] = true; });
    m.flexed = flexed;
  });

  var measureModalEl = document.getElementById("measureModal");
  var figure = document.getElementById("measureFigure");
  var measureDate = document.getElementById("measureDate");
  var pop = document.getElementById("measurePop");
  var typed = {};                                 // field -> {value, flexed} for the chosen day
  var popField = null;

  function stateOf(flexed) { return flexed ? "flexed" : "relaxed"; }

  // The newest value of `name` from before `day` - taken flexed / relaxed, or
  // either when `flexed` is null. {value, x, flexed} or null.
  function lastBefore(day, name, flexed) {
    for (var i = measurements.length - 1; i >= 0; i--) {
      var m = measurements[i];
      if (m.x >= day || m.values[name] === undefined) continue;
      if (flexed !== null && !!m.flexed[name] !== flexed) continue;
      return { value: m.values[name], x: m.x, flexed: !!m.flexed[name] };
    }
    return null;
  }

  function chosenDay() {
    return measureDate && measureDate.value ? parseDay(measureDate.value) : parseDay(isoToday());
  }

  // What the chosen day already has - saving replaces the whole day, so it
  // starts from that, and only what is changed changes.
  function loadDay() {
    typed = {};
    var day = chosenDay();
    measurements.forEach(function (m) {
      if (m.x !== day) return;
      Object.keys(m.values).forEach(function (name) {
        typed[name] = { value: m.values[name], flexed: !!m.flexed[name] };
      });
    });
  }

  function syncInputs() {
    document.querySelectorAll(".js-measure").forEach(function (input) {
      var entry = typed[input.dataset.field];
      input.value = entry ? number(entry.value) : "";
    });
    document.querySelectorAll("[data-flexed]").forEach(function (input) {
      var entry = typed[input.dataset.flexed];
      input.value = entry && entry.flexed ? "1" : "";
    });
  }

  function signed(diff) {
    diff = Math.round(diff * 10) / 10;
    return (diff > 0 ? "+" : diff < 0 ? "−" : "±") + number(Math.abs(diff));
  }

  function chip(name) {
    var field = fieldByName[name];
    var day = chosenDay();
    var entry = typed[name];
    var button = document.createElement("button");
    button.type = "button";
    button.className = "wd-chip" + (entry ? " filled" : "") + (name === popField ? " active" : "");
    button.dataset.field = name;
    var label = document.createElement("span");
    label.className = "wd-chip-name";
    label.textContent = field.short;
    var value = document.createElement("span");
    value.className = "wd-chip-value";
    var last = lastBefore(day, name, entry ? entry.flexed : null);
    var shown = entry ? entry.value : last ? last.value : null;
    value.textContent = shown === null ? "–" : number(shown);
    var unit = document.createElement("small");
    unit.textContent = " " + field.unit;
    if (shown !== null) value.appendChild(unit);
    if (entry && last) {
      var change = document.createElement("span");
      change.className = "wd-chip-delta";
      change.textContent = signed(entry.value - last.value);
      value.appendChild(change);
    }
    button.appendChild(label);
    button.appendChild(value);
    button.setAttribute("aria-label", field.label + (shown === null ? "" : ", " + number(shown) + " " + field.unit));
    button.addEventListener("click", function () { openPop(name); });
    return button;
  }

  function drawFigure() {
    if (!figure) return;
    var width = figure.clientWidth, height = figure.clientHeight;
    if (!width) return;                           // the popup is still hidden
    var scale = Math.min((width - 2 * CHIP_W - 2) / FIGURE_W, (height - 4) / FIGURE_H);
    var left = (width - FIGURE_W * scale) / 2, top = (height - FIGURE_H * scale) / 2;
    var img = figure.querySelector(".wd-figure-img");
    img.style.width = FIGURE_W * scale + "px";
    img.style.height = FIGURE_H * scale + "px";
    img.style.top = top + "px";
    figure.querySelectorAll(".wd-chip").forEach(function (old) { old.remove(); });
    var lines = "";
    ["L", "R"].forEach(function (side) {
      var names = Object.keys(SPOTS).filter(function (name) { return SPOTS[name][2] === side; });
      names.forEach(function (name, i) {
        var y = 30 + i * (height - 60) / (names.length - 1);
        var spotX = left + SPOTS[name][0] * scale, spotY = top + SPOTS[name][1] * scale;
        var edge = side === "L" ? CHIP_W : width - CHIP_W;
        var on = !!typed[name] || name === popField;
        var colour = on ? "#0d6efd" : "#adb5bd";
        lines += '<line x1="' + edge + '" y1="' + y + '" x2="' + spotX + '" y2="' + spotY +
                 '" stroke="' + colour + '" stroke-width="' + (name === popField ? 1.6 : 1) + '"' +
                 (on ? "" : ' stroke-dasharray="3 2"') + "/>" +
                 '<circle cx="' + spotX + '" cy="' + spotY + '" r="' + (name === popField ? 5 : 3.4) +
                 '" fill="' + colour + '" stroke="#fff" stroke-width="1.2"/>';
        var button = chip(name);
        button.style.top = y + "px";
        button.style[side === "L" ? "left" : "right"] = "0";
        figure.appendChild(button);
      });
    });
    figure.querySelector(".wd-figure-lines").innerHTML = lines;

    var extra = document.getElementById("measureExtra");
    extra.textContent = "";
    var fat = chip("body_fat");
    fat.classList.add("wd-chip-static");
    extra.appendChild(fat);

    var count = Object.keys(typed).length;
    document.getElementById("measureNote").textContent = count
      ? wdT("{count} of {total} measured").replace("{count}", count).replace("{total}", data.fields.length)
      : wdT("Tap a body part. Gray: the last value.");
  }

  // ---- the pop-up for one body part ----
  var popInput = document.getElementById("measurePopInput");

  function popFlexed() {
    var flexedRadio = document.getElementById("popFlexed");
    return !!fieldByName[popField].hint_flexed && flexedRadio.checked;
  }

  function parseTyped(text) {
    text = (text || "").trim().replace(",", ".");
    if (!text) return null;
    return /^[0-9]+(\.[0-9]+)?$/.test(text) ? parseFloat(text) : NaN;
  }

  // Hint, placeholder, change and the last values - for the state picked.
  function refreshPop() {
    var field = fieldByName[popField];
    var flexed = popFlexed();
    var day = chosenDay();
    document.getElementById("measurePopHint").textContent = flexed ? field.hint_flexed : field.hint;
    var same = lastBefore(day, popField, field.hint_flexed ? flexed : null);
    var other = field.hint_flexed ? lastBefore(day, popField, !flexed) : null;
    popInput.placeholder = same ? number(same.value) : "";
    var lastText = "";
    if (same) {
      var when = new Date(same.x);
      lastText = (field.hint_flexed ? (flexed ? wdT("Last flexed") : wdT("Last relaxed")) : wdT("Last")) +
                 ": " + number(same.value) + "\u00a0" + field.unit +
                 " (" + when.getDate() + ".\u00a0" + (when.getMonth() + 1) + ".)";
    } else {
      lastText = field.hint_flexed ? (flexed ? wdT("Never measured flexed") : wdT("Never measured relaxed"))
                                   : wdT("Not measured yet");
    }
    if (other) {
      lastText += " · " + (flexed ? wdT("relaxed") : wdT("flexed")) + "\u00a0" + number(other.value) + "\u00a0" + field.unit;
    }
    document.getElementById("measurePopLast").textContent = lastText;
    var value = parseTyped(popInput.value);
    document.getElementById("measurePopDelta").textContent =
      same && value !== null && !isNaN(value) ? signed(value - same.value) + " " + field.unit : " ";
    popInput.classList.remove("is-invalid");
  }

  function openPop(name) {
    var field = fieldByName[name];
    var last = lastBefore(chosenDay(), name, null);
    var entry = typed[name];
    popField = name;
    document.getElementById("measurePopTitle").textContent = field.short;
    document.getElementById("measurePopUnit").textContent = field.unit;
    var flexable = !!field.hint_flexed;
    document.getElementById("measurePopState").classList.toggle("d-none", !flexable);
    document.getElementById("measurePopFixed").classList.toggle("d-none", flexable || name === "body_fat");
    // Starts as typed for this day, else as it was measured last time.
    var flexed = entry ? entry.flexed : last ? last.flexed : false;
    document.getElementById("popFlexed").checked = flexed;
    document.getElementById("popRelaxed").checked = !flexed;
    popInput.value = entry ? number(entry.value) : "";
    refreshPop();
    pop.classList.remove("d-none");
    drawFigure();
    popInput.focus();
  }

  function closePop() {
    pop.classList.add("d-none");
    popField = null;
    drawFigure();
  }

  if (pop) {
    pop.querySelectorAll("[name=pop_state]").forEach(function (radio) {
      radio.addEventListener("change", refreshPop);
    });
    popInput.addEventListener("input", refreshPop);
    pop.querySelector(".js-pop-ok").addEventListener("click", function () {
      var value = parseTyped(popInput.value);
      if (value !== null && (isNaN(value) || value <= 0)) {
        popInput.classList.add("is-invalid");
        popInput.focus();
        return;
      }
      if (value === null) delete typed[popField];
      else typed[popField] = { value: Math.round(value * 10) / 10, flexed: popFlexed() };
      syncInputs();
      closePop();
    });
    pop.querySelector(".js-pop-clear").addEventListener("click", function () {
      delete typed[popField];
      syncInputs();
      closePop();
    });
    pop.querySelector(".js-pop-close").addEventListener("click", closePop);
    pop.addEventListener("click", function (event) { if (event.target === pop) closePop(); });
    popInput.addEventListener("keydown", function (event) {
      if (event.key === "Enter") {
        event.preventDefault();
        pop.querySelector(".js-pop-ok").click();
      } else if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();                  // only the pop-up, not Measurements
        closePop();
      }
    });
  }

  if (measureModalEl) {
    measureModalEl.addEventListener("shown.bs.modal", function () {
      loadDay();
      syncInputs();
      drawFigure();
    });
    measureModalEl.addEventListener("hidden.bs.modal", function () {
      if (pop) pop.classList.add("d-none");
      popField = null;
    });
    if (measureDate) {
      measureDate.addEventListener("change", function () {
        loadDay();
        syncInputs();
        drawFigure();
      });
    }
    window.addEventListener("resize", drawFigure);
  }

  // ---- measurement tables --------------------------------------------------

  function previousOf(m) {
    var index = measurements.indexOf(m);
    return index > 0 ? measurements.slice(0, index) : [];
  }

  // label | value | change since the last measurement that had this field,
  // taken the same way (a flexed biceps only against a flexed one).
  function measurementTable(m) {
    var before = previousOf(m);
    var table = document.createElement("table");
    table.className = "table table-sm wd-measure-table mb-0";
    var body = document.createElement("tbody");
    data.fields.forEach(function (field) {
      var value = m.values[field.name];
      if (value === undefined) return;
      var flexed = !!m.flexed[field.name];
      var earlier = null;
      for (var i = before.length - 1; i >= 0; i--) {
        if (before[i].values[field.name] !== undefined && !!before[i].flexed[field.name] === flexed) {
          earlier = before[i].values[field.name];
          break;
        }
      }
      var row = document.createElement("tr");
      var label = document.createElement("td");
      label.textContent = field.label;
      var cell = document.createElement("td");
      cell.textContent = number(value) + " " + field.unit;
      var change = document.createElement("td");
      if (earlier !== null) {
        var diff = Math.round((value - earlier) * 10) / 10;
        change.textContent = (diff > 0 ? "+" : diff < 0 ? "−" : "±") + number(Math.abs(diff));
        change.className = diff === 0 ? "wd-delta-none" : "small";
      }
      row.appendChild(label);
      row.appendChild(cell);
      row.appendChild(change);
      body.appendChild(row);
    });
    table.appendChild(body);
    return table;
  }

  function measurementBlock(m, heading) {
    var box = document.createElement("div");
    var title = document.createElement("h3");
    title.className = "h6";
    title.textContent = heading.replace("{date}", formatDay(m.x));
    box.appendChild(title);
    var before = previousOf(m);
    if (before.length) {
      var note = document.createElement("p");
      note.className = "small text-body-secondary mb-1";
      note.textContent = wdT("Change since {date}").replace("{date}", formatDay(before[before.length - 1].x));
      box.appendChild(note);
    }
    box.appendChild(measurementTable(m));
    return box;
  }

  var latestBox = document.getElementById("latestMeasurements");
  if (latestBox && latest) {
    var card = document.createElement("div");
    card.className = "border rounded p-3";
    card.appendChild(measurementBlock(latest, wdT("Latest measurements") + " · {date}"));
    latestBox.appendChild(card);
  }

  // ---- tapped point --------------------------------------------------------

  var modalEl = document.getElementById("detailModal");
  var detailModal = modalEl && window.bootstrap ? new bootstrap.Modal(modalEl) : null;

  function nearestMeasurement(x) {
    var best = null;
    measurements.forEach(function (m) {
      var gap = Math.abs(m.x - x);
      if (gap <= NEAR_DAYS * DAY && (best === null || gap < Math.abs(best.x - x))) best = m;
    });
    return best;
  }

  function showDetail(point) {
    if (!detailModal) return;
    document.getElementById("detailModalLabel").textContent =
      formatDay(point.x) + " · " + number(point.y) + " kg";
    var body = document.getElementById("detailBody");
    body.textContent = "";
    // How it was weighed - only what was recorded.
    var conditions = [
      [wdT("Time of day"), timeText(point) || null],
      [wdT("Fasted"), yesNo(point.fasted)],
      [wdT("After a bowel movement"), yesNo(point.afterBowel)],
      [wdT("Creatine"), creatineDays[point.x] ? wdT("Yes") : null],
      [wdT("Sleep"), sleepText(sleepByDay[point.x])],
    ].filter(function (pair) { return pair[1]; });
    if (conditions.length) {
      var list = document.createElement("table");
      list.className = "table table-sm mb-3";
      var rows = document.createElement("tbody");
      conditions.forEach(function (pair) {
        var row = document.createElement("tr");
        var key = document.createElement("td");
        key.className = "text-body-secondary";
        key.textContent = pair[0];
        var value = document.createElement("td");
        value.className = "text-end";
        value.textContent = pair[1];
        row.appendChild(key);
        row.appendChild(value);
        rows.appendChild(row);
      });
      list.appendChild(rows);
      body.appendChild(list);
    }
    var m = nearestMeasurement(point.x);
    if (m) {
      body.appendChild(measurementBlock(m, wdT("Measurements from {date}")));
    } else {
      var none = document.createElement("p");
      none.className = "text-body-secondary mb-0";
      none.textContent = wdT("No body measurements around this date.");
      body.appendChild(none);
    }
    var weightForm = document.getElementById("deleteWeightForm");
    weightForm.querySelector("[name=id]").value = point.id;
    var measureForm = document.getElementById("deleteMeasureForm");
    measureForm.querySelector("[name=id]").value = m ? m.id : "";
    measureForm.classList.toggle("d-none", !m);
    detailModal.show();
  }

  // ---- chart ---------------------------------------------------------------

  var canvas = document.getElementById("bodyChart");
  var empty = document.getElementById("bodyChartEmpty");
  var period = document.getElementById("bodyPeriod");
  if (!canvas || typeof Chart === "undefined") return;

  // Creatine days: a thin strip at the bottom of the plot, one block per day.
  var creatineStrip = {
    id: "creatineStrip",
    afterDatasetsDraw: function (chart) {
      var area = chart.chartArea;
      var x = chart.scales.x;
      if (!area || !x || !chart.data.datasets[0].data.length) return;
      var ctx = chart.ctx;
      var dayWidth = Math.max(2, x.getPixelForValue(DAY) - x.getPixelForValue(0));
      ctx.save();
      ctx.fillStyle = "#20c997";
      Object.keys(creatineDays).forEach(function (key) {
        var left = x.getPixelForValue(+key) - dayWidth / 2;
        if (left + dayWidth < area.left || left > area.right) return;
        var from = Math.max(left, area.left);
        var to = Math.min(left + dayWidth, area.right);
        ctx.fillRect(from, area.bottom - 6, to - from, 6);
      });
      ctx.restore();
    },
  };

  // The trend: the weight averaged per calendar week (Monday to Sunday), and
  // one straight line fitted through those weekly averages (least squares).
  // Its slope says whether the weight is going up, down, or standing still.
  // Amber, not green or red: those would say "good" or "bad", and which one
  // a rising weight is depends on the goal (bulk or cut); green is also the
  // creatine strip and the measurement diamonds.
  var TREND_COLOUR = "#fd7e14";
  var FLAT_PER_WEEK = 0.1;        // kg a week or less counts as steady

  function weekStart(ms) {
    var d = new Date(ms);
    var back = (d.getDay() + 6) % 7;
    return new Date(d.getFullYear(), d.getMonth(), d.getDate() - back).getTime();
  }

  // {line: [{x, y}, {x, y}], perWeek} - or null with fewer than 2 weeks.
  function trendOf(points) {
    var weeks = {};
    points.forEach(function (p) {
      var key = weekStart(p.x);
      (weeks[key] = weeks[key] || []).push(p);
    });
    var avgs = Object.keys(weeks).map(function (key) {
      var list = weeks[key];
      var sum = function (f) { return list.reduce(function (a, p) { return a + f(p); }, 0); };
      return { x: sum(function (p) { return p.x; }) / list.length, y: sum(function (p) { return p.y; }) / list.length };
    });
    if (avgs.length < 2) return null;
    var n = avgs.length;
    var mx = avgs.reduce(function (a, p) { return a + p.x; }, 0) / n;
    var my = avgs.reduce(function (a, p) { return a + p.y; }, 0) / n;
    var num = 0, den = 0;
    avgs.forEach(function (p) { num += (p.x - mx) * (p.y - my); den += (p.x - mx) * (p.x - mx); });
    if (!den) return null;
    var slope = num / den;                       // kg per ms
    var first = points[0].x, last = points[points.length - 1].x;
    return {
      line: [{ x: first, y: my + slope * (first - mx) }, { x: last, y: my + slope * (last - mx) }],
      perWeek: slope * 7 * DAY,
    };
  }

  var trendText = document.getElementById("bodyTrend");

  var chart = new Chart(canvas, {
    plugins: [creatineStrip],
    type: "line",
    data: {
      datasets: [{
        data: [],
        borderColor: "#0d6efd",
        backgroundColor: "rgba(13, 110, 253, .12)",
        fill: true,
        tension: 0.25,
        pointRadius: function (ctx) { return measuredDays[ctx.raw && ctx.raw.x] ? 7 : 4; },
        pointHoverRadius: 9,
        pointHitRadius: 14,
        pointStyle: function (ctx) { return measuredDays[ctx.raw && ctx.raw.x] ? "rectRot" : "circle"; },
        pointBackgroundColor: function (ctx) { return measuredDays[ctx.raw && ctx.raw.x] ? "#198754" : "#0d6efd"; },
      }, {
        // the weekly-average trend line
        data: [],
        borderColor: TREND_COLOUR,
        borderWidth: 3,
        borderCapStyle: "round",
        fill: false,
        tension: 0,
        pointRadius: 0,
        pointHoverRadius: 0,
        pointHitRadius: 0,
      }],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      parsing: false,
      interaction: { mode: "nearest", intersect: false, axis: "x" },
      scales: {
        x: {
          type: "linear",
          ticks: {
            maxTicksLimit: 6,
            callback: function (value) { return formatDay(value); },
          },
        },
        y: {
          ticks: { callback: function (value) { return number(value) + " kg"; } },
        },
      },
      plugins: {
        legend: { display: false },
        tooltip: {
          filter: function (item) { return item.datasetIndex === 0; },
          callbacks: {
            title: function (items) { return formatDay(items[0].raw.x); },
            label: function (item) {
              var text = number(item.raw.y) + " kg";
              var when = timeText(item.raw);
              if (when) text += " · " + when;
              if (creatineDays[item.raw.x]) text += " · " + wdT("Creatine");
              return measuredDays[item.raw.x] ? text + " · ◆" : text;
            },
          },
        },
      },
      onClick: function (event, elements) {
        var hit = elements.filter(function (el) { return el.datasetIndex === 0; })[0];
        if (hit) showDetail(chart.data.datasets[0].data[hit.index]);
      },
    },
  });

  function draw() {
    var days = period.value === "all" ? null : +period.value;
    var from = days === null ? -Infinity : parseDay(isoToday()) - days * DAY;
    var shown = weights.filter(function (w) { return w.x >= from; });
    chart.data.datasets[0].data = shown;
    var trend = shown.length ? trendOf(shown) : null;
    chart.data.datasets[1].data = trend ? trend.line : [];
    if (trendText) {
      trendText.textContent = "";
      if (trend) {
        var rate = trend.perWeek;
        var verdict = Math.abs(rate) <= FLAT_PER_WEEK ? wdT("Steady")
          : rate > 0 ? wdT("Going up") : wdT("Going down");
        // "+0,2 kg" in the user's decimal separator, bold.
        var amount = (rate > 0 ? "+" : rate < 0 ? "−" : "")
          + Math.abs(rate).toLocaleString(document.documentElement.lang || undefined,
              { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + " kg";
        var strong = document.createElement("strong");
        strong.textContent = amount;
        trendText.append(verdict + " · ", strong, " " + wdT("a week"));
      }
    }
    // One point alone would sit on an axis zero days wide - give it a week
    // either side.
    var x = chart.options.scales.x;
    if (shown.length === 1) {
      x.min = shown[0].x - 7 * DAY;
      x.max = shown[0].x + 7 * DAY;
    } else {
      delete x.min;
      delete x.max;
    }
    chart.update();
    empty.textContent = weights.length
      ? wdT("No weight in this period.")
      : wdT("No weight logged yet. Log your first one above.");
    empty.classList.toggle("d-none", shown.length > 0);
  }

  period.addEventListener("change", draw);

  draw();
})();
