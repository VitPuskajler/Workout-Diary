/* --------------------------------------------------------------------------
   notesEdit.js - room to actually write a note

   The Notes column in the set table is about 97px wide on a phone, roughly
   nine characters. Tapping it lays the field over the Kg / Reps / RPE cells
   of the same row, instead of pushing a whole new row underneath.

   Over them, not instead of them: those cells stay where they are, visible
   to the browser, only covered. The iPhone keyboard's up/down arrows step
   through the fields the browser can see - with the cells hidden, "up" from
   a note skipped this row's RPE and landed in the set above it. Covered,
   "up" goes to RPE, and moving there closes the note.

   It stays exactly one row tall even while open - a long note scrolls
   inside that one row (mouse wheel, or arrow keys once the caret reaches
   the top/bottom line - both native textarea behaviour, no extra JS) rather
   than growing the row and pushing the rest of the table down.

   The field is the real form input the whole time - no separate proxy
   editor - so nothing needs to be copied anywhere before it saves. Tap
   anywhere else on the page (including the Confirm button) and it collapses
   back, and whatever you typed is already sitting in the field to submit.

   The field is never readOnly - a phone's on-screen keyboard only reliably
   appears when focus() happens natively, as the direct and immediate result
   of the user's own tap on an already-editable field. Toggling readOnly off
   and calling focus() ourselves, even one frame later, is a step removed
   from that and phones silently skip the keyboard. So the tap itself is
   what focuses the field (the browser's own doing, always reliable) - this
   script just reacts to that focus to do the visual expand.

   Opt in per field:
     <textarea rows="1" name="notes" data-note ...></textarea>

   Then one line before </body>:
     <script src="{{ url_for('static', filename='js/notesEdit.js') }}"></script>

   If this script fails to load, the cell inputs stay plain editable inputs and
   the page works exactly as it did before.
-------------------------------------------------------------------------- */
(function () {
  "use strict";

  var SEL = "[data-note]";
  var EDGE = "2px solid rgba(13,110,253,.6)";   // the highlight around the open cell

  var field = null;              // the [data-note] textarea currently open, or null
  var notesTd = null;            // its containing <td>

  function injectCss() {
    var css = document.createElement("style");
    css.textContent =
      // the cell field is a button in disguise when closed - it opens the
      // editor. one line tall, no resize grip, no scrollbars: it should read
      // as the single line input it replaced.
      SEL + "{cursor:pointer;resize:none;overflow:hidden;white-space:nowrap;" +
        "height:calc(1.5em + .75rem + 2px);min-height:0;" +
        "padding-top:0;padding-bottom:0;line-height:calc(1.5em + .75rem)}" +
      // Open state: same one-row BOX height as closed - width comes from
      // open() below, not height. But a normal line-height for the actual
      // text, not the closed state's (line-height == box height, to centre
      // one line in it) - inheriting that made every wrapped line sit in its
      // own oversized slot, all gap. Normal line-height packs them close, so
      // part of a second line naturally peeks in - the cue that there's more
      // to scroll to, instead of a dead gap before it.
      //
      // Alignment: writing starts from the left, like any normal text field
      // (overriding the field's own Bootstrap text-center class, which is
      // !important - so this has to be too). The one exception is the
      // generic "..." hint on a genuinely blank note (the brand new set's
      // empty row) - that stays centred, matching the closed state's look.
      //
      // The new set's hint is often real content, not "...": a note logged
      // before. That stays left-aligned like typed text - a plain
      // :placeholder-shown match cannot tell "..." apart from it and centred
      // it too, which put the caret slap in the middle of the old note. The
      // literal [placeholder="..."] match narrows this to the blank-slate
      // case alone.
      SEL + ".wd-note-open{cursor:text;white-space:pre-wrap;overflow-y:auto;" +
        "line-height:1.3;text-align:left!important}" +
      SEL + ".wd-note-open[placeholder=\"...\"]:placeholder-shown{text-align:center!important}" +
      // A logged set's note is in the field itself (value=, to change or add
      // to - see modify_set), not in placeholder= like its Kg / Reps / RPE.
      // Closed, it keeps the placeholder grey of those, as it always looked.
      SEL + ".wd-note-logged:not(.wd-note-open){color:var(--bs-secondary-color)}" +
      SEL + ".wd-note-open{position:absolute;z-index:3;background:#fff;border:" + EDGE + "}" +
      // Open: exactly two lines of text in the box (2 x the 1.3 line-height,
      // plus the field's own padding and border) - not one and a half, which
      // showed a cut-off second line and made the field jump while typing.
      SEL + ".wd-note-open{height:calc(2.6em + .75rem + 2px);padding-top:.375rem;padding-bottom:.375rem}" +
      // Closed: the text is drawn by .wd-note-view (cut at a whole word, then
      // "...") - the field itself stays the tap target, with its text hidden.
      SEL + "[data-wd-view]:not(.wd-note-open){-webkit-text-fill-color:transparent}" +
      SEL + "[data-wd-view]:not(.wd-note-open)::placeholder{-webkit-text-fill-color:transparent}" +
      "td.wd-note-open{position:relative}";
    document.head.appendChild(css);
  }

  function close() {
    if (!field) { return; }

    var closing = field;
    field.classList.remove("wd-note-open");

    ["top", "left", "width"].forEach(function (side) { closing.style[side] = ""; });
    if (notesTd) { notesTd.classList.remove("wd-note-open"); }
    // Back to the note's start: the caret was left at its end, and the one
    // closed line would otherwise show wherever that had scrolled to.
    closing.scrollTop = 0;
    closing.scrollLeft = 0;

    field = null;
    notesTd = null;

    // Explicit: clicking blank page content doesn't itself move focus away
    // from a focused field (nothing else claims it), so without this the
    // keyboard would stay up and the field would stay focused right through
    // its own collapse.
    closing.blur();
    render(closing);
  }


  // ---- the closed field's text: whole words, then "..." ------------------
  // A textarea cannot show "..." where its text is cut, so while it is closed
  // the text is drawn by a div laid over it (pointer-events: none - the tap
  // still lands on the field). The div holds as many whole words as fit the
  // field's width, then "...". Redrawn whenever the field may have changed.
  var canvas = document.createElement("canvas").getContext("2d");

  function fitted(text, font, avail) {
    canvas.font = font;
    var width = function (t) { return canvas.measureText(t).width; };
    if (width(text) <= avail) { return text; }
    var words = text.split(" "), out = "";
    for (var i = 0; i < words.length; i++) {
      var next = out ? out + " " + words[i] : words[i];
      if (width(next + "...") > avail) { break; }
      out = next;
    }
    if (out) { return out + "..."; }
    // not even one whole word fits: cut it by letters
    var cut = words[0];
    while (cut.length > 1 && width(cut + "...") > avail) { cut = cut.slice(0, -1); }
    return cut + "...";
  }

  function render(f) {
    var td = f.closest && f.closest("td");
    if (!td) { return; }
    var v = f._wdView;
    if (!v) {
      v = document.createElement("div");
      v.className = "wd-note-view";
      v.setAttribute("aria-hidden", "true");
      if (getComputedStyle(td).position === "static") { td.style.position = "relative"; }
      td.appendChild(v);
      f._wdView = v;
      f.setAttribute("data-wd-view", "");
    }
    var box = f.getBoundingClientRect();
    if (f.classList.contains("wd-note-open") || !box.width) { v.style.display = "none"; return; }
    var cell = td.getBoundingClientRect(), cs = getComputedStyle(f);
    var empty = !f.value;
    var text = (empty ? (f.getAttribute("placeholder") || "") : f.value).replace(/\s+/g, " ").trim();
    var padL = parseFloat(cs.paddingLeft) || 0, padR = parseFloat(cs.paddingRight) || 0;
    var avail = box.width - padL - padR - 2;
    var font = cs.fontStyle + " " + cs.fontWeight + " " + cs.fontSize + " " + cs.fontFamily;
    var st = v.style;
    st.cssText = "position:absolute;pointer-events:none;overflow:hidden;white-space:nowrap;box-sizing:border-box;z-index:1;" +
      "left:" + (box.left - cell.left) + "px;top:" + (box.top - cell.top) + "px;" +
      "width:" + box.width + "px;height:" + box.height + "px;" +
      "padding:0 " + padR + "px 0 " + padL + "px;text-align:" + cs.textAlign + ";" +
      // the font shorthand resets line-height, so it comes last
      "font:" + font + ";line-height:" + box.height + "px;" +
      "color:" + (empty ? getComputedStyle(f, "::placeholder").color : cs.color) + ";";
    v.textContent = fitted(text, font, avail);
  }

  function renderAll() {
    var all = document.querySelectorAll(SEL);
    for (var i = 0; i < all.length; i++) { render(all[i]); }
  }
  window.wdNoteRender = render;   // for code that sets a field's value itself

  var scanQueued = false;
  function scan() {
    if (scanQueued) { return; }
    scanQueued = true;
    requestAnimationFrame(function () { scanQueued = false; renderAll(); });
  }

  function open(input) {
    if (field === input) { return; }
    close();

    var row = input.closest("tr");
    var td = input.closest("td");
    if (!row || !td) { return; }

    // From the row's first cell (Kg) to the Notes cell's right edge, inside
    // the same padding the closed field has - measured before it moves.
    var first = row.cells[0].getBoundingClientRect();
    var box = input.getBoundingClientRect();
    var cell = td.getBoundingClientRect();
    var pad = box.left - cell.left;

    td.classList.add("wd-note-open");
    input.classList.add("wd-note-open");
    // The open field is taller than the closed one (two lines): centred on it.
    input.style.top = (box.top - cell.top + (box.height - input.offsetHeight) / 2) + "px";
    input.style.left = (first.left - cell.left + pad) + "px";
    input.style.width = (box.right - first.left - pad) + "px";

    field = input;
    notesTd = td;

    // The closed field is one clipped, unwrapped line showing maybe the
    // first ten characters - a tap on it lands the caret wherever that
    // narrow strip happens to map to (usually mid-word, in whatever the
    // first couple of words are), which has nothing to do with where the
    // user actually wants to write. End of the note is the predictable,
    // useful spot - ready to keep writing, like re-opening any note.
    //
    // Deferred a frame: set immediately, it would still be positioned
    // against the OLD narrow single-line layout, an instant before the
    // lay-over above widens it - the browser doesn't recompute
    // where that caret renders just because the layout changed under it.
    // One frame later, the wider layout has settled and it renders correctly.
    var pos = input.value.length;
    requestAnimationFrame(function () {
      if (field === input) { input.setSelectionRange(pos, pos); }
    });
  }

  function isOutside(target) {
    return !(notesTd && notesTd.contains(target));
  }

  function start() {
    injectCss();

    // The field is a real, always-editable textarea - see the file header
    // for why. Focusing it (tap, or Tab) is what opens it.
    document.addEventListener("focusin", function (e) {
      if (e.target.matches && e.target.matches(SEL)) { open(e.target); return; }
      if (isOutside(e.target)) { close(); }
    });

    // Tapping blank page content doesn't move focus by itself (see close()),
    // so closing on an outside click needs its own listener - this is also
    // what makes hitting Confirm collapse the field (it's outside, too; the
    // value is already live in the field, so the submit that follows saves
    // it same as always).
    document.addEventListener("click", function (e) {
      if (isOutside(e.target)) { close(); }
    });

    // The open field is placed in pixels over its row - turning the phone
    // changes the row, so it closes rather than sit in the wrong place.
    window.addEventListener("orientationchange", close);

    // Fields arrive with every swap of the page; widths change with the
    // window and once the fonts are in.
    renderAll();
    new MutationObserver(scan).observe(document.body, { childList: true, subtree: true });
    window.addEventListener("resize", scan);
    window.addEventListener("load", scan);
    document.addEventListener("wd-swapped", scan);
    if (document.fonts && document.fonts.ready) { document.fonts.ready.then(scan); }

    // Enter must make a newline while typing a note, not reach the page's
    // Enter-triggers-Confirm binding (bound on document, see
    // training_session.html) - a note field only ever has focus while open,
    // so any keydown reaching it here is mid-edit. Escape closes it.
    document.addEventListener("keydown", function (e) {
      if (!e.target.matches || !e.target.matches(SEL)) { return; }
      if (e.key === "Enter") { e.stopPropagation(); }
      else if (e.key === "Escape") { e.stopPropagation(); close(); }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
