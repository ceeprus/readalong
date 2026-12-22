"use strict";
const TOKEN = document.querySelector('meta[name="token"]').content;
const $ = (s) => document.querySelector(s);
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");
const SPEEDS = [0.5, 0.75, 0.9, 1, 1.1, 1.15, 1.25, 1.5, 1.75, 2, 2.5, 3];

const reportError = (message) => fetch("/api/log", { method: "POST", headers: { "X-Token": TOKEN, "Content-Type": "application/json" },
  body: JSON.stringify({ message }) }).catch(() => {});
window.addEventListener("error", (e) => reportError(`${e.message} at ${e.filename}:${e.lineno}:${e.colno}`));
window.addEventListener("unhandledrejection", (e) => reportError("unhandled: " + (e.reason?.stack || e.reason)));

const S = {
  lib: null, version: -1, job: { state: "idle" },
  book: null, ch: 0, cues: [], spans: [], now: -1, follow: true,
  settings: { text_size: 20, speed: 1, lang: "" }, inApp: false,
};

// ---------- helpers ----------
async function api(path, opts = {}) {
  const res = await fetch("/api" + path, {
    method: opts.method || "GET",
    headers: { "X-Token": TOKEN, ...(opts.body ? { "Content-Type": opts.body instanceof Blob ? opts.body.type : "application/json" } : {}) },
    body: opts.body instanceof Blob ? opts.body : opts.body ? JSON.stringify(opts.body) : undefined,
  });
  let data = {};
  try { data = await res.json(); } catch { /* empty body */ }
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}

function el(tag, props = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v === true) n.setAttribute(k, "");
    else if (v !== false && v != null) n.setAttribute(k, v);
  }
  n.append(...kids.flat().filter((k) => k != null && k !== false));
  return n;
}
const icon = (id) => { const s = document.createElementNS("http://www.w3.org/2000/svg", "svg"); s.innerHTML = `<use href="#i-${id}"/>`; s.setAttribute("aria-hidden", "true"); return s; };

function fmt(sec) {
  if (!isFinite(sec) || sec < 0) sec = 0;
  sec = Math.floor(sec);
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
}
function fmtEta(sec) {
  if (sec == null) return "";
  if (sec < 60) return "under a minute left";
  const m = Math.round(sec / 60);
  return m < 60 ? `about ${m} min left` : `about ${Math.floor(m / 60)} h ${m % 60} min left`;
}
function fmtSize(bytes) {
  if (!bytes) return "0 MB";
  return bytes >= 1e9 ? (bytes / 1e9).toFixed(2) + " GB" : Math.max(1, Math.round(bytes / 1e6)) + " MB";
}
function fmtLength(sec) {
  const m = Math.round((sec || 0) / 60);
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`;
}
// Each chapter remembers its own progress, so nothing done to one chapter changes another.
const chapterRead = (b, i) => !!(b.read || {})[i];
function chapterDone(b, i) {
  const c = b.chapters[i];
  return chapterRead(b, i) ? 1 : c?.dur ? Math.min(1, ((b.progress || {})[i] || 0) / c.dur) : 0;
}
function bookProgress(b) {
  if (!b.dur) return 0;
  return b.chapters.reduce((sum, c) => sum + chapterDone(b, c.i) * (c.dur || 0), 0) / b.dur;
}
// Not listened: forgets the progress of those chapters. The one that is open also goes back to its start.
async function unlisten(chs) {
  if (chs.includes(S.ch)) {
    audio.currentTime = 0;
    syncText(true); updateTime();
    savedAt = { chapter: S.ch, time: 0 };
    S.book.position = { ...savedAt };
    await api(`/books/${S.book.id}/position`, { method: "POST", body: savedAt }).catch(() => {});
  }
  await markRead(chs, false);
}
async function markRead(chs, read) {
  if (!chs.length) return;
  try {
    const r = await api(`/books/${S.book.id}/read`, { method: "POST", body: { chapters: chs, read } });
    if (S.book) Object.assign(S.book, { read: r.read, progress: r.progress });
    if (S.book) renderChapters();
  } catch (e) { toast(e.message, "error"); }
}
// Live progress for the chapter being played, without rebuilding the list.
function updateChapterBar() {
  const bar = $("#chapter-list")?.children[S.ch]?.querySelector(".ch-bar i");
  if (bar && S.book) bar.style.setProperty("--p", chapterDone(S.book, S.ch) * 100 + "%");
}
const coverUrl = (bid, i) => `/api/books/${bid}/cover/${i}?t=${encodeURIComponent(TOKEN)}`;
// The picture for a whole book: the user's own, else the one from its audio files.
const bookCover = (b) => b.own_cover ? `/api/books/${b.id}/cover?v=${b.own_cover}&t=${encodeURIComponent(TOKEN)}` : b.cover != null ? coverUrl(b.id, b.cover) : null;
const prettyName = (stem) => stem.replace(/[_]+/g, " ").replace(/\s+/g, " ").trim();

function toast(msg, kind = "info", ms = 4500, action = null) {
  const close = () => { t.classList.add("leaving"); setTimeout(() => t.remove(), 220); };
  const t = el("div", { class: "toast " + kind }, el("span", {}, msg),
    action ? el("span", { class: "toast-actions" },
      el("button", { class: "btn primary small-btn", onclick: () => { close(); action.run(); } }, action.label),
      action.other === null ? null : el("button", { class: "btn ghost small-btn", onclick: close }, "Later")) : null);
  $("#toasts").append(t);
  if (ms) setTimeout(close, ms);
  return t;
}

function confirmBox(title, text, yes) {
  const d = $("#confirm");
  $("#confirm-title").textContent = title;
  $("#confirm-text").textContent = text;
  $("#confirm-yes").textContent = yes;
  d.returnValue = "";
  d.showModal();
  return new Promise((r) => d.addEventListener("close", () => r(d.returnValue === "yes"), { once: true }));
}

function showView(id) {
  for (const v of document.querySelectorAll(".view")) {
    const on = v.id === id;
    if (on && v.hidden) {
      v.hidden = false;
      v.classList.remove("entering");
      void v.offsetWidth; // restart the entrance if switching quickly
      v.classList.add("entering");
    } else if (!on) v.hidden = true;
  }
}

// ---------- library ----------
async function loadLibrary() {
  const data = await api("/library");
  S.lib = data.books;
  S.version = data.version;
  // keep a text size the user just changed but that is not saved yet
  const local = S.settings;
  S.settings = { ...data.settings };
  // keep changes the user just made but that are not saved yet
  if (setTextSize.t) S.settings.text_size = local.text_size;
  if (saveVolume.t) Object.assign(S.settings, { volume: local.volume, muted: local.muted });
  S.inApp = data.in_app;
  S.langs = data.langs;
  S.translateLangs = data.translate_langs;
  S.problems = data.problems;
  S.stats = data.stats;
  S.saved = data.saved;
  applyTextSize();
  renderLibrary();
}

function jobFor(bookId) {
  const j = S.job;
  if (j.book_id === bookId && j.state !== "idle") return j;
  if ((j.queue || []).includes(bookId)) return { state: "queued" };
  return null;
}

function jobLine(j, withChapter = true) {
  if (j.state === "queued") return ["Waiting for the current book to finish", ""];
  if (j.state === "downloading") return ["Downloading the speech model (1.6 GB, first time only)", ""];
  if (j.state === "loading") return ["Starting the speech engine", ""];
  if (j.state === "error") return [j.message || "Something went wrong", ""];
  const pct = j.overall > 0 && j.overall < 0.01 ? "<1" : Math.floor((j.overall || 0) * 100);
  const left = `${j.total - j.done} of ${j.total} chapters left`;
  return [withChapter ? `Making text: ${prettyName(j.chapter || "")}` : left, `${pct}%${j.eta != null ? " · " + fmtEta(j.eta) : ""}`];
}

function progressBar(j) {
  const indeterminate = ["downloading", "loading", "queued"].includes(j.state);
  const fill = el("div", { class: "bar-fill" });
  if (!indeterminate) fill.style.transform = `scaleX(${j.overall || 0})`;
  return el("div", { class: "bar-track" + (indeterminate ? " indeterminate" : ""), role: "progressbar",
    "aria-valuemin": 0, "aria-valuemax": 100, ...(indeterminate ? {} : { "aria-valuenow": Math.floor((j.overall || 0) * 100) }) }, fill);
}

function renderLibrary() {
  $("#lib-loading").hidden = true;
  const list = $("#books");
  const focused = document.activeElement?.dataset?.focusKey;
  list.replaceChildren();
  const empty = S.lib.length === 0;
  $("#empty").hidden = !empty;
  $("#books").hidden = empty;
  $("#add-book").hidden = empty; // the empty state carries its own button
  $(".path-link").hidden = empty;

  for (const b of S.lib) {
    const total = b.chapters.length;
    const missing = total - b.with_text;
    const j = jobFor(b.id);
    const pos = b.position;
    const meta = [];
    if (!b.exists) meta.push(el("span", { class: "warn" }, "Folder not found: " + b.path));
    else if (!total) meta.push(el("span", { class: "warn" }, "No audio files in this folder any more"));
    else {
      meta.push(`${total} chapter${total === 1 ? "" : "s"} · ${fmtLength(b.dur)} · ${fmtSize(b.size)} · `);
      meta.push(missing === 0 ? "text ready" : b.with_text === 0 ? "no text yet" : `text for ${b.with_text} of ${total}`);
      if (pos && b.chapters[pos.chapter]) meta.push(" · ", el("span", { class: "resume" }, `Stopped at ${b.chapters[pos.chapter].name}, ${fmt(pos.time)}`));
      const bad = S.job.failed?.[b.id];
      if (bad?.length) meta.push(" · ", el("span", { class: "warn", title: bad.join(", ") },
        `${bad.length === 1 ? bad[0] : bad.length + " chapters"} couldn't be read`));
    }

    const actions = [];
    if (b.exists && j && j.state !== "error") {
      actions.push(el("button", { class: "btn ghost", "data-focus-key": "cancel-" + b.id, onclick: () => cancelJob(b.id) }, icon("x"), "Stop"));
    } else if (b.exists && missing > 0) {
      actions.push(el("button", { class: "btn" + (b.with_text ? "" : " primary"), "data-focus-key": "make-" + b.id, onclick: () => startJob(b.id) },
        icon("text"), b.with_text ? `Make text for ${missing} more` : "Make text"));
    }
    if (b.exists && total && (b.with_text > 0 || missing === 0)) {
      actions.push(el("button", { class: "btn primary", "data-focus-key": "open-" + b.id, onclick: () => openBook(b.id) }, icon("play"), pos ? "Resume" : "Listen"));
    } else if (b.exists && total) {
      actions.push(el("button", { class: "btn", "data-focus-key": "open-" + b.id, onclick: () => openBook(b.id) }, icon("play"), "Listen"));
    }
    if (b.exists) actions.push(el("button", { class: "btn icon ghost", "aria-label": `Show ${b.title} in Explorer`, title: "Show in Explorer", "data-focus-key": "dir-" + b.id,
      onclick: () => api("/reveal", { method: "POST", body: { book_id: b.id } }).catch((e) => toast(e.message, "error")) }, icon("folder")));
    actions.push(el("button", { class: "btn icon ghost", "aria-label": `More for ${b.title}`, "aria-haspopup": "menu", title: "More", "data-focus-key": "rm-" + b.id,
      onclick: (e) => {
        const r = e.currentTarget.getBoundingClientRect();
        openMenu([
          { info: b.path },
          { icon: "copy", label: "Copy folder path", run: () => copyText(b.path) },
          b.exists ? { icon: "folder", label: "Show in Explorer", run: () => api("/reveal", { method: "POST", body: { book_id: b.id } }).catch((er) => toast(er.message, "error")) } : null,
          { sep: true },
          { icon: "image", label: b.own_cover ? "Change the cover picture…" : "Choose a cover picture…", run: () => pickCover(b) },
          b.own_cover ? { icon: "reset", label: "Remove my cover picture", run: () => saveCover(b, null) } : null,
          { sep: true },
          { icon: "trash", label: "Remove from library…", danger: true, run: () => removeBook(b) },
        ], r.right - 240, r.bottom + 4, { returnFocus: e.currentTarget });
      } }, icon("down")));

    const progress = bookProgress(b);
    const pic = S.settings.covers !== false && (b.own_cover || b.exists) ? bookCover(b) : null;
    const row = el("li", { class: "book" + (b.exists ? "" : " missing") + (pic ? " with-pic" : "") },
      pic ? el("img", { class: "book-pic", alt: "", src: pic }) : null,
      el("div", { class: "book-main" },
        el("button", { class: "book-title", disabled: !b.exists || !total, "data-focus-key": "title-" + b.id, onclick: () => openBook(b.id) }, b.title),
        el("p", { class: "book-meta" }, meta)),
      el("div", { class: "book-actions" }, actions),
      progress > 0 ? el("div", { class: "book-progress", role: "progressbar", "aria-label": "Listened", "aria-valuemin": 0, "aria-valuemax": 100,
        "aria-valuenow": Math.round(progress * 100), title: `${Math.round(progress * 100)}% listened` }, el("i", { style: `--p:${progress * 100}%` })) : null);

    if (j) {
      const [left, right] = jobLine(j);
      row.append(el("div", { class: "job" },
        el("div", { class: "job-text" }, el("span", { class: j.state === "error" ? "err" : "" }, left), el("span", {}, right)),
        j.state === "error" ? null : progressBar(j)));
    }
    list.append(row);
  }
  if (focused) {
    // a button can turn into its counterpart (Make text <-> Stop); keep focus on the same row
    const [kind, ...rest] = focused.split("-");
    const id = rest.join("-");
    const byKey = (k) => list.querySelector(`[data-focus-key="${k}"]`);
    const target = byKey(focused) || byKey(`${{ make: "cancel", cancel: "make" }[kind]}-${id}`) || byKey(`open-${id}`);
    (target || (document.activeElement === document.body ? list.querySelector(".book-title") || $("#add-book-empty") : null))?.focus();
  }
}

// Update only the progress numbers in place, so the bar animates instead of being rebuilt.
function patchProgress() {
  const j = S.job;
  if (!$("#library").hidden && j.book_id && j.state === "running") {
    const idx = S.lib?.findIndex((b) => b.id === j.book_id);
    const row = idx >= 0 ? $("#books").children[idx] : null;
    const fill = row?.querySelector(".bar-track:not(.indeterminate) .bar-fill");
    if (fill) {
      const [left, right] = jobLine(j);
      fill.style.transform = `scaleX(${j.overall || 0})`;
      fill.parentElement.setAttribute("aria-valuenow", Math.floor((j.overall || 0) * 100));
      const spans = row.querySelectorAll(".job-text span");
      spans[0].textContent = left; spans[1].textContent = right;
      return true;
    }
    return false;
  }
  return !$("#library").hidden ? !j.book_id : true;
}

async function addPath(path) {
  try {
    const { book, existed } = await api("/books", { method: "POST", body: { path } });
    await loadLibrary();
    toast(existed ? `${book.title} is already in your library` : `Added ${book.title}`);
    return true;
  } catch (e) { toast(e.message, "error"); return false; }
}

async function addBook() {
  if (!S.inApp) return showPathForm();
  try {
    const r = await api("/pick-folder", { method: "POST" });
    if (r.unsupported) return showPathForm();
    if (r.book) { await loadLibrary(); toast(r.existed ? `${r.book.title} is already in your library` : `Added ${r.book.title}`); }
  } catch (e) { toast(e.message, "error"); }
}

function showPathForm() {
  $("#path-form").hidden = false;
  $("#path-input").focus();
}

// ---------- own cover picture ----------
function pickCover(b) {
  const input = $("#cover-file");
  input.value = ""; // choosing the same file again must still count
  input.onchange = async () => {
    const file = input.files[0];
    if (!file) return;
    let bmp;
    try { bmp = await createImageBitmap(file); } catch { return toast("That file can't be opened as a picture. Use a JPG, PNG or WebP.", "error"); }
    const k = Math.min(1, 800 / Math.max(bmp.width, bmp.height)); // shown at 200 px at most, so 800 stays sharp
    const c = el("canvas", { width: Math.max(1, Math.round(bmp.width * k)), height: Math.max(1, Math.round(bmp.height * k)) });
    const g = c.getContext("2d");
    g.fillStyle = "#fff"; // see-through pictures get a white background
    g.fillRect(0, 0, c.width, c.height);
    g.drawImage(bmp, 0, 0, c.width, c.height);
    c.toBlob((jpg) => saveCover(b, jpg), "image/jpeg", 0.9);
  };
  input.click();
}
async function saveCover(b, jpg) {
  try {
    await api(`/books/${b.id}/cover`, jpg ? { method: "POST", body: jpg } : { method: "DELETE" });
    if (jpg && S.settings.covers === false) await saveSetting({ covers: true }); // they want to see it
    await loadLibrary();
    toast(jpg ? "Cover picture saved" : "Cover picture removed");
  } catch (e) { toast(e.message, "error"); }
}

async function removeBook(b) {
  const ok = await confirmBox(`Remove ${b.title}?`, "It leaves the library. The audio files and their text stay on your disk.", "Remove");
  if (!ok) return;
  if (S.book?.id === b.id) closeBook(); // it may still be playing
  const idx = S.lib.findIndex((x) => x.id === b.id);
  try { await api("/books/" + b.id, { method: "DELETE" }); await loadLibrary(); }
  catch (e) { return toast(e.message, "error"); }
  // focus the row that took its place, or the add button when the library is now empty
  const next = $("#books").children[Math.min(idx, $("#books").children.length - 1)];
  (next?.querySelector(".book-title") || $("#add-book-empty")).focus();
}

async function startJob(id) {
  try {
    S.job = await api(`/books/${id}/transcribe`, { method: "POST" });
    refreshJobViews(true);
    if (!$("#player").hidden) $("#play").focus(); // the button that was clicked is gone from the page
    pollSoon();
  }
  catch (e) { toast(e.message, "error"); }
}
async function cancelJob(id) {
  try { S.job = await api("/jobs/cancel", { method: "POST", body: { book_id: id } }); refreshJobViews(true); }
  catch (e) { toast(e.message, "error"); }
}

// ---------- updates ----------
let updateToldFor = "";
function updateLine(u) {
  if (!u) return "";
  return {
    checking: "Checking for updates…",
    current: `Readalong ${u.current} is up to date.`,
    available: `Version ${u.latest} is available (you have ${u.current}).`,
    waiting: `Version ${u.latest} installs when the text being made is done.`,
    installing: `Installing version ${u.latest}…`,
    ready: `Version ${u.latest} is installed. Restart Readalong to use it.`,
    error: u.message || "Couldn't check for updates.",
  }[u.state] || `Readalong ${u.current}`;
}
function showUpdate(u) {
  S.update = u;
  if ($("#settings").open) renderUpdate();
  if (u?.state === "ready" && updateToldFor !== u.latest) {
    updateToldFor = u.latest;
    toast(`Readalong ${u.latest} is installed.`, "info", 0, { label: "Restart now", run: restartApp });
  }
}
function renderUpdate() {
  const u = S.update || {};
  $("#update-line").textContent = updateLine(u) || "";
  const b = $("#update-btn");
  b.textContent = u.state === "available" ? "Install now" : u.state === "ready" ? "Restart now" : "Check for updates";
  b.disabled = ["checking", "waiting", "installing"].includes(u.state);
}
async function restartApp() {
  savePosition(true);
  try { await api("/restart", { method: "POST" }); } catch (e) { toast(e.message, "error"); }
}
async function updateButton() {
  const u = S.update || {};
  try {
    if (u.state === "ready") return restartApp();
    S.update = await api(u.state === "available" ? "/update/install" : "/update/check", { method: "POST" });
  } catch (e) { S.update = { ...u, state: "error", message: e.message }; }
  renderUpdate();
  pollSoon();
}

// ---------- job polling ----------
let pollTimer = null;
let lastJobKey = "";
async function poll() {
  clearTimeout(pollTimer);
  try {
    const j = await api("/jobs");
    const key = [j.state, j.book_id, (j.queue || []).join(), j.message].join("|");
    const changedShape = key !== lastJobKey;
    lastJobKey = key;
    S.job = j;
    showUpdate(j.update);
    if (j.version !== S.version) {
      await loadLibrary();
      if (S.book) await refreshBook();
    } else {
      refreshJobViews(changedShape);
    }
  } catch { /* server gone while closing */ }
  const busy = S.job.state !== "idle" && S.job.state !== "error";
  pollTimer = setTimeout(poll, document.hidden ? 5000 : busy ? 700 : 2500);
}
function pollSoon() { clearTimeout(pollTimer); pollTimer = setTimeout(poll, 150); }

function refreshJobViews(rebuild) {
  if (S.lib && !$("#library").hidden && (rebuild || !patchProgress())) renderLibrary();
  if (S.book) renderChapterJob();
}

// ---------- player ----------
const audio = $("#audio");
let loadSeq = 0;
const isNarrow = () => matchMedia("(max-width: 860px)").matches;

async function openBook(id, startCh, startTime) {
  if (S.book?.id === id) { // still playing while the library was open: just go back to it
    showView("player");
    showMini();
    renderChapters();
    resumeFollowing();
    syncText(true);
    return $("#play").focus();
  }
  if (S.book) closeBook();
  try {
    S.book = await api("/books/" + id);
  } catch (e) { return toast(e.message, "error"); }
  if (!S.book.chapters.length) return toast("This folder has no audio files any more.", "error");
  const pos = S.book.position;
  const ch = startCh ?? (pos && pos.chapter < S.book.chapters.length ? pos.chapter : 0);
  const t = startTime ?? (pos && ch === pos.chapter ? pos.time : 0);
  $("#book-title").textContent = S.book.title;
  showTab("chapters", false, false);
  S.trChapter = false; clearChapterTranslation(); $("#tr-chapter").setAttribute("aria-pressed", "false");
  $("#search-input").value = ""; $("#search-list").replaceChildren(); $("#search-count").textContent = "";
  renderChapters();
  showView("player");
  if (isNarrow()) setChaptersOpen(false);
  savedAt = { chapter: ch, time: t };
  await loadChapter(ch, t, false);
  $("#play").focus();
}

async function refreshBook() {
  if (!S.book) return;
  const id = S.book.id;
  let fresh;
  try { fresh = await api("/books/" + id); } catch (e) {
    if (S.book?.id !== id) return;
    if (/not found/i.test(e.message)) { toast("This book was removed from the library.", "error"); closeBook(); showView("library"); loadLibrary().catch(() => {}); }
    return;
  }
  if (S.book?.id !== id) return; // left the book while waiting
  const hadText = S.book.chapters[S.ch]?.has_text;
  S.book = fresh;
  renderChapters();
  if (!hadText && fresh.chapters[S.ch]?.has_text) await loadText(S.ch);
}

function renderChapters() {
  const list = $("#chapter-list");
  const allReady = S.book.chapters.every((c) => c.has_text); // ticks only mean something while some are missing
  const covers = S.settings.covers !== false;
  const pics = covers && S.book.chapter_covers; // a picture per chapter only when they differ
  const bc = $("#book-cover");
  const big = covers && (S.book.own_cover || !S.book.chapter_covers) ? bookCover(S.book) : null;
  bc.hidden = !big;
  if (big) bc.src = big;
  list.replaceChildren(...S.book.chapters.map((c) =>
    el("li", {}, el("button", { class: "chapter", "aria-current": c.i === S.ch ? "true" : "false",
      onclick: () => {
        if (isNarrow()) { setChaptersOpen(false); $("#play").focus(); } // the drawer closes, so move focus out of it
        loadChapter(c.i, 0, !audio.paused);
      } },
      el("span", { class: "num" }, String(c.i + 1)),
      pics && c.cover ? el("img", { class: "ch-pic", alt: "", loading: "lazy", src: coverUrl(S.book.id, c.i) }) : null,
      el("span", { class: "name" }, prettyName(c.name), c.tag ? el("small", {}, c.tag) : null),
      el("span", { class: "ch-len" }, c.dur ? fmt(c.dur) : ""),
      allReady ? null : el("span", { class: "state", title: c.has_text ? "Has text" : "No text yet" }, c.has_text ? icon("check") : "no text"),
      el("span", { class: "ch-bar", "aria-hidden": "true" }, el("i", { style: `--p:${chapterDone(S.book, c.i) * 100}%` }))))));
  renderChapterJob();
}

function renderChapterJob() {
  const box = $("#chapter-job");
  const j = jobFor(S.book.id);
  box.hidden = !j;
  if (!j) {
    if ($("#reader .notext")) renderNoText(); // job ended or was stopped: offer the button again
    return;
  }
  const [left, right] = jobLine(j, false);
  box.replaceChildren(el("div", {}, left + (right ? " · " + right : "")), j.state === "error" ? null : progressBar(j));
  const nt = $("#reader .notext");
  if (nt) renderNoText();
}

async function loadChapter(i, t = 0, play = true) {
  if (!S.book || i < 0 || i >= S.book.chapters.length) return;
  savePosition();
  S.ch = i;
  S.startAt = t;
  const c = S.book.chapters[i];
  for (const b of document.querySelectorAll(".chapter")) b.setAttribute("aria-current", b.parentElement === $("#chapter-list").children[i] ? "true" : "false");
  $("#chapter-list").children[i]?.scrollIntoView({ block: "nearest" });
  $("#chapter-title").textContent = `Chapter ${i + 1} of ${S.book.chapters.length} · ${prettyName(c.name)}`;
  $("#prev").disabled = i === 0;
  $("#next").disabled = i === S.book.chapters.length - 1;
  audio.src = `/api/books/${S.book.id}/audio/${i}?t=${encodeURIComponent(TOKEN)}`;
  audio.playbackRate = S.settings.speed || 1;
  const seq = ++loadSeq; // a quick chapter switch must not apply the previous chapter's resume time
  audio.addEventListener("loadedmetadata", () => {
    if (seq !== loadSeq) return;
    // saved at the very end of a chapter: resume at the start of the next one instead of replaying
    if (t > 0 && t >= audio.duration - 1 && i < S.book.chapters.length - 1) return loadChapter(i + 1, 0, false);
    if (t > 0 && t < audio.duration - 1) audio.currentTime = t;
    updateTime();
  }, { once: true });
  setMediaSession();
  showMini();
  loadPauses(i);
  await loadText(i);
  if (play) audio.play().catch(() => {});
}

async function loadText(i) {
  const reader = $("#reader");
  S.cues = []; S.spans = []; S.now = -1; S.follow = true; S.para = null; S.words = null; markWord(null); wordStatus("");
  $("#tr-pop").hidden = true; $("#ctx").hidden = true; // the text they pointed at is gone
  $("#follow").hidden = true;
  const bid = S.book.id;
  const moved = () => S.book?.id !== bid || i !== S.ch; // went somewhere else while loading
  let data = { cues: null };
  reader.replaceChildren(el("p", { class: "loading-line", role: "status" }, "Loading the text…"));
  try { data = await api(`/books/${S.book.id}/text/${i}`); } catch (e) {
    if (!moved()) reader.replaceChildren(el("p", { class: "loading-line", role: "alert" }, "Couldn't load this chapter's text: " + e.message));
    return;
  }
  if (moved()) return;
  if (!data.cues) return renderNoText();
  if (!data.cues.length) { // text was made, but nobody speaks (music, silence)
    return reader.replaceChildren(el("p", { class: "loading-line" }, "No speech was found in this chapter. You can still listen to it."));
  }
  S.cues = data.cues;
  const frag = document.createDocumentFragment();
  frag.append(el("h2", {}, prettyName(S.book.chapters[i].name)));
  let p = el("p");
  let words = 0;
  data.cues.forEach((c, n) => {
    // Narrators rarely pause long, so paragraphs come from sentence ends: break after a sentence once
    // ~30 words have built up and the reader takes a breath, or at the latest after ~60 words.
    const prev = data.cues[n - 1];
    const sentenceEnd = prev && /[.?!]["')\]]?$/.test(prev.t);
    // stretches the speech model left unpunctuated still break, at ~90 words
    if (prev && ((sentenceEnd && ((words >= 30 && c.s - prev.e >= 0.25) || words >= 60)) || words >= 90)) {
      frag.append(p); p = el("p"); words = 0;
    }
    const span = el("span", { class: "cue", "data-i": n }, c.t);
    S.spans.push(span);
    p.append(span, " ");
    words += c.t.split(/\s+/).length;
  });
  frag.append(p);
  reader.replaceChildren(frag);
  paintHighlights();
  loadWords(i);
  if (S.trChapter) translateChapter();
  quietScroll(() => { reader.scrollTop = 0; });
  syncText(true);
}

function renderNoText() {
  const j = jobFor(S.book.id);
  const reader = $("#reader");
  const kids = [el("h2", {}, "No text for this chapter yet")];
  if (j && j.state !== "error") kids.push(el("p", {}, "Readalong is making the text for this book. This chapter appears here when it's done. You can listen meanwhile."));
  else kids.push(el("p", {}, "You can listen now. To read along, make the text first. It runs in the background and takes about a second per minute of audio on an NVIDIA card."),
    el("button", { class: "btn primary", onclick: () => startJob(S.book.id) }, "Make text for this book"));
  reader.replaceChildren(el("div", { class: "notext" }, kids));
}

// Binary search for the last cue that has started.
function cueAt(t) {
  const c = S.cues;
  let lo = 0, hi = c.length - 1, ans = -1;
  while (lo <= hi) { const mid = (lo + hi) >> 1; if (c[mid].s <= t + 0.05) { ans = mid; lo = mid + 1; } else hi = mid - 1; }
  return ans;
}

// ---------- the word being spoken ----------
// The server lines the text up with the audio once per chapter (a few seconds); until then only the line lights up.
// A long chapter comes in parts: words already matched light up while the rest is worked on.
async function loadWords(i) {
  wordStatus("");
  if (S.settings.words === false) return;
  const bid = S.book.id, gone = () => S.book?.id !== bid || S.ch !== i || S.settings.words === false;
  while (!gone()) { // can take a while when text is being made first
    let r;
    const have = S.words?.length || 0; // lines already timed never change: ask only for the new ones
    try { r = await api(`/books/${bid}/words/${i}?from=${have}`); } catch { return wordStatus(""); }
    if (gone()) return;
    if (r.words?.length) { S.words = have ? S.words.slice(0, r.from).concat(r.words) : r.words; wordAt = ""; syncWord(); }
    if (!r.pending) {
      wordStatus("");
      if (r.words && S.book.chapters[i + 1]?.has_text) api(`/books/${bid}/words/${i + 1}`).catch(() => {}); // ready for the next chapter
      return;
    }
    wordStatus(r.waiting ? "Word timing waits for the text to finish" : `Matching words to the audio · ${Math.floor((r.progress || 0) * 100)}%`);
    await new Promise((done) => setTimeout(done, 1500));
  }
}
function wordStatus(text) {
  const n = $("#word-status");
  if (n.textContent !== (text && " · " + text)) n.textContent = text && " · " + text;
}
let wordAt = "";
function markWord(range) {
  if (!window.CSS?.highlights) return;
  if (range) CSS.highlights.set("word", new Highlight(range)); else { CSS.highlights.delete("word"); wordAt = ""; }
}
function syncWord() {
  const row = S.words?.[S.now], text = S.spans[S.now]?.firstChild;
  // a long line read as one "word" has no spaces to split at (Japanese, Chinese): the line alone is marked
  if (!row?.length || !text || (row.length === 1 && text.length > 12)) { if (wordAt) markWord(null); return; }
  const t = audio.currentTime + 0.03;
  let k = 0;
  while (k + 1 < row.length && row[k + 1] <= t) k++;
  const at = S.now + ":" + k;
  if (at === wordAt) return;
  const m = [...text.data.matchAll(/\S+/g)][k];
  if (!m) return markWord(null);
  const r = new Range();
  r.setStart(text, m.index); r.setEnd(text, m.index + m[0].length);
  markWord(r);
  wordAt = at;
}

function syncText(jump = false) {
  if (!S.cues.length) return;
  const n = cueAt(audio.currentTime);
  if (n === S.now && !jump) return syncWord();
  const prev = S.now;
  S.now = n;
  // Only touch spans whose state changes; a seek re-marks the range in between.
  const lo = Math.max(0, Math.min(prev, n)), hi = Math.max(prev, n);
  for (let k = jump ? 0 : lo; k <= (jump ? S.spans.length - 1 : hi); k++) {
    const s = S.spans[k];
    if (!s) continue;
    s.classList.toggle("now", k === n);
    s.classList.toggle("past", k < n);
  }
  // Focus: only the paragraph being read is at full contrast.
  const para = S.spans[n]?.parentElement;
  if (para !== S.para) {
    S.para?.classList.remove("active");
    para?.classList.add("active");
    S.para = para;
    markRead();
  }
  syncWord();
  syncTranslation();
  if (S.follow) scrollToNow(jump);
}

function scrollToNow(instant) {
  // with the original text hidden, follow the translated sentence instead
  const span = S.trChapter && trMode() === "replace" && trNow ? trNow : S.spans[S.now];
  const reader = $("#reader");
  if (!span) return;
  const r = reader.getBoundingClientRect(), b = span.getBoundingClientRect();
  const target = reader.scrollTop + (b.top - r.top) - r.height * 0.32;
  // Skip tiny moves so the page doesn't twitch on every line of the same paragraph.
  if (!instant && Math.abs(b.top - r.top - r.height * 0.32) < r.height * 0.12) return;
  programmaticScroll = true;
  reader.scrollTo({ top: Math.max(0, target), behavior: instant || reduceMotion.matches ? "auto" : "smooth" });
  // paragraphs off screen are not laid out (content-visibility), so a long jump lands near the line: settle it
  if (instant) requestAnimationFrame(() => {
    const off = span.getBoundingClientRect().top - reader.getBoundingClientRect().top - reader.clientHeight * 0.32;
    if (Math.abs(off) > 4) reader.scrollTop += off;
  });
  clearTimeout(scrollEndTimer);
  scrollEndTimer = setTimeout(() => { programmaticScroll = false; }, instant ? 50 : 700);
}
let programmaticScroll = false, scrollEndTimer = null;
// Scroll the reader without it counting as the user scrolling away.
function quietScroll(fn) {
  programmaticScroll = true;
  fn();
  clearTimeout(scrollEndTimer);
  scrollEndTimer = setTimeout(() => { programmaticScroll = false; }, 50);
}

function stopFollowing() {
  if (!S.cues.length || !S.follow) return;
  S.follow = false;
  $("#follow").hidden = false;
}
function resumeFollowing() {
  S.follow = true;
  $("#follow").hidden = true;
  scrollToNow(false);
}

// Animation frame loop while playing, so the highlight changes on the word, not up to 250 ms late.
let raf = 0;
function tick() { applyPauses(); syncText(); updateTime(); raf = audio.paused ? 0 : requestAnimationFrame(tick); }

// A hidden window gets no animation frames, but pauses still have to end on time: use a timer there.
let hiddenTick = 0;
document.addEventListener("visibilitychange", () => {
  clearInterval(hiddenTick);
  if (document.hidden) {
    savePosition(true);
    hiddenTick = setInterval(() => { if (!audio.paused && pauseMode() !== "normal") applyPauses(); }, 50);
  } else { pollSoon(); }
});

let seeking = false;
let shownTime = "";
function updateTime() {
  const d = audio.duration || 0, t = audio.currentTime || 0;
  const now = fmt(t), key = `${now}|${d}|${seeking}|${$("#mini").hidden}`;
  if (key === shownTime) return; // runs every frame; what it shows changes once a second
  shownTime = key;
  $("#t-now").textContent = now;
  $("#t-left").textContent = "-" + fmt(d - t);
  if (!seeking) {
    const v = d ? Math.round((t / d) * 1000) : 0;
    if (+$("#seek").value !== v) $("#seek").value = v;
    $("#seek").style.setProperty("--p", v / 10 + "%");
  }
  $("#seek").setAttribute("aria-valuetext", `${now} of ${fmt(d)}`);
  if (!$("#mini").hidden) {
    const sub = `${prettyName(S.book.chapters[S.ch].name)} · ${fmt(d - t)} left`;
    if ($("#mini-sub").textContent !== sub) $("#mini-sub").textContent = sub;
    $("#mini").style.setProperty("--p", (d ? (t / d) * 100 : 0) + "%");
  }
}

function setPlaying(on) {
  for (const b of [$("#play"), $("#mini-play")]) {
    b.classList.toggle("playing", on);
    b.setAttribute("aria-label", on ? "Pause" : "Play");
  }
  if ("mediaSession" in navigator) navigator.mediaSession.playbackState = on ? "playing" : "paused";
}

function togglePlay() {
  if (!S.book) return;
  if (audio.error) return loadChapter(S.ch, audio.currentTime || S.startAt, true); // a failed file only plays after loading it again
  audio.paused ? audio.play().catch((e) => toast("Couldn't play this file: " + e.message, "error")) : audio.pause();
}
function skip(sec) { if (!audio.duration) return; audio.currentTime = Math.max(0, Math.min(audio.duration - 0.25, audio.currentTime + sec)); syncText(true); updateTime(); }

function setSpeed(v) {
  S.settings.speed = v;
  audio.playbackRate = v;
  showSpeed(v);
  api("/settings", { method: "POST", body: { speed: v } }).catch(() => {});
}
function stepSpeed(dir) {
  const cur = SPEEDS.findIndex((s) => Math.abs(s - S.settings.speed) < 0.01);
  const next = cur === -1 ? 1 : Math.max(0, Math.min(SPEEDS.length - 1, cur + dir));
  setSpeed(SPEEDS[next]);
}


// ---------- pauses: speed through them or skip them (like Jump Cutter) ----------
// Readalong knows every pause in advance (voice detection), so it never has to guess ahead from loudness.
const MARGIN_BEFORE = 0.07, MARGIN_AFTER = 0.02; // quiet kept next to speech, so words are never clipped
let pauseMap = [], savedAcc = 0, savedSession = 0, lastPauseT = -1, lastPauseW = 0;
const pauseMode = () => S.settings.pauses || "normal";
async function loadPauses(i) {
  pauseMap = [];
  if (pauseMode() === "normal" || !S.book) return;
  try {
    const bid = S.book.id;
    const r = await api(`/books/${bid}/pauses/${i}`);
    if (S.ch !== i || S.book?.id !== bid) return;
    pauseMap = r.pauses.map(([a, b]) => [a + MARGIN_AFTER, b - MARGIN_BEFORE]).filter(([a, b]) => b - a > 0.08);
    if (i + 1 < S.book.chapters.length) api(`/books/${S.book.id}/pauses/${i + 1}`).catch(() => {}); // ready for the next one
  } catch { /* no map: play normally */ }
}
function pauseAt(t) {
  let lo = 0, hi = pauseMap.length - 1, ans = -1;
  while (lo <= hi) { const mid = (lo + hi) >> 1; if (pauseMap[mid][0] <= t) { ans = mid; lo = mid + 1; } else hi = mid - 1; }
  return ans >= 0 && t < pauseMap[ans][1] ? pauseMap[ans] : null;
}
function applyPauses() {
  const base = S.settings.speed || 1;
  const mode = pauseMode();
  if (mode === "normal" || !pauseMap.length || audio.paused || seeking) {
    if (audio.playbackRate !== base) audio.playbackRate = base;
    lastPauseT = -1;
    return;
  }
  const t = audio.currentTime, gap = pauseAt(t), now = performance.now();
  const dt = lastPauseT >= 0 ? t - lastPauseT : 0;
  if (gap && dt > 0 && dt < 2) savedAcc += Math.max(0, dt / base - (now - lastPauseW) / 1000); // listening time saved
  lastPauseT = t; lastPauseW = now;
  // Skipping races through the pause and brakes toward its end. It never jumps: in some MP3s the browser goes
  // silent for seconds after a jump. Measured: a 0.8 s pause takes 0.3 s, and the next word is never clipped (13 ms at most).
  const race = () => Math.max(base, Math.min(8, (gap[1] - t) / (document.hidden ? 0.25 : 0.15)));
  const want = !gap ? base : mode === "skip" ? race() : Math.min(16, base * (S.settings.pause_speed || 2.14));
  if (audio.playbackRate !== want) audio.playbackRate = want;
}
function setPauseMode(mode) {
  S.settings.pauses = mode;
  saveSetting({ pauses: mode });
  showSpeed(S.settings.speed || 1);
  loadPauses(S.ch);
  toast({ normal: "Pauses play normally", speed: "Speeding through pauses", skip: "Skipping pauses" }[mode]);
}

// Volume: the slider is 0-100 and the audio level is its square, so the slider feels even to the ear.
// With the boost on it goes to 300: past 100 the sound is amplified, and a limiter keeps loud parts from crackling.
const maxVolume = () => (S.settings.boost ? 3 : 1);
const volumeNow = () => Math.max(0, Math.min(maxVolume(), S.settings.volume ?? 1));
let amp = null; // made the first time it is needed; from then on all sound runs through it
function applyBoost(v) {
  if (!amp && v <= 1) return;
  if (!amp) {
    const ac = new AudioContext(), gain = ac.createGain(), limit = ac.createDynamicsCompressor();
    limit.threshold.value = -2; limit.knee.value = 0; limit.ratio.value = 20; limit.attack.value = 0.002; limit.release.value = 0.1;
    ac.createMediaElementSource(audio).connect(gain);
    const trim = ac.createGain();
    trim.gain.value = 0.9; // room for the fastest peaks, which slip past the limiter (measured up to 1.08)
    limit.connect(trim).connect(ac.destination);
    amp = { ac, gain, limit, trim, on: null };
  }
  const on = v > 1;
  if (amp.on !== on) { // at 100 and below the limiter is out of the way, so the sound is untouched
    amp.gain.disconnect();
    amp.gain.connect(on ? amp.limit : amp.ac.destination);
    amp.on = on;
  }
  amp.gain.gain.value = Math.max(1, v);
  if (!audio.paused) amp.ac.resume();
}
function applyVolume() {
  const v = volumeNow();
  const muted = !!S.settings.muted || v === 0;
  audio.volume = Math.min(1, v * v);
  audio.muted = muted;
  applyBoost(v);
  const slider = $("#volume");
  slider.max = maxVolume() * 100;
  slider.value = Math.round(v * 100);
  slider.style.setProperty("--p", (muted ? 0 : (v / maxVolume()) * 100) + "%");
  if (document.activeElement !== $("#volume-out")) $("#volume-out").value = Math.round(v * 100) + "%"; // not while typing
  slider.setAttribute("aria-valuetext", muted ? "Muted" : `${Math.round(v * 100)}%`);
  $("#mute").classList.toggle("muted", muted);
  $("#mute").setAttribute("aria-label", muted ? "Unmute" : "Mute");
  $("#mute").dataset.tip = muted ? "Unmute (M)" : "Mute (M)";
}
function saveVolume() {
  clearTimeout(saveVolume.t);
  saveVolume.t = setTimeout(() => {
    saveVolume.t = null;
    api("/settings", { method: "POST", body: { volume: S.settings.volume, muted: !!S.settings.muted } }).catch(() => {});
  }, 300);
}
function setVolume(v) {
  S.settings.volume = Math.max(0, Math.min(maxVolume(), v));
  if (S.settings.volume > 0) S.settings.muted = false; // moving the volume up unmutes, like any player
  applyVolume();
  saveVolume();
}
function toggleMute() {
  if (S.settings.muted || (S.settings.volume ?? 1) === 0) {
    S.settings.muted = false;
    if ((S.settings.volume ?? 1) === 0) S.settings.volume = 0.5;
  } else S.settings.muted = true;
  applyVolume();
  saveVolume();
}

const speedLabel = (v) => (Number.isInteger(v) ? v : v.toFixed(2).replace(/0$/, "")) + "×";
function showSpeed(v) {
  const label = speedLabel(v);
  const p = pauseMode();
  $("#speed").textContent = label + (p === "normal" ? "" : " ·");
  $("#speed").classList.toggle("pauses-on", p !== "normal");
  $("#speed").setAttribute("aria-label", `Playback speed ${label}` + (p === "speed" ? ", speeding through pauses" : p === "skip" ? ", skipping pauses" : ""));
}
function applyTextSize() {
  const px = S.settings.text_size;
  const root = document.documentElement;
  root.dataset.theme = S.settings.theme || "warm";
  root.dataset.font = S.settings.font || "serif";
  localStorage.setItem("theme", root.dataset.theme); // index.html applies it before the first paint
  const st = S.settings, rs = root.style;
  rs.setProperty("--line-height", st.line_height ?? 1.7);
  rs.setProperty("--para-space", (st.para_space ?? 1.15) + "em");
  rs.setProperty("--measure", (st.width ?? 34) + "em");
  for (const r of document.querySelectorAll(".reader")) { // the book text and its preview in Settings
    r.classList.toggle("focus-mode", st.focus !== false);
    r.classList.toggle("justify", !!st.justify);
    r.classList.toggle("hyphens", !!st.hyphens);
  }
  for (const [id, out, v, f] of [["#line-height", "#lh-out", st.line_height ?? 1.7, (x) => x.toFixed(1)],
    ["#para-space", "#ps-out", st.para_space ?? 1.15, (x) => x.toFixed(2)], ["#width", "#w-out", st.width ?? 34, (x) => x + " em"]]) {
    const input = $(id);
    input.value = v;
    input.style.setProperty("--p", ((v - input.min) / (input.max - input.min)) * 100 + "%");
    $(out).textContent = f(+v);
  }
  document.documentElement.style.setProperty("--text-size", px + "px");
  $("#size-out").textContent = px + " px";
  $("#text-size").value = px;
  $("#text-size").style.setProperty("--p", ((px - 14) / (36 - 14)) * 100 + "%");
  showSpeed(S.settings.speed || 1);
  applyVolume();
}
function setTextSize(px) {
  S.settings.text_size = Math.max(14, Math.min(36, px));
  applyTextSize();
  if (S.follow) scrollToNow(true);
  clearTimeout(setTextSize.t);
  setTextSize.t = setTimeout(() => {
    setTextSize.t = null;
    api("/settings", { method: "POST", body: { text_size: S.settings.text_size } }).catch(() => {});
  }, 400);
}

let lastSaved = 0;
let savedAt = null; // the place this page last loaded or saved
function savePosition(beacon = false) {
  // before the file has opened, the player stands at 0:00, which would overwrite your real place
  if (!S.book || !audio.getAttribute("src") || audio.readyState < 1) return;
  const body = { chapter: S.ch, time: audio.currentTime || 0 };
  // not moved: nothing to save
  if (savedAt?.chapter === body.chapter && Math.abs(savedAt.time - body.time) < 0.5) return;
  const before = savedAt;
  savedAt = body;
  if (beacon) {
    navigator.sendBeacon(`/api/books/${S.book.id}/position?t=${encodeURIComponent(TOKEN)}`, new Blob([JSON.stringify(body)], { type: "application/json" }));
  } else {
    api(`/books/${S.book.id}/position`, { method: "POST", body }).catch(() => { if (savedAt === body) savedAt = before; }); // not saved: try again next time
  }
  S.book.position = body;
  (S.book.progress ??= {})[S.ch] = body.time;
  updateChapterBar();
  lastSaved = Date.now();
}
function setMediaSession() {
  if (!("mediaSession" in navigator) || !S.book) return;
  const c = S.book.chapters[S.ch];
  const pic = !S.book.own_cover && c.cover ? coverUrl(S.book.id, S.ch) : bookCover(S.book);
  navigator.mediaSession.metadata = new MediaMetadata({ title: prettyName(c.name), album: S.book.title, artist: S.book.title,
    artwork: pic ? [{ src: pic }] : [] });
  const h = { play: () => { if (audio.paused) togglePlay(); }, pause: () => audio.pause(), seekbackward: () => skip(-15), seekforward: () => skip(15),
    previoustrack: () => loadChapter(S.ch - 1, 0, true), nexttrack: () => loadChapter(S.ch + 1, 0, true) };
  for (const [k, f] of Object.entries(h)) { try { navigator.mediaSession.setActionHandler(k, f); } catch { /* unsupported */ } }
}

// Back keeps a playing book going (with a small bar in the library); a paused one is closed.
function backToLibrary() {
  const was = S.book?.id;
  $("#tr-pop").hidden = true;
  if (audio.paused) closeBook(); else savePosition();
  showView("library");
  showMini();
  loadLibrary()
    .then(() => ($(`[data-focus-key="title-${was}"]`) || $("#add-book-empty"))?.focus()) // land on the book you left
    .catch((e) => toast(e.message, "error"));
}
function closeBook() {
  savePosition();
  S.book = null;
  audio.pause();
  audio.removeAttribute("src"); audio.load();
  showMini();
}
function showMini() {
  $("#mini").hidden = !S.book || !$("#player").hidden;
  if ($("#mini").hidden) return;
  $("#mini-title").textContent = S.book.title;
  updateTime();
}
$("#mini-play").addEventListener("click", () => togglePlay());
$("#mini-go").addEventListener("click", () => openBook(S.book.id));
$("#mini-stop").addEventListener("click", () => { closeBook(); loadLibrary().catch(() => {}); });

function setChaptersOpen(open) {
  const p = $("#player");
  const narrow = matchMedia("(max-width: 860px)").matches;
  p.classList.toggle(narrow ? "show-chapters" : "hide-chapters", narrow ? open : !open);
  $("#toggle-chapters").setAttribute("aria-expanded", String(open));
}
function chaptersOpen() {
  const p = $("#player");
  return matchMedia("(max-width: 860px)").matches ? p.classList.contains("show-chapters") : !p.classList.contains("hide-chapters");
}

// ---------- events ----------
audio.addEventListener("play", () => {
  amp?.ac.resume(); // the browser keeps it asleep until something is played
  if (S.inApp) setTimeout(() => api("/playing", { method: "POST" }).catch(() => {}), 1500); // Windows lists the sound a moment after it starts
});
audio.addEventListener("play", () => { setPlaying(true); if (!raf) raf = requestAnimationFrame(tick); });
audio.addEventListener("pause", () => { setPlaying(false); savePosition(); });
audio.addEventListener("timeupdate", () => {
  const bar = $("#chapter-list").children[S.ch]?.querySelector(".ch-bar i");
  if (bar && S.book && !chapterRead(S.book, S.ch) && audio.duration) bar.style.setProperty("--p", (audio.currentTime / audio.duration) * 100 + "%"); showBookmark(); if (!raf) { syncText(); updateTime(); } if (Date.now() - lastSaved > 5000 && !audio.paused) savePosition(); });
audio.addEventListener("durationchange", updateTime);
audio.addEventListener("seeked", () => syncText(true));
audio.addEventListener("ended", () => {
  markRead([S.ch], true);
  if (sleep.chapter) { // sleep timer set to "end of this chapter"
    sleep.chapter = false; showSleep(); savePosition(); toast("Sleep timer: paused at the end of the chapter");
    if (S.ch < S.book.chapters.length - 1) loadChapter(S.ch + 1, 0, false);
    return;
  }
  if (S.ch < S.book.chapters.length - 1) loadChapter(S.ch + 1, 0, S.settings.autoplay !== false);
  else { savePosition(); toast("End of the book."); }
});
audio.addEventListener("error", () => { if (audio.getAttribute("src")) toast("This audio file can't be played. It may be damaged or in an unsupported format.", "error"); });

$("#play").addEventListener("click", togglePlay);
$("#rew").addEventListener("click", () => skip(-15));
$("#fwd").addEventListener("click", () => skip(15));
$("#prev").addEventListener("click", () => loadChapter(S.ch - 1, 0, !audio.paused));
$("#next").addEventListener("click", () => loadChapter(S.ch + 1, 0, !audio.paused));
$("#speed").addEventListener("click", (e) => {
  const r = e.currentTarget.getBoundingClientRect();
  // opens above the whole playback bar, so it never covers the position slider
  const p = pauseMode();
  openMenu([
    ...SPEEDS.map((v) => ({ label: speedLabel(v), checked: Math.abs(v - (S.settings.speed || 1)) < 0.01, run: () => setSpeed(v) })),
    { sep: true },
    { label: "Pauses: play normally", checked: p === "normal", run: () => setPauseMode("normal") },
    { label: "Pauses: speed through", checked: p === "speed", run: () => setPauseMode("speed") },
    { label: "Pauses: skip", checked: p === "skip", run: () => setPauseMode("skip") },
    savedSession >= 1 ? { info: `Saved ${fmtLength(savedSession).replace(/^0 min$/, "under a minute")} this session` } : null,
  ], r.left, $(".transport").getBoundingClientRect().top - 6, { returnFocus: e.currentTarget });
});
$("#mute").addEventListener("click", toggleMute);
// The slider and the arrow keys move in steps of 5; any other number can be typed next to it.
const stepVolume = (dir) => { const p = volumeNow() * 100; setVolume((dir > 0 ? Math.floor(p / 5 + 0.01) * 5 + 5 : Math.ceil(p / 5 - 0.01) * 5 - 5) / 100); };
$("#volume").addEventListener("input", (e) => setVolume(Math.round(e.target.value / 5) * 5 / 100));
$("#volume").addEventListener("keydown", (e) => {
  const dir = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1 }[e.key];
  if (dir) { e.preventDefault(); stepVolume(dir); }
});
const volBox = $("#volume-out");
volBox.addEventListener("focus", () => volBox.select());
volBox.addEventListener("keydown", (e) => {
  if (e.key !== "Enter" && e.key !== "Escape") return;
  e.stopPropagation();
  if (e.key === "Escape") volBox.value = "";
  volBox.blur();
});
volBox.addEventListener("blur", () => {
  const n = parseInt(volBox.value, 10);
  if (n > 100 && !S.settings.boost) toast("To go past 100%, turn on Allow volume up to 300% in Settings.");
  if (n >= 0) setVolume(n / 100); else applyVolume(); // nothing usable typed: back to what it was
});
$("#size-down").addEventListener("click", () => setTextSize(S.settings.text_size - 2));
$("#size-up").addEventListener("click", () => setTextSize(S.settings.text_size + 2));
$("#back").addEventListener("click", backToLibrary);
$("#follow").addEventListener("click", resumeFollowing);
$("#toggle-chapters").addEventListener("click", () => setChaptersOpen(!chaptersOpen()));
$("#chapter-list").addEventListener("contextmenu", (e) => {
  const btn = e.target.closest(".chapter");
  if (!btn) return;
  e.preventDefault();
  const i = [...$("#chapter-list").children].indexOf(btn.parentElement);
  const read = chapterRead(S.book, i), before = [...Array(i).keys()], beforeRead = before.every((k) => chapterRead(S.book, k));
  const started = S.book.chapters.filter((c) => chapterDone(S.book, c.i) > 0).map((c) => c.i);
  openMenu([
    { icon: read ? "x" : "check", label: read ? "Mark as not listened" : "Mark as listened", run: () => (read ? unlisten([i]) : markRead([i], true)) },
    !read && chapterDone(S.book, i) > 0 || (i === S.ch && audio.currentTime > 1) ? { icon: "reset", label: "Reset this chapter", run: () => unlisten([i]) } : null,
    i > 0 ? { icon: "checks", label: beforeRead ? "Mark all before as not listened" : "Mark all before as listened", run: () => (beforeRead ? unlisten(before) : markRead(before, true)) } : null,
    started.length > 1 ? { icon: "reset", label: "Reset the whole book", run: () => unlisten(started) } : null,
    { icon: "play", label: "Play from the start", run: () => loadChapter(i, 0, true) },
  ], e.clientX, e.clientY, { returnFocus: btn });
});
// Ctrl + mouse wheel changes the text size, like in a browser.
window.addEventListener("wheel", (e) => {
  if (!e.ctrlKey || $("#player").hidden) return;
  e.preventDefault();
  setTextSize(S.settings.text_size + (e.deltaY < 0 ? 1 : -1));
}, { passive: false });

const seek = $("#seek");
seek.addEventListener("input", () => {
  seeking = true;
  const d = audio.duration || 0, t = (seek.value / 1000) * d;
  seek.style.setProperty("--p", seek.value / 10 + "%");
  $("#t-now").textContent = fmt(t);
  if (d) audio.currentTime = t; // the scrub follows the pointer 1:1
});
seek.addEventListener("change", () => { seeking = false; syncText(true); savePosition(); });

const reader = $("#reader");
let seekTimer = null;
reader.addEventListener("click", (e) => {
  if (isNarrow() && chaptersOpen()) return setChaptersOpen(false); // tap outside closes the drawer
  if (swallowClick) { swallowClick = false; return; } // this click only closed a menu or popup
  clearTimeout(seekTimer);
  const span = e.target.closest(".cue") || e.target.closest(".tr-sent");
  // A double-click selects a word to translate, so its first click must not jump the audio:
  // wait a moment and only seek if no second click and no selection followed.
  if (!span || e.detail > 1 || getSelection().toString()) return;
  seekTimer = setTimeout(() => {
    if (getSelection().toString()) return;
    const c = S.cues[+(span.dataset.i ?? span.dataset.from)];
    audio.currentTime = c.s;
    S.follow = true; $("#follow").hidden = true;
    syncText(true);
    if (audio.paused) audio.play().catch(() => {});
  }, 230);
});

// ---------- translation ----------
const trPop = $("#tr-pop");
let trResume = false, trText = "", trAnchor = null;

function readerSelection() {
  const sel = getSelection();
  const text = sel.toString().replace(/\s+/g, " ").trim();
  if (!text || !sel.rangeCount || !reader.contains(sel.anchorNode)) return null;
  return { text: text.slice(0, 500), rect: sel.getRangeAt(0).getBoundingClientRect() };
}

// Place a floating element next to the anchor rect (viewport coordinates), inside the reader area.
function placeNear(node, rect, prefer = "below") {
  const wrap = $(".reader-wrap").getBoundingClientRect();
  const h = node.offsetHeight, w = node.offsetWidth, gap = 8;
  const below = rect.bottom - wrap.top + gap, above = rect.top - wrap.top - h - gap;
  const fitsBelow = below + h < wrap.height - 8, fitsAbove = above > 8;
  const top = prefer === "below" ? (fitsBelow || !fitsAbove ? below : above) : (fitsAbove || !fitsBelow ? above : below);
  const left = Math.max(12, Math.min(wrap.width - w - 12, rect.left - wrap.left + rect.width / 2 - w / 2));
  node.style.top = Math.max(8, top) + "px";
  node.style.left = left + "px";
  node.style.transformOrigin = top === below ? "top center" : "bottom center"; // grow from the selection's side
}

// Selecting text with the mouse translates it straight away (once translation is allowed).
// Grow a selection that starts or ends inside a word to whole words ("hese are th" -> "These are they").
function snapToWords() {
  const s = getSelection();
  if (!s.rangeCount || s.isCollapsed) return;
  const r = s.getRangeAt(0).cloneRange();
  const seg = new Intl.Segmenter(undefined, { granularity: "word" });
  const edge = (node, off, atEnd) => {
    if (node.nodeType !== Node.TEXT_NODE) return off;
    for (const w of seg.segment(node.data)) {
      const end = w.index + w.segment.length;
      if (w.isWordLike && off > w.index && off < end) return atEnd ? end : w.index;
    }
    return off;
  };
  r.setStart(r.startContainer, edge(r.startContainer, r.startOffset, false));
  r.setEnd(r.endContainer, edge(r.endContainer, r.endOffset, true));
  s.removeAllRanges(); s.addRange(r);
}

function autoTranslate() {
  const sel = readerSelection();
  if (!sel) return;
  stopFollowing(); // selecting is reading: don't scroll the text out from under the selection
  if (!trPop.hidden && sel.text === trText) return;
  if (!S.settings.translate && localStorage.getItem("translate-declined")) return; // they said "Not now"
  openTranslate(sel.text, sel.rect);
}

function langName(code) { return (S.translateLangs || {})[code] || (S.langs || {})[code] || code; }

async function runTranslate() {
  const bodyEl = $("#tr-body");
  bodyEl.replaceChildren(el("p", { class: "tr-loading" }, "Translating…"));
  placeNear(trPop, trAnchor);
  try {
    const r = await api("/translate", { method: "POST", body: { text: trText } });
    if (trPop.hidden || r.text !== trText.replace(/\s+/g, " ").trim().slice(0, 500)) return; // closed or replaced meanwhile
    const kids = [el("p", { class: "tr-text", lang: r.to }, r.translation),
      el("p", { class: "tr-langs" }, `${langName(r.from)} → ${langName(r.to)} · Google Translate`)];
    if (r.meanings.length) kids.push(el("dl", {}, r.meanings.flatMap((m) => [el("dt", {}, m.pos), el("dd", { lang: r.to }, m.terms.join(", "))])));
    bodyEl.replaceChildren(...kids);
  } catch (e) {
    bodyEl.replaceChildren(el("p", { class: "tr-err" }, e.message));
  }
  placeNear(trPop, trAnchor);
}

function openTranslate(text, rect) {
  trText = text; trAnchor = rect;
  trResume = !audio.paused;
  audio.pause(); // reading a translation and listening at once does not work
  $("#tr-src").textContent = text.length > 120 ? text.slice(0, 117) + "…" : text;
  trPop.hidden = false;
  if (S.settings.translate) runTranslate();
  else {
    // First use: ask, because this is the one feature that sends text off the computer.
    $("#tr-body").replaceChildren(el("div", { class: "tr-ask" },
      el("p", {}, "Translation sends the words you choose to Google Translate. Everything else stays on this computer."),
      el("button", { class: "btn primary", onclick: async () => {
        try { S.settings = await api("/settings", { method: "POST", body: { translate: true } }); runTranslate(); }
        catch (e) { toast(e.message, "error"); }
      } }, "Turn on translation"),
      el("button", { class: "btn ghost", onclick: () => { localStorage.setItem("translate-declined", "1"); closeTranslate(); } }, "Not now")));
    placeNear(trPop, rect);
  }
  $("#tr-close").focus();
}

function closeTranslate(refocus = true) {
  if (trPop.hidden) return;
  trPop.hidden = true;
  getSelection().removeAllRanges();
  if (refocus) reader.focus({ preventScroll: true }); // not on a click elsewhere: that click decides focus
  if (trResume) audio.play().catch(() => {});
  trResume = false;
}

function translateSelectionOrLine() {
  const sel = readerSelection();
  if (sel) return openTranslate(sel.text, sel.rect);
  const span = S.spans[S.now];
  if (span) openTranslate(span.textContent, span.getBoundingClientRect());
}

// ---------- menus ----------
// One menu element serves the text, the chapter list, the speed button and the book rows.
const ctx = $("#ctx");
let menuReturn = null; // where focus goes back to when the menu closes

function openMenu(items, x, y, { returnFocus = reader, focusFirst = true, narrow = false } = {}) {
  closeTranslate(false);
  ctx.classList.toggle("narrow", narrow);
  const list = items.filter(Boolean);
  // one leading column for icons or the check of the current choice, so every label starts at the same place
  const lead = list.some((it) => it.icon || it.checked !== undefined);
  ctx.replaceChildren(...list.map((it) => {
    if (it.sep) return el("div", { class: "ctx-sep", role: "separator" });
    if (it.info) return el("p", { class: "ctx-info" }, it.info);
    const radio = it.checked !== undefined;
    const mark = it.icon ? icon(it.icon) : radio && it.checked ? icon("check") : lead ? el("i", { class: "ctx-gap" }) : null;
    return el("button", { role: radio ? "menuitemradio" : "menuitem", "aria-checked": radio ? String(it.checked) : null,
      tabindex: "-1", class: it.danger ? "danger" : null, onclick: () => { closeCtx(false); it.run(); } },
    mark, el("span", {}, it.label), it.kbd ? el("kbd", {}, it.kbd) : null);
  }));
  // a menu never runs off the window: it gets the room on the side it opens toward, and scrolls past that
  ctx.style.maxHeight = Math.max(160, (y > innerHeight / 2 ? y : innerHeight - y) - 8) + "px";
  ctx.hidden = false;
  const w = ctx.offsetWidth, h = ctx.offsetHeight;
  const left = Math.max(8, Math.min(x, innerWidth - w - 8));
  const top = y + h > innerHeight - 8 ? Math.max(8, y - h) : y;
  ctx.style.left = left + "px";
  ctx.style.top = top + "px";
  ctx.style.transformOrigin = `${left < x ? "right" : "left"} ${top < y ? "bottom" : "top"}`; // grow from the pointer
  menuReturn = returnFocus;
  if (focusFirst) (ctx.querySelector('[aria-checked="true"]') || ctx.querySelector("button"))?.focus({ preventScroll: true });
}
function closeCtx(refocus = true) {
  if (ctx.hidden) return;
  ctx.hidden = true;
  if (refocus) menuReturn?.focus({ preventScroll: true });
}
ctx.addEventListener("mousedown", (e) => e.preventDefault()); // clicking an item must not drop the text selection

// ARIA menu keys: arrows move, Home/End jump, Esc and Tab close.
ctx.addEventListener("keydown", (e) => {
  const items = [...ctx.querySelectorAll("button")];
  const i = items.indexOf(document.activeElement);
  const go = (n) => { e.preventDefault(); items[(n + items.length) % items.length].focus(); };
  if (e.key === "ArrowDown") go(i + 1);
  else if (e.key === "ArrowUp") go(i - 1);
  else if (e.key === "Home") go(0);
  else if (e.key === "End") go(items.length - 1);
  else if (e.key === "Escape" || e.key === "Tab") { e.preventDefault(); closeCtx(); }
  e.stopPropagation(); // the player's own shortcuts must not fire while the menu is open
});

// Select the word under a point, using Intl.Segmenter so non-Latin text splits correctly.
function selectWordAt(x, y) {
  const pos = document.caretPositionFromPoint?.(x, y);
  const node = pos?.offsetNode, offset = pos?.offset;
  if (!node || node.nodeType !== Node.TEXT_NODE || !node.parentElement?.classList.contains("cue")) return false;
  const seg = new Intl.Segmenter(undefined, { granularity: "word" });
  for (const s of seg.segment(node.data)) {
    if (s.isWordLike && offset >= s.index && offset <= s.index + s.segment.length) {
      const r = document.createRange();
      r.setStart(node, s.index); r.setEnd(node, s.index + s.segment.length);
      getSelection().removeAllRanges(); getSelection().addRange(r);
      return true;
    }
  }
  return false;
}

function insideSelection(x, y) {
  const sel = getSelection();
  if (!sel.rangeCount || !sel.toString().trim()) return false;
  return [...sel.getRangeAt(0).getClientRects()].some((r) => x >= r.left && x <= r.right && y >= r.top && y <= r.bottom);
}

function playFrom(span) {
  getSelection().removeAllRanges();
  audio.currentTime = S.cues[+span.dataset.i].s;
  resumeFollowing();
  audio.play().catch(() => {});
}
async function copyText(t) {
  try {
    await navigator.clipboard.writeText(t);
    toast("Copied");
  } catch { toast("Couldn't copy", "error"); }
}
const searchText = (t) => api("/search", { method: "POST", body: { text: t } }).catch((er) => toast(er.message, "error"));

// The menu for the reading text: what is selected, or the line and highlight under the pointer.
function textMenu(x, y, span, focusFirst = true) {
  const sel = readerSelection();
  const range = sel ? getSelection().getRangeAt(0).cloneRange() : null;
  const hl = sel ? null : highlightAt(x, y);
  openMenu([
    hl?.note ? { info: hl.note } : null,
    hl ? { icon: "note", label: hl.note ? "Edit note" : "Add note", run: () => editNote(hl) } : null,
    hl ? { icon: "x", label: "Remove highlight", run: () => removeHighlight(hl) } : null,
    hl ? { sep: true } : null,
    { icon: "translate", label: sel ? "Translate" : "Translate this line", kbd: "T",
      run: () => (sel ? openTranslate(sel.text, sel.rect) : span && openTranslate(span.textContent, span.getBoundingClientRect())) },
    sel ? { icon: "marker", label: "Highlight", kbd: "H", run: () => addHighlight(range) } : null,
    sel ? { icon: "note", label: "Add note", kbd: "N", run: () => { const h = addHighlight(range); if (h) editNote(h); } } : null,
    span ? { icon: "play", label: "Play from here", run: () => playFrom(span) } : null,
    sel ? { icon: "copy", label: "Copy", kbd: "Ctrl+C", run: () => copyText(sel.text) } : null,
    sel ? { icon: "search", label: "Search on Google", run: () => searchText(sel.text) } : null,
  ], x, y, { focusFirst });
}

reader.addEventListener("contextmenu", (e) => {
  e.preventDefault(); // the reading text gets its own menu instead of the browser's
  clearTimeout(seekTimer);
  const span = e.target.closest(".cue");
  if (!insideSelection(e.clientX, e.clientY)) {
    getSelection().removeAllRanges();
    if (span && !highlightAt(e.clientX, e.clientY)) selectWordAt(e.clientX, e.clientY); // like a word processor
  }
  if (!span && !readerSelection()) return; // empty space: nothing to act on
  stopFollowing(); // don't scroll the text away from the menu
  textMenu(e.clientX, e.clientY, span);
});

let swallowClick = false; // the click that closes a menu or popup must not also jump the audio
// Any press outside an open menu or translation closes it (and drops the old selection), wherever it lands.
document.addEventListener("mousedown", (e) => {
  if (!ctx.hidden && !ctx.contains(e.target)) { swallowClick = reader.contains(e.target); closeCtx(false); }
  if (!trPop.hidden && !trPop.contains(e.target)) {
    swallowClick = reader.contains(e.target) && e.detail === 1;
    closeTranslate(false);
  }
}, true);
reader.addEventListener("scroll", () => closeCtx(false), { passive: true });
window.addEventListener("resize", () => closeCtx(false));

// Keyboard: Shift+F10 or the Menu key opens the menu on the selection, or on the line being read.
function openCtxFromKeyboard() {
  const sel = readerSelection();
  const span = sel ? getSelection().anchorNode?.parentElement?.closest(".cue") : S.spans[S.now];
  const r = sel ? sel.rect : span?.getBoundingClientRect();
  if (!r) return;
  stopFollowing();
  textMenu(r.left, r.bottom + 4, span);
}

// ---------- highlights and notes ----------
// A highlight is stored as [line, character] at each end, so it survives re-rendering the text.
function rangeToMark(r) {
  const spans = S.spans.filter((s) => r.intersectsNode(s));
  if (!spans.length) return null;
  const f = spans[0], l = spans[spans.length - 1];
  const a = [+f.dataset.i, r.startContainer.parentElement === f ? r.startOffset : 0];
  const b = [+l.dataset.i, r.endContainer.parentElement === l ? r.endOffset : l.textContent.length];
  return a[0] === b[0] && a[1] >= b[1] ? null : { a, b };
}
function markToRange(m) {
  const ta = S.spans[m.a[0]]?.firstChild, tb = S.spans[m.b[0]]?.firstChild;
  if (!ta || !tb) return null;
  const r = new Range();
  r.setStart(ta, Math.min(m.a[1], ta.length));
  r.setEnd(tb, Math.min(m.b[1], tb.length));
  return r;
}
function paintHighlights() {
  if (!window.CSS?.highlights) return;
  const plain = [], noted = [];
  for (const h of S.book?.highlights || []) {
    if (h.ch !== S.ch) continue;
    const r = markToRange(h);
    if (r) (h.note ? noted : plain).push(r);
  }
  CSS.highlights.set("mark", new Highlight(...plain));
  CSS.highlights.set("mark-note", new Highlight(...noted));
}
function showItems() {
  paintHighlights();
  if (!$("#pane-notes").hidden && !editing) renderNotes(); // never redraw under someone typing
  showBookmark();
}
// Save one change to the notes or bookmarks. The answer is the whole list.
let itemSeq = 0;
async function saveItems(kind, change) {
  showItems();
  const id = S.book.id, seq = ++itemSeq;
  try {
    const r = await api(`/books/${id}/${kind}`, { method: "POST", body: change });
    if (S.book?.id !== id || seq !== itemSeq) return; // a newer change is on its way: its answer counts
    S.book[kind] = r[kind];
    showItems();
  } catch (e) { toast(e.message, "error"); }
}
function addHighlight(range) {
  const m = range && rangeToMark(range);
  if (!m) return null;
  const h = { id: Date.now().toString(36) + Math.random().toString(36).slice(2, 6), ch: S.ch, ...m, s: S.cues[m.a[0]]?.s ?? 0,
    text: range.toString().replace(/\s+/g, " ").trim().slice(0, 2000), note: "", at: Date.now() / 1000 };
  S.book.highlights = [...(S.book.highlights || []), h];
  getSelection().removeAllRanges();
  saveItems("highlights", { set: [h] });
  return h;
}
function highlightAt(x, y) {
  const pos = document.caretPositionFromPoint?.(x, y);
  const span = pos?.offsetNode?.parentElement?.closest?.(".cue");
  if (!span) return null;
  const p = [+span.dataset.i, pos.offset];
  const le = (u, v) => u[0] < v[0] || (u[0] === v[0] && u[1] <= v[1]);
  return (S.book?.highlights || []).find((h) => h.ch === S.ch && le(h.a, p) && le(p, h.b)) || null;
}
let markToast = null; // one message at a time, however often the button is pressed
function tell(msg, label, run) {
  markToast?.remove();
  markToast = toast(msg, "info", 5000, label ? { label, run, other: null } : null);
}
function removeItem(kind, item) {
  const id = S.book.id;
  S.book[kind] = S.book[kind].filter((x) => x.id !== item.id);
  saveItems(kind, { remove: [item.id] });
  tell(kind === "bookmarks" ? "Bookmark removed" : "Highlight removed", "Undo", () => {
    if (S.book?.id !== id) return;
    S.book[kind] = [...S.book[kind], item];
    saveItems(kind, { set: [item] });
  });
}
const removeHighlight = (h) => removeItem("highlights", h);
// Notes are written in the Notes list itself and save while you type.
let editing = null; // { kind, id } of the note being written
function editNote(h, kind = "highlights") {
  editing = { kind, id: h.id };
  showTab("notes");
  const box = $("#notes-list textarea");
  box?.focus();
  box?.setSelectionRange(box.value.length, box.value.length);
  box?.closest("li").scrollIntoView({ block: "nearest" });
}
function noteBox(it, kind) {
  let timer = 0;
  const save = () => {
    clearTimeout(timer);
    const cur = S.book?.[kind].find((x) => x.id === it.id), note = box.value.trim().slice(0, 5000);
    if (!cur || (cur.note || "") === note) return;
    cur.note = note;
    saveItems(kind, { set: [cur] });
  };
  const box = el("textarea", { class: "note-box", rows: 2, maxlength: 5000, placeholder: "Write a note", "aria-label": "Note",
    oninput: () => { clearTimeout(timer); timer = setTimeout(save, 600); },
    onblur: () => { save(); editing = null; if (!$("#pane-notes").hidden) renderNotes(); },
    onkeydown: (e) => { // Esc or Ctrl+Enter finishes; Enter is a new line
      if (e.key !== "Escape" && !(e.key === "Enter" && e.ctrlKey)) return;
      e.preventDefault(); e.stopPropagation();
      reader.focus({ preventScroll: true });
    } });
  box.value = it.note || "";
  return box;
}

reader.addEventListener("mouseup", (e) => {
  if (e.button !== 0) return;
  setTimeout(() => { // after the selection settles
    snapToWords();
    const sel = readerSelection();
    if (!sel) return;
    stopFollowing(); // selecting is reading: don't scroll the text out from under the selection
    if (S.settings.auto_translate) return autoTranslate();
    textMenu(sel.rect.left, sel.rect.bottom + 6, null, false);
  }, 0);
});
reader.addEventListener("scroll", () => {
  if (!trPop.hidden && !programmaticScroll) closeTranslate();
}, { passive: true });
$("#tr-close").addEventListener("click", closeTranslate);
for (const ev of ["wheel", "touchmove"]) reader.addEventListener(ev, stopFollowing, { passive: true });
// Keyboard scrolling of the text counts as reading ahead too. (A plain scroll listener would also
// fire for layout changes such as a window resize, which must not turn following off.)
reader.addEventListener("keydown", (e) => { if (["PageDown", "PageUp", "Home", "End"].includes(e.key)) stopFollowing(); });
// Keep the current line in view when the window or text size changes the layout.
new ResizeObserver(() => { if (S.follow && S.cues.length) scrollToNow(true); }).observe(reader);
// The chapter list switches between drawer and sidebar at 860 px: keep aria-expanded truthful.
matchMedia("(max-width: 860px)").addEventListener("change", () => {
  if (S.book) $("#toggle-chapters").setAttribute("aria-expanded", String(chaptersOpen()));
});
reader.addEventListener("pointerdown", (e) => { if (e.offsetX > reader.clientWidth) stopFollowing(); }); // scrollbar


// ---------- side panel: chapters, notes (with bookmarks), search ----------
const TABS = ["chapters", "notes", "search"];
function showTab(name, focus = false, open = true) {
  for (const t of TABS) {
    const on = t === name, tab = $("#tab-" + t);
    tab.setAttribute("aria-selected", String(on));
    tab.tabIndex = on ? 0 : -1;
    $("#pane-" + t).hidden = !on;
  }
  if (name === "notes") renderNotes();
  if (open && !chaptersOpen()) setChaptersOpen(true);
  if (focus) (name === "search" ? $("#search-input") : $("#tab-" + name)).focus();
}
for (const t of TABS) $("#tab-" + t).addEventListener("click", () => showTab(t, t === "search"));
$(".tabs").addEventListener("keydown", (e) => {
  const i = TABS.findIndex((t) => $("#tab-" + t) === document.activeElement);
  if (i < 0 || !["ArrowLeft", "ArrowRight"].includes(e.key)) return;
  e.preventDefault();
  e.stopPropagation();
  showTab(TABS[(i + (e.key === "ArrowRight" ? 1 : -1) + TABS.length) % TABS.length]);
  $("#tab-" + TABS.find((t) => !$("#pane-" + t).hidden)).focus();
});

const chapterName = (i) => prettyName(S.book.chapters[i]?.name || "");
// Jump to a chapter and time; same chapter just seeks.
async function goTo(ch, t) {
  if (ch !== S.ch) await loadChapter(ch, t, !audio.paused);
  else { audio.currentTime = t; syncText(true); updateTime(); }
  resumeFollowing();
  if (isNarrow()) setChaptersOpen(false);
}
function sideItem(head, body, onGo, { mark = null, note = "", box = null, onNote = null, onDelete = null } = {}) {
  const small = (label, i, run) => el("button", { class: "btn icon ghost side-x", "aria-label": label, title: label, onclick: run }, icon(i));
  return el("li", {},
    el("button", { class: "side-go", onclick: onGo }, el("span", { class: "side-head" }, mark ? icon(mark) : null, head),
      body ? el("span", { class: "side-body" }, body) : null),
    onNote && !note && !box ? small("Add note", "note", onNote) : null,
    onDelete ? small("Remove", "x", onDelete) : null,
    box || (note ? el("button", { class: "side-note", "aria-label": "Edit note: " + note, onclick: onNote }, note) : null));
}
function emptyItem(text) { return el("li", { class: "side-empty" }, text); }

// Bookmarks, highlights and their notes in one list, in the order of the book.
function renderNotes() {
  const all = [...(S.book?.highlights || []).map((it) => ({ kind: "highlights", it, t: it.s ?? 0 })),
    ...(S.book?.bookmarks || []).map((it) => ({ kind: "bookmarks", it, t: it.t }))].sort((x, y) => x.it.ch - y.it.ch || x.t - y.t);
  $("#notes-list").replaceChildren(...(all.length ? all.map(({ kind, it, t }) => sideItem(`${chapterName(it.ch)} · ${fmt(t)}`, it.text, () => goTo(it.ch, t),
    { mark: kind === "bookmarks" ? "bookmark" : "marker", note: it.note, box: editing?.id === it.id ? noteBox(it, kind) : null, onNote: () => editNote(it, kind), onDelete: () => removeItem(kind, it) }))
    : [emptyItem("Nothing saved yet. Press B to bookmark your spot, or select text to highlight it.")]));
}

// The bookmark of this spot: on the line being read, or within 5 seconds of it.
const bookmarkHere = () => (S.book?.bookmarks || []).find((b) => b.ch === S.ch
  && (Math.abs(b.t - audio.currentTime) < 5 || (S.now >= 0 && cueAt(b.t) === S.now)));
function showBookmark() {
  const on = String(!!bookmarkHere()), btn = $("#add-bookmark");
  if (btn.getAttribute("aria-pressed") === on) return;
  btn.setAttribute("aria-pressed", on);
  btn.dataset.tip = on === "true" ? "Remove bookmark (B)" : "Bookmark (B)";
}
function toggleBookmark() {
  if (!S.book || !audio.getAttribute("src")) return;
  const here = bookmarkHere();
  if (here) return removeItem("bookmarks", here);
  const b = { id: Date.now().toString(36) + Math.random().toString(36).slice(2, 6), ch: S.ch, t: audio.currentTime || 0, text: S.spans[S.now]?.textContent || "", note: "", at: Date.now() / 1000 };
  S.book.bookmarks = [...(S.book.bookmarks || []), b];
  saveItems("bookmarks", { set: [b] });
  tell(`Bookmarked at ${fmt(b.t)}`, "Add note", () => editNote(b, "bookmarks"));
}
$("#add-bookmark").addEventListener("click", toggleBookmark);

// Search reads the saved text of every chapter; results only list and jump, the reading text is left alone.
let searchSeq = 0;
async function runSearch() {
  const q = $("#search-input").value.trim();
  const list = $("#search-list");
  const seq = ++searchSeq;
  $("#search-count").textContent = "";
  if (q.length < 2) return list.replaceChildren(...(q ? [emptyItem("Type at least 2 letters.")] : []));
  $("#search-count").textContent = "Searching…";
  list.replaceChildren();
  try {
    const r = await api(`/books/${S.book.id}/search?q=${encodeURIComponent(q)}`);
    if (seq !== searchSeq) return;
    $("#search-count").textContent = "";
    if (!r.results.length) return list.replaceChildren(emptyItem(`Nothing found for “${q}”.`));
    const low = q.toLowerCase();
    const times = (n, one) => `${n.toLocaleString("en")} ${one}${n === 1 ? "" : "s"}`;
    const count = `Found ${times(r.total, "time")} in ${times(r.chapters, "chapter")}` + (r.results.length === 300 ? ", first 300 shown" : "");
    $("#search-count").textContent = count;
    list.replaceChildren(...r.results.map((x) => {
      const at = x.t.toLowerCase().indexOf(low);
      const body = at < 0 ? x.t : [x.t.slice(0, at), el("mark", {}, x.t.slice(at, at + q.length)), x.t.slice(at + q.length)];
      return sideItem(`${chapterName(x.ch)} · ${fmt(x.s)}`, body, () => goTo(x.ch, x.s));
    }));
  } catch (e) { if (seq === searchSeq) { $("#search-count").textContent = ""; list.replaceChildren(emptyItem(e.message)); } }
}
$("#search-form").addEventListener("submit", (e) => { e.preventDefault(); runSearch(); });
$("#search-input").addEventListener("input", () => { clearTimeout(runSearch.t); runSearch.t = setTimeout(runSearch, 300); });
$("#search-input").addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); e.target.value = ""; runSearch(); reader.focus(); } });

// ---------- width of the side panel ----------
const SIDE = { min: 220, max: 600, normal: 280 };
function setSide(px, save = true) {
  const w = Math.round(Math.max(SIDE.min, Math.min(SIDE.max, innerWidth * 0.5, px)));
  document.documentElement.style.setProperty("--side", w + "px");
  $("#resizer").setAttribute("aria-valuenow", w);
  if (save) localStorage.setItem("side", w);
}
setSide(+localStorage.getItem("side") || SIDE.normal, false);
const grip = $("#resizer");
grip.addEventListener("pointerdown", (e) => {
  e.preventDefault(); grip.setPointerCapture(e.pointerId); grip.classList.add("on");
  grip.dx = e.clientX - $("#chapters").getBoundingClientRect().right; // grabbed off the line: the panel must not jump
});
grip.addEventListener("pointermove", (e) => { if (grip.hasPointerCapture(e.pointerId)) setSide(e.clientX - grip.dx - $("#chapters").getBoundingClientRect().left, false); });
grip.addEventListener("lostpointercapture", () => { grip.classList.remove("on"); setSide($("#chapters").offsetWidth); });
grip.addEventListener("dblclick", () => setSide(SIDE.normal));
grip.addEventListener("keydown", (e) => {
  const d = { ArrowLeft: -16, ArrowRight: 16 }[e.key];
  if (!d) return;
  e.preventDefault(); e.stopPropagation();
  setSide($("#chapters").offsetWidth + d);
});

// ---------- sleep timer ----------
const sleep = { until: 0, chapter: false, fading: false, base: 1 };
function setSleep(min, chapter = false) {
  sleep.until = min ? Date.now() + min * 60000 : 0;
  sleep.chapter = chapter;
  sleep.fading = false;
  applyVolume(); // changed during the fade-out: back to the user's level
  showSleep();
  toast(chapter ? "Stopping at the end of this chapter" : min ? `Stopping in ${min} minutes` : "Sleep timer off");
}
function showSleep() {
  const left = sleep.until ? Math.max(0, sleep.until - Date.now()) : 0;
  $("#sleep-left").textContent = sleep.chapter ? "end" : left ? Math.ceil(left / 60000) + "m" : "";
  $("#sleep").classList.toggle("on", !!(sleep.until || sleep.chapter));
}
function checkSleep() {
  if (!sleep.until) return;
  const left = sleep.until - Date.now();
  if (audio.paused) { // ran out while nothing played: it must not stop the next listen
    if (left <= 0) { sleep.until = 0; sleep.fading = false; applyVolume(); }
    return showSleep();
  }
  if (left <= 10000 && left > 0) { // fade out over the last 10 seconds
    if (!sleep.fading) { sleep.fading = true; sleep.base = audio.volume; }
    audio.volume = sleep.base * (left / 10000);
  } else if (left <= 0) {
    audio.pause();
    sleep.until = 0;
    sleep.fading = false;
    applyVolume(); // back to the user's level for next time
    toast("Sleep timer: paused");
  }
  showSleep();
}
setInterval(checkSleep, 1000);
$("#sleep").addEventListener("click", (e) => {
  const r = e.currentTarget.getBoundingClientRect();
  const on = sleep.until || sleep.chapter;
  openMenu([
    on ? { icon: "off", label: "Turn off", run: () => setSleep(0) } : null,
    on ? { sep: true } : null,
    ...[10, 15, 30, 45, 60, 90].map((m) => ({ label: `In ${m} minutes`, run: () => setSleep(m) })),
    { icon: "flag", label: "At the end of this chapter", run: () => setSleep(0, true) },
  ], r.right - 220, r.bottom + 4, { returnFocus: e.currentTarget });
});

// ---------- translate the whole chapter ----------
// Sentence by sentence, so the translated sentence of the line being spoken lights up too.
// Mode "below": the translation sits under each paragraph. Mode "replace": it takes the paragraph's place.
S.trChapter = false;
const trCache = new Map(); // "book:chapter" -> Map(sentence -> {t, to})
let trNow = null, trPara = null;
const trMode = () => (S.settings.tr_mode === "replace" ? "replace" : "below");

// A paragraph's sentences, each with the first and last line (cue) it covers.
function paraSentences(p) {
  const spans = [...p.querySelectorAll(".cue")];
  const starts = [];
  let text = "";
  for (const s of spans) { starts.push(text.length); text += s.textContent + " "; }
  const cueAt = (c) => { let k = 0; while (k + 1 < starts.length && starts[k + 1] <= c) k++; return +spans[k].dataset.i; };
  const out = [];
  let start = 0;
  for (const x of new Intl.Segmenter(undefined, { granularity: "sentence" }).segment(text)) {
    const end = x.index + x.segment.length, t = text.slice(start, end).trim();
    if (/(^|\s)(\p{Lu}|Mr|Mrs|Ms|Dr|St|Prof|vs|etc)\.$/u.test(t) && end < text.length) continue; // "W. K. Marriott" is one name, not two sentences
    if (t) out.push({ t, from: cueAt(start), to: cueAt(start + text.slice(start, end).trimEnd().length - 1) });
    start = end;
  }
  return out;
}

function renderTranslated(p, ss, cache) {
  if (p.nextElementSibling?.classList.contains("tr-para")) return;
  const to = cache.get(ss[0]?.t)?.to;
  p.after(el("p", { class: "tr-para", lang: to },
    ss.flatMap((s) => [el("span", { class: "tr-sent", "data-from": s.from, "data-to": s.to }, cache.get(s.t)?.t || s.t), " "])));
  p.classList.toggle("tr-hidden", trMode() === "replace");
}

async function translateChapter() {
  const key = `${S.book.id}:${S.ch}`, ch = S.ch;
  const paras = [...reader.querySelectorAll("p:not(.tr-para)")].filter((p) => p.querySelector(".cue")).slice(0, 400);
  const cache = trCache.get(key) || new Map();
  trCache.set(key, cache);
  const stop = () => !S.trChapter || S.ch !== ch || !key.startsWith(S.book?.id + ":"); // turned off or moved on
  $("#tr-chapter").classList.add("busy");
  try {
    let i = 0;
    while (i < paras.length) {
      if (stop()) return;
      const group = []; // whole paragraphs, about 40 sentences per request
      let n = 0;
      while (i < paras.length && (n === 0 || n < 40)) {
        const ss = paraSentences(paras[i]);
        group.push([paras[i], ss]);
        n += ss.length;
        i++;
      }
      const need = [...new Set(group.flatMap(([, ss]) => ss.map((s) => s.t)))].filter((t) => !cache.has(t));
      for (let k = 0; k < need.length; k += 40) {
        const part = need.slice(k, k + 40);
        const r = await api("/translate-batch", { method: "POST", body: { texts: part } });
        r.translations.forEach((t, j) => cache.set(part[j], { t, to: r.to }));
        if (stop()) return;
      }
      for (const [p, ss] of group) renderTranslated(p, ss, cache);
      syncTranslation();
    }
  } catch (e) {
    toast(e.message, "error");
  } finally {
    $("#tr-chapter").classList.remove("busy");
  }
}

// Light up the translated sentence that holds the line being spoken.
function syncTranslation() {
  if (!S.trChapter) return;
  const n = S.now;
  const tp = S.spans[n]?.parentElement?.nextElementSibling;
  const isTr = tp?.classList.contains("tr-para");
  const sent = isTr ? [...tp.querySelectorAll(".tr-sent")].find((s) => +s.dataset.from <= n && n <= +s.dataset.to) || null : null;
  if (sent !== trNow) { trNow?.classList.remove("now"); sent?.classList.add("now"); trNow = sent; }
  const para = isTr ? tp : null;
  if (para !== trPara) { trPara?.classList.remove("active"); para?.classList.add("active"); trPara = para; markRead(); }
}

// Paragraphs before the one being read are "read" (darkest in focus mode). Done here once per paragraph:
// the same rule as a CSS :has(~ p.active) made the browser recheck a whole 6-hour chapter on every change.
function markRead() {
  const kids = $("#reader").children;
  let last = -1;
  for (let k = 0; k < kids.length; k++) if (kids[k].classList.contains("active")) last = k;
  for (let k = 0; k < kids.length; k++) kids[k].classList.toggle("read", k < last && !kids[k].classList.contains("active")); // with a translation, the text above it is active too
  $("#reader").classList.toggle("following", last >= 0);
}

function clearChapterTranslation() {
  for (const p of reader.querySelectorAll(".tr-para")) p.remove();
  for (const p of reader.querySelectorAll(".tr-hidden")) p.classList.remove("tr-hidden");
  reader.classList.remove("tr-replace");
  trNow = trPara = null;
}

async function setTranslationMode(mode) {
  if (!mode) {
    S.trChapter = false;
    clearChapterTranslation();
  } else {
    if (!S.settings.translate) {
      const ok = await confirmBox("Turn on translation?", "Translating the chapter sends its text to Google Translate. Nothing else leaves this computer.", "Turn on");
      if (!ok) return;
      try { S.settings = await api("/settings", { method: "POST", body: { translate: true } }); } catch (e) { return toast(e.message, "error"); }
    }
    if (mode !== trMode()) { S.settings.tr_mode = mode; saveSetting({ tr_mode: mode }); }
    reader.classList.toggle("tr-replace", mode === "replace");
    for (const p of reader.querySelectorAll("p:not(.tr-para)")) {
      if (p.nextElementSibling?.classList.contains("tr-para")) p.classList.toggle("tr-hidden", mode === "replace");
    }
    if (!S.trChapter) { S.trChapter = true; translateChapter(); }
    syncText(true);
  }
  $("#tr-chapter").setAttribute("aria-pressed", String(S.trChapter));
}

$("#tr-chapter").addEventListener("click", (e) => {
  const r = e.currentTarget.getBoundingClientRect();
  const on = S.trChapter, mode = trMode();
  openMenu([
    { icon: "below", label: "Translation under each paragraph", checked: on && mode === "below", run: () => setTranslationMode("below") },
    { icon: "swap", label: "Translation instead of the text", checked: on && mode === "replace", run: () => setTranslationMode("replace") },
    on ? { sep: true } : null,
    on ? { icon: "off", label: "Turn off", run: () => setTranslationMode(null) } : null,
  ], r.right - 290, r.bottom + 4, { returnFocus: e.currentTarget });
});


// ---------- listening stats ----------
let listened = 0, lastTick = 0;
function countListening() {
  const now = performance.now();
  if (!audio.paused && lastTick) {
    const d = (now - lastTick) / 1000;
    if (d > 0 && d < 2) listened += d; // a seek or a sleeping PC does not count
  }
  lastTick = audio.paused ? 0 : now;
  if (listened >= 30 || savedAcc >= 30) flushListening();
}
function flushListening(beacon = false) {
  if (listened < 1 && savedAcc < 1) return;
  const body = { seconds: Math.round(listened), saved: Math.round(savedAcc * 10) / 10 };
  savedSession += savedAcc;
  listened = 0; savedAcc = 0;
  if (beacon) navigator.sendBeacon(`/api/stats?t=${encodeURIComponent(TOKEN)}`, new Blob([JSON.stringify(body)], { type: "application/json" }));
  else api("/stats", { method: "POST", body }).catch(() => {});
}
audio.addEventListener("timeupdate", countListening);
audio.addEventListener("pause", () => { lastTick = 0; flushListening(); });
window.addEventListener("pagehide", () => flushListening(true));

async function openStats() {
  await loadLibrary().catch(() => {});
  const days = S.stats || {};
  const key = (d) => d.toLocaleDateString("sv-SE"); // YYYY-MM-DD in local time, like the server
  const today = new Date();
  const back = (n) => { const d = new Date(today); d.setDate(d.getDate() - n); return d; };
  const sum = (n) => Array.from({ length: n }, (_, i) => days[key(back(i))] || 0).reduce((a, b) => a + b, 0);
  const all = Object.values(days).reduce((a, b) => a + b, 0);
  $("#stat-saved").textContent = S.saved >= 60 ? `Skipping pauses has saved you ${fmtLength(S.saved)} so far.` : "";
  $("#stat-nums").replaceChildren(...[["Today", sum(1)], ["Last 7 days", sum(7)], ["All time", all]].map(([k, v]) =>
    el("div", { class: "stat" }, el("span", { class: "stat-v" }, fmtLength(v)), el("span", { class: "stat-k" }, k))));
  const last = Array.from({ length: 14 }, (_, i) => back(13 - i));
  const max = Math.max(60, ...last.map((d) => days[key(d)] || 0));
  $("#stat-chart").setAttribute("aria-label", "Minutes listened per day, last 14 days");
  $("#stat-chart").replaceChildren(...last.map((d) => {
    const v = days[key(d)] || 0;
    return el("div", { class: "stat-col" + (v ? "" : " zero"), title: `${d.toLocaleDateString()}: ${fmtLength(v)}` },
      el("i", { style: `--h:${(v / max) * 100}%` }), el("span", {}, d.toLocaleDateString(undefined, { weekday: "narrow" })));
  }), ...(last.some((d) => days[key(d)]) ? [] : [el("p", { class: "stat-empty" }, "Nothing listened to in the last 14 days")]));
  const speed = S.settings.speed || 1;
  $("#stat-books").replaceChildren(...(S.lib || []).filter((b) => b.dur).map((b) => {
    const p = bookProgress(b);
    return el("div", { class: "stat-book" }, el("span", {}, b.title),
      el("span", {}, p >= 0.999 ? "Finished" : `${Math.round(p * 100)}% · about ${fmtLength((b.dur * (1 - p)) / speed)} left at ${speedLabel(speed)}`));
  }));
  $("#stats").showModal();
}
$("#open-stats").addEventListener("click", openStats);

$("#add-book").addEventListener("click", addBook);
$("#add-book-empty").addEventListener("click", addBook);
$("#show-path").addEventListener("click", showPathForm);
$("#show-path-empty").addEventListener("click", showPathForm);
$("#path-cancel").addEventListener("click", () => { $("#path-form").hidden = true; });
$("#path-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const v = $("#path-input").value.trim();
  if (!v) return $("#path-input").focus();
  if (await addPath(v)) { $("#path-input").value = ""; $("#path-form").hidden = true; }
});

function openSettings() {
  const sel = $("#lang");
  sel.replaceChildren(...Object.entries(S.langs || {}).map(([k, v]) => el("option", { value: k, selected: k === S.settings.lang }, v)));
  const targets = Object.entries(S.translateLangs || {});
  for (const [id, key] of [["#translate-to", "translate_to"], ["#translate-fallback", "translate_fallback"]]) {
    $(id).replaceChildren(...targets.map(([k, v]) => el("option", { value: k, selected: k === S.settings[key] }, v)));
  }
  $("#translate-on").checked = !!S.settings.translate;
  $("#auto-translate").checked = !!S.settings.auto_translate;
  $("#autoplay").checked = S.settings.autoplay !== false;
  $("#boost").checked = !!S.settings.boost;
  $("#pauses").value = pauseMode();
  $("#pause-speed").value = S.settings.pause_speed || 2.14;
  $("#pause-speed").style.setProperty("--p", (((S.settings.pause_speed || 2.14) - 1.25) / (5 - 1.25)) * 100 + "%");
  $("#pause-speed-out").textContent = speedLabel(S.settings.pause_speed || 2.14);
  $("#pause-speed-row").hidden = pauseMode() !== "speed";
  $("#focus").checked = S.settings.focus !== false;
  $("#covers").checked = S.settings.covers !== false;
  $("#auto-update").checked = S.settings.auto_update !== false;
  renderUpdate();
  $("#justify").checked = !!S.settings.justify;
  $("#hyphens").checked = !!S.settings.hyphens;
  $("#words").checked = S.settings.words !== false;
  for (const r of document.querySelectorAll('input[name="theme"]')) r.checked = r.value === (S.settings.theme || "warm");
  for (const r of document.querySelectorAll('input[name="font"]')) r.checked = r.value === (S.settings.font || "serif");
  $("#problems").textContent = S.problems ? `${S.problems} problem${S.problems === 1 ? "" : "s"} logged since Readalong started.` : "No problems logged since Readalong started.";
  $("#settings").classList.toggle("side", !$("#player").hidden); // next to the open book, so changes show in it
  $("#settings").showModal();
  $("#settings").scrollTop = 0;
}
for (const id of ["#open-settings", "#player-settings"]) $(id).addEventListener("click", openSettings);
// Shortcuts stack over Settings as a second modal, so closing them leaves Settings open.
$("#open-keys").addEventListener("click", () => {
  $("#settings").close();
  $("#keys").showModal();
  $("#keys").addEventListener("close", () => { $("#settings").showModal(); $("#open-keys").focus(); }, { once: true });
});
const saveSetting = (body) => api("/settings", { method: "POST", body }).then(() => Object.assign(S.settings, body)).catch((er) => toast(er.message, "error"));
$("#translate-on").addEventListener("change", (e) => saveSetting({ translate: e.target.checked }));
// appearance changes apply at once; the server keeps them
const saveLook = (body) => { Object.assign(S.settings, body); applyTextSize(); saveSetting(body).then(applyTextSize); };
for (const r of document.querySelectorAll('input[name="theme"]')) r.addEventListener("change", () => saveLook({ theme: r.value }));
for (const r of document.querySelectorAll('input[name="font"]')) r.addEventListener("change", () => saveLook({ font: r.value }));
$("#focus").addEventListener("change", (e) => saveLook({ focus: e.target.checked }));
$("#justify").addEventListener("change", (e) => saveLook({ justify: e.target.checked }));
$("#words").addEventListener("change", (e) => {
  saveSetting({ words: e.target.checked });
  S.settings.words = e.target.checked;
  if (!e.target.checked) { S.words = null; markWord(null); wordStatus(""); } else if (S.cues.length) loadWords(S.ch);
});
$("#hyphens").addEventListener("change", (e) => saveLook({ hyphens: e.target.checked }));
$("#covers").addEventListener("change", (e) => { saveLook({ covers: e.target.checked }); if (S.book) renderChapters(); renderLibrary(); });
for (const [id, key] of [["#line-height", "line_height"], ["#para-space", "para_space"], ["#width", "width"]]) {
  $(id).addEventListener("input", (e) => {
    S.settings[key] = +e.target.value;
    applyTextSize();
    clearTimeout(saveLook[key]);
    saveLook[key] = setTimeout(() => saveSetting({ [key]: +e.target.value }), 300); // save once the slider rests
  });
}
$("#reset-look").addEventListener("click", () => saveLook({ text_size: 20, line_height: 1.7, para_space: 1.15, width: 34, justify: false, hyphens: false, font: "serif", focus: true }));
$("#auto-translate").addEventListener("change", (e) => saveSetting({ auto_translate: e.target.checked }));
$("#boost").addEventListener("change", (e) => {
  S.settings.boost = e.target.checked;
  S.settings.volume = volumeNow(); // turning it off brings a boosted volume back to 100
  applyVolume();
  saveSetting({ boost: S.settings.boost, volume: S.settings.volume });
});
$("#autoplay").addEventListener("change", (e) => saveSetting({ autoplay: e.target.checked }));
$("#pauses").addEventListener("change", (e) => { setPauseMode(e.target.value); $("#pause-speed-row").hidden = e.target.value !== "speed"; });
$("#pause-speed").addEventListener("input", (e) => {
  const v = +e.target.value;
  S.settings.pause_speed = v;
  $("#pause-speed-out").textContent = speedLabel(v);
  e.target.style.setProperty("--p", ((v - 1.25) / (5 - 1.25)) * 100 + "%");
  clearTimeout(saveLook.ps);
  saveLook.ps = setTimeout(() => saveSetting({ pause_speed: v }), 300);
});
$("#update-btn").addEventListener("click", updateButton);
$("#auto-update").addEventListener("change", (e) => saveSetting({ auto_update: e.target.checked }));
$("#open-log").addEventListener("click", () => api("/reveal-log", { method: "POST" }).catch((er) => toast(er.message, "error")));
$("#translate-to").addEventListener("change", (e) => saveSetting({ translate_to: e.target.value }));
$("#translate-fallback").addEventListener("change", (e) => saveSetting({ translate_fallback: e.target.value }));
$("#lang").addEventListener("change", (e) => api("/settings", { method: "POST", body: { lang: e.target.value } }).then((s) => { S.settings = s; }).catch((er) => toast(er.message, "error")));
$("#text-size").addEventListener("input", (e) => setTextSize(+e.target.value));
// A click on the backdrop closes a dialog. The backdrop click targets the dialog itself, and so does
// a click in its padding, so check the position against the dialog's box.
for (const d of document.querySelectorAll("dialog")) d.addEventListener("click", (e) => {
  if (e.target !== d) return;
  const r = d.getBoundingClientRect();
  if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) d.close();
});

document.addEventListener("keydown", (e) => {
  if (document.querySelector("dialog[open]")) return;
  if (!$("#player").hidden && (e.key === "ContextMenu" || (e.shiftKey && e.key === "F10"))) { e.preventDefault(); openCtxFromKeyboard(); return; }
  if (e.ctrlKey || e.altKey || e.metaKey) return; // leave browser and system shortcuts alone
  if (e.key === "?" && !e.target.matches("input[type=text], select, textarea")) { e.preventDefault(); $("#keys").showModal(); return; }
  const typing = e.target.matches("input[type=text], input[type=search], select, textarea");
  if (typing) { if (e.key === "Escape") $("#path-form").hidden = true; return; }
  if ($("#player").hidden) { // the library: only play and pause, when a book is still open
    if (S.book && e.key === " " && !e.target.closest("button")) { e.preventDefault(); togglePlay(); }
    return;
  }
  switch (e.key) {
    case " ": e.preventDefault(); togglePlay(); break; // always play/pause, never re-press a focused button
    case "ArrowLeft": if (e.target.type === "range") return; e.preventDefault(); e.shiftKey ? loadChapter(S.ch - 1, 0, !audio.paused) : skip(-5); break;
    case "ArrowRight": if (e.target.type === "range") return; e.preventDefault(); e.shiftKey ? loadChapter(S.ch + 1, 0, !audio.paused) : skip(5); break;
    case "[": stepSpeed(-1); break;
    case "]": stepSpeed(1); break;
    case "-": setTextSize(S.settings.text_size - 2); break;
    case "+": case "=": setTextSize(S.settings.text_size + 2); break;
    case "f": case "F": resumeFollowing(); break;
    case "ArrowUp": if (e.target.type === "range") return; e.preventDefault(); stepVolume(1); break;
    case "ArrowDown": if (e.target.type === "range") return; e.preventDefault(); stepVolume(-1); break;
    case "m": case "M": toggleMute(); break;
    case "t": case "T": translateSelectionOrLine(); break;
    case "b": case "B": toggleBookmark(); break;
    case ",": case ".": { // previous / next line: the keyboard way to "click a line"
      if (!S.cues.length) return;
      const n = Math.max(0, Math.min(S.cues.length - 1, (S.now < 0 ? 0 : S.now) + (e.key === "." ? 1 : -1)));
      audio.currentTime = S.cues[n].s;
      resumeFollowing();
      syncText(true);
      break;
    }
    case "h": case "H": case "n": case "N": {
      const sel = readerSelection();
      if (!sel) return;
      e.preventDefault(); // or the letter lands in the note
      const h = addHighlight(getSelection().getRangeAt(0).cloneRange());
      if (h && e.key.toLowerCase() === "n") editNote(h);
      break;
    }
    case "Escape":
      if (!ctx.hidden) { closeCtx(); break; }
      if (!trPop.hidden) { closeTranslate(); break; }
      if (matchMedia("(max-width: 860px)").matches && chaptersOpen()) { setChaptersOpen(false); $("#toggle-chapters").focus(); }
      else backToLibrary();
      break;
    default: return;
  }
});

// ---------- tooltips ----------
// One small label of our own instead of the browser's. Titles are taken over the first time they are pointed at.
const tip = $("#tip");
let tipTimer = 0, tipFor = null, tipGone = 0;
function hideTip() {
  clearTimeout(tipTimer);
  if (tipFor && tip.matches(":popover-open")) { tip.hidePopover(); tipGone = Date.now(); }
  tipFor = null;
}
function showTip(n) {
  if (!n.isConnected || !ctx.hidden) return;
  const [, text, key] = n.dataset.tip.match(/^(.*?)(?:\s*\(([^()]+)\))?$/s);
  tip.replaceChildren(text, ...(key ? [el("kbd", {}, key)] : []));
  tip.showPopover(); // on the top layer, so it also shows over dialogs
  const r = n.getBoundingClientRect(), w = tip.offsetWidth, h = tip.offsetHeight;
  tip.style.left = Math.max(6, Math.min(innerWidth - w - 6, r.left + r.width / 2 - w / 2)) + "px";
  tip.style.top = (r.bottom + h + 12 > innerHeight ? r.top - h - 6 : r.bottom + 6) + "px";
}
function wantTip(target, wait) {
  const n = target.closest?.("[title], [data-tip]") || null;
  if (n?.hasAttribute("title")) { n.dataset.tip = n.title; n.removeAttribute("title"); }
  if (n === tipFor) return;
  hideTip();
  if (!n?.dataset.tip) return;
  tipFor = n;
  tipTimer = setTimeout(showTip, Date.now() - tipGone < 300 ? 0 : wait, n); // moving along a row shows the next one at once
}
document.addEventListener("pointerover", (e) => { if (e.pointerType === "mouse") wantTip(e.target, 450); });
let tabbed = false; // a tooltip on focus the app moved itself would cover what it just opened
document.addEventListener("keydown", (e) => { tabbed = e.key === "Tab"; }, true);
document.addEventListener("pointerdown", () => { tabbed = false; }, true);
document.addEventListener("focusin", (e) => { if (tabbed && e.target.matches(":focus-visible")) wantTip(e.target, 450); else hideTip(); });
for (const ev of ["pointerdown", "keydown", "wheel", "focusout"]) document.addEventListener(ev, hideTip, { capture: true, passive: true });
document.documentElement.addEventListener("pointerleave", hideTip);

// Drag and drop: the desktop app reports real folder paths through window.onNativeDrop.
let dragDepth = 0;
const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
window.addEventListener("dragenter", (e) => { if (!hasFiles(e)) return; dragDepth++; $("#drop").hidden = false; });
window.addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; $("#drop").hidden = true; } });
window.addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
// Capture phase: the desktop app's own drop handler stops the event before it reaches window otherwise.
window.addEventListener("drop", (e) => {
  if (!hasFiles(e)) return; // text dragged inside the page
  e.preventDefault();
  dragDepth = 0; $("#drop").hidden = true;
  if (S.inApp) addingToast = toast("Adding…", "info", 0);
  else toast("Dropping folders works in the Readalong app. Here, paste the folder path instead.", "error");
}, true);
let addingToast = null;
window.onNativeDrop = async ({ added, errors }) => {
  dragDepth = 0; $("#drop").hidden = true;
  addingToast?.remove(); addingToast = null;
  await loadLibrary();
  if (added.length) toast(added.length === 1 ? "Book added" : `${added.length} books added`);
  for (const er of errors) toast(er, "error", 7000);
  if (!$("#player").hidden && added.length) backToLibrary();
};

window.addEventListener("beforeunload", () => savePosition(true));

// ---------- start ----------
loadLibrary().then(poll).catch((e) => {
  const msg = $("#lib-loading");
  msg.textContent = "Couldn't open your library: " + e.message + (". Close Readalong and open it again; if it keeps happening, Settings > Problems has the log.");
  msg.setAttribute("role", "alert");
});
