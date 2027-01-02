// EmberOS web UI. No framework, no external assets; all text is inserted with textContent.
import { DAY_ORDER, currentLanguage, detectLanguage, setLanguage, t } from "./i18n.js";

const S = { csrf: null, setupRequired: false, authenticated: false, timers: [], scenes: [], status: null };

// ------------------------------------------------------------------ helpers

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "value") {
      // as an attribute too, so form.reset() returns to it
      if (tag === "input") el.setAttribute("value", String(v));
      el.value = v;
    }
    else if (k === "checked") el.checked = !!v;
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

const ICONS = {
  play: "M8 5v14l11-7z",
  pause: "M7 5h4v14H7zM13 5h4v14h-4z",
  stop: "M6 6h12v12H6z",
  vol: "M4 9v6h4l5 4V5L8 9H4zm12.5 3a4.5 4.5 0 0 0-2.5-4v8a4.5 4.5 0 0 0 2.5-4z",
  mute: "M4 9v6h4l5 4V5L8 9H4zm15.6 3 2.1-2.1-1.4-1.4-2.1 2.1-2.1-2.1-1.4 1.4 2.1 2.1-2.1 2.1 1.4 1.4 2.1-2.1 2.1 2.1 1.4-1.4z",
};
function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const p = document.createElementNS(ns, "path");
  p.setAttribute("d", ICONS[name]);
  svg.append(p);
  return svg;
}

class ApiError extends Error {
  constructor(status, code, message, extra) {
    super(message || code);
    this.status = status;
    this.code = code;
    this.extra = extra || {};
  }
}

async function api(method, path, body) {
  const headers = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET" && S.csrf) headers["X-CSRF-Token"] = S.csrf;
  let resp;
  try {
    resp = await fetch(`/api/v1${path}`, {
      method, headers, credentials: "same-origin",
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "network", "");
  }
  let data = null;
  try { data = await resp.json(); } catch { data = null; }
  if (!resp.ok) {
    const err = (data && data.error) || {};
    if (resp.status === 401 && S.authenticated) { S.authenticated = false; route(); }
    throw new ApiError(resp.status, err.code || "generic", err.message, err);
  }
  return data;
}

function errText(e) {
  if (!(e instanceof ApiError)) return t("err_generic");
  const key = `err_${e.code}`;
  const txt = t(key, { s: e.extra.retry_after || "", msg: e.message || "" });
  return txt === key ? (e.message || t("err_generic")) : txt;
}

let toastTimer = null;
function toast(msg, bad = false) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.className = bad ? "toast bad" : "toast";
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 3500);
}

function every(ms, fn) {
  const id = setInterval(fn, ms);
  S.timers.push(id);
}
function clearTimers() {
  S.timers.forEach(clearInterval);
  S.timers = [];
}

function debounce(fn, ms) {
  let id = null;
  return (...a) => { clearTimeout(id); id = setTimeout(() => fn(...a), ms); };
}

function sceneName(sc) {
  if (!sc) return "";
  const tr = sc.translations && sc.translations[currentLanguage()];
  return (tr && tr.name) || sc.name;
}

function fmtUptime(s) {
  if (s == null) return "–";
  const d = Math.floor(s / 86400), hh = Math.floor((s % 86400) / 3600), mm = Math.floor((s % 3600) / 60);
  return d ? `${d} ${t("days_short")} ${hh} ${t("hours")}` : `${hh} ${t("hours")} ${mm} ${t("minutes")}`;
}

function fmtTime(iso) {
  try {
    return new Date(iso).toLocaleString(currentLanguage() === "he" ? "he-IL" : undefined,
      { weekday: "short", hour: "2-digit", minute: "2-digit" });
  } catch { return iso; }
}

function translateStatic() {
  document.querySelectorAll("[data-t]").forEach((el) => { el.textContent = t(el.dataset.t); });
}

// ------------------------------------------------------------------ auth views

function authShell(titleKey, ...content) {
  const logo = document.querySelector(".logo").cloneNode(true);
  logo.setAttribute("class", "logo-big");
  return h("section", { class: "auth" },
    logo,
    h("h1", { text: t(titleKey) }),
    h("p", { class: "tag", text: t("app_tagline") }),
    h("div", { class: "card" }, ...content),
    location.protocol === "https:" ? null : h("p", { class: "note", text: t("http_note") }),
    langSwitch(),
  );
}

function langSwitch() {
  const sel = h("select", { "aria-label": t("language"), onchange: (e) => { setLanguage(e.target.value); translateStatic(); route(); } },
    h("option", { value: "he", text: "עברית" }), h("option", { value: "en", text: "English" }));
  sel.value = currentLanguage();
  return h("div", { class: "row", style: null }, h("label", { text: t("language") }), sel);
}

function setupView() {
  const err = h("div", { class: "error", role: "alert" });
  const code = h("input", { type: "text", class: "code", inputmode: "numeric", autocomplete: "one-time-code", maxlength: "7", required: true, id: "code" });
  const pw = h("input", { type: "password", autocomplete: "new-password", required: true, minlength: "8", id: "pw" });
  const pw2 = h("input", { type: "password", autocomplete: "new-password", required: true, id: "pw2" });
  const submit = h("button", { class: "primary", type: "submit", text: t("setup_submit") });
  const form = h("form", {
    onsubmit: async (e) => {
      e.preventDefault();
      err.textContent = "";
      if (pw.value !== pw2.value) { err.textContent = t("err_password_mismatch"); return; }
      submit.disabled = true;
      try {
        const r = await api("POST", "/auth/setup", { code: code.value, password: pw.value });
        S.csrf = r.csrf; S.authenticated = true; S.setupRequired = false;
        location.hash = "#/";
        route();
      } catch (ex) { err.textContent = errText(ex); } finally { submit.disabled = false; }
    },
  },
    h("p", { class: "muted", text: t("setup_intro") }),
    h("label", { for: "code", text: t("setup_code") }), code,
    h("label", { for: "pw", text: t("password_new") }), pw,
    h("div", { class: "hint", text: t("password_hint") }),
    h("label", { for: "pw2", text: t("password_repeat") }), pw2,
    err, h("div", { class: "row" }, submit));
  return authShell("setup_title", form);
}

function loginView() {
  const err = h("div", { class: "error", role: "alert" });
  const pw = h("input", { type: "password", autocomplete: "current-password", required: true, id: "pw" });
  const submit = h("button", { class: "primary", type: "submit", text: t("login_submit") });
  const form = h("form", {
    onsubmit: async (e) => {
      e.preventDefault();
      err.textContent = "";
      submit.disabled = true;
      try {
        const r = await api("POST", "/auth/login", { password: pw.value });
        S.csrf = r.csrf; S.authenticated = true;
        route();
      } catch (ex) { err.textContent = errText(ex); } finally { submit.disabled = false; }
    },
  }, h("label", { for: "pw", text: t("password") }), pw, err, h("div", { class: "row" }, submit));
  return authShell("login_title", form);
}

// ------------------------------------------------------------------ home

function stateLabel(st) {
  if (!st || st.available === false) return t("player_unavailable");
  return t(`state_${st.state}`);
}

function updateTop(st) {
  const el = document.getElementById("top-status");
  el.replaceChildren();
  if (!st) return;
  const cls = !st || st.available === false ? "unavailable" : st.state;
  const sc = st.scene ? S.scenes.find((x) => x.id === st.scene.id) || st.scene : null;
  el.append(h("span", { class: `state-dot ${cls}` }), `${stateLabel(st)}${sc ? " · " + sceneName(sc) : ""}`);
}

function homeView() {
  const root = h("div");
  const art = h("img", { class: "art", alt: "" });
  const title = h("div", { class: "title" });
  const sub = h("div", { class: "muted" });
  const playBtn = h("button", { class: "icon primary", "aria-label": t("play") });
  const stopBtn = h("button", { class: "icon", "aria-label": t("stop"), title: t("stop") }, icon("stop"));
  const muteBtn = h("button", { class: "icon", "aria-label": t("mute") });
  const vol = h("input", { type: "range", min: "0", max: "100", step: "1", "aria-label": t("volume") });
  const volOut = h("output");
  let dragging = false;
  const fitSeg = h("div", { class: "seg", role: "group", "aria-label": t("fit") });
  const tvRow = h("div", { class: "row" });
  const notice = h("div", { class: "note", hidden: true });
  const jobsNote = h("a", { class: "note", href: "#/upload", hidden: true });
  const grid = h("div", { class: "grid" });
  const invalid = h("div");

  ["fit", "fill", "stretch"].forEach((f) => fitSeg.append(h("button", {
    "data-fit": f, text: t(`fit_${f}`),
    onclick: () => act(() => api("PUT", "/player/fit", { fit: f })),
  })));

  async function act(fn, okMsg) {
    try { await fn(); if (okMsg) toast(okMsg); await refresh(); } catch (e) { toast(errText(e), true); }
  }

  playBtn.addEventListener("click", () => {
    const p = S.status && S.status.player;
    act(() => api("POST", p && p.state === "playing" ? "/player/pause" : "/player/play"));
  });
  stopBtn.addEventListener("click", () => act(() => api("POST", "/player/stop")));
  muteBtn.addEventListener("click", () => act(() => api("PUT", "/player/mute", { muted: "toggle" })));
  const sendVol = debounce((v) => api("PUT", "/player/volume", { volume: v }).catch((e) => toast(errText(e), true)), 200);
  vol.addEventListener("input", () => { dragging = true; volOut.textContent = vol.value; sendVol(Number(vol.value)); });
  vol.addEventListener("change", () => { setTimeout(() => { dragging = false; }, 800); });

  const now = h("section", { class: "card now" }, art, h("div", { class: "body" },
    title, sub, notice, jobsNote,
    h("div", { class: "controls" }, playBtn, stopBtn, muteBtn, h("div", { class: "grow" })),
    h("div", { class: "volume" }, h("span", { class: "muted", text: t("volume") }), vol, volOut),
    h("div", { class: "row", style: null }, h("span", { class: "muted", text: t("fit") }), fitSeg),
    tvRow));
  root.append(now, h("h2", { text: t("scenes_title") }), grid, invalid);

  function renderNow() {
    const st = S.status && S.status.player;
    updateTop(st);
    const avail = st && st.available !== false;
    const sc = avail && st.scene ? S.scenes.find((x) => x.id === st.scene.id) : null;
    title.textContent = sc ? sceneName(sc) : (avail && st.scene ? st.scene.name : "—");
    sub.replaceChildren(h("span", { class: `state-dot ${avail ? st.state : "unavailable"}` }), stateLabel(st));
    if (sc && sc.preview) { const src = `/api/v1/scenes/${encodeURIComponent(sc.id)}/preview`; if (art.getAttribute("src") !== src) art.src = src; }
    else art.removeAttribute("src");
    const jobs = (S.status && S.status.jobs) || [];
    jobsNote.hidden = !jobs.length;
    if (jobs.length) {
      const j = jobs[0];
      jobsNote.textContent = j.state === "running"
        ? t("home_converting", { name: j.name, pct: Math.round(j.progress * 100), stage: t(`stage_${j.stage}`) })
        : t("home_queued", { name: j.name });
    }
    notice.hidden = !(avail && st.fallback_active);
    notice.textContent = t("fallback_active");
    const playing = avail && st.state === "playing";
    playBtn.replaceChildren(icon(playing ? "pause" : "play"));
    playBtn.setAttribute("aria-label", t(playing ? "pause" : "play"));
    playBtn.title = t(playing ? "pause" : "play");
    [playBtn, stopBtn, muteBtn, vol].forEach((b) => { b.disabled = !avail; });
    if (avail) {
      const muted = st.user.muted;
      muteBtn.replaceChildren(icon(muted ? "mute" : "vol"));
      muteBtn.setAttribute("aria-label", t(muted ? "unmute" : "mute"));
      muteBtn.title = t(muted ? "unmute" : "mute");
      if (!dragging) { vol.value = st.user.volume; volOut.textContent = st.user.volume; }
      const fit = st.user.video_fit || "fit";
      fitSeg.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.fit === fit)));
      const pc = st.display && st.display.power_control;
      tvRow.replaceChildren();
      if (pc && pc.available) {
        tvRow.append(h("span", { class: "muted", text: t("tv") }),
          h("button", { text: t("tv_on"), onclick: () => tvPower("on") }),
          h("button", { text: t("tv_standby"), onclick: () => tvPower("standby") }));
      }
    }
    grid.querySelectorAll(".scene").forEach((c) => c.classList.toggle("active", avail && c.dataset.id === st.desired_scene));
  }

  async function tvPower(p) {
    try {
      const r = await api("POST", `/display/${p}`);
      if (r.sent) toast(t("tv_sent"));
      else {
        const key = `tv_reason_${r.reason}`;
        const txt = t(key);
        toast(txt === key ? `${t("tv_failed")}: ${r.message || ""}` : txt, true);
      }
    } catch (e) { toast(errText(e), true); }
  }

  function renderScenes(data) {
    grid.replaceChildren();
    if (!data.scenes.length) grid.append(h("p", { class: "muted", text: t("no_scenes") }));
    for (const sc of data.scenes) {
      const badges = [];
      if (sc.user) badges.push(h("span", { class: "badge accent", text: t("user_scene") }));
      if (sc.category === "test") badges.push(h("span", { class: "badge", text: t("test_scene") }));
      else if (sc.synthetic) badges.push(h("span", { class: "badge", text: t("synthetic") }));
      const playIt = () => act(() => api("POST", `/scenes/${encodeURIComponent(sc.id)}/activate`));
      const thumb = sc.preview
        ? h("button", { class: "thumb", "aria-label": `${t("scene_play")} ${sceneName(sc)}`, onclick: playIt },
          h("img", { class: "thumb", src: `/api/v1/scenes/${encodeURIComponent(sc.id)}/preview`, alt: "", loading: "lazy" }))
        : h("button", { class: "thumb", "aria-label": `${t("scene_play")} ${sceneName(sc)}`, onclick: playIt });
      const actions = h("div", { class: "actions" }, h("button", { text: t("scene_play"), onclick: playIt }));
      if (sc.category !== "test") {
        actions.append(h("a", {
          class: "btn", href: `/api/v1/scenes/${encodeURIComponent(sc.id)}/package`,
          download: `${sc.id}.emberscene`, title: t("scene_export_hint"), text: t("scene_export"),
        }));
      }
      if (sc.user) {
        actions.append(h("button", {
          class: "danger", text: t("scene_delete"),
          onclick: () => {
            if (!confirm(t("scene_delete_confirm", { name: sceneName(sc) }))) return;
            act(async () => { await api("DELETE", `/scenes/${encodeURIComponent(sc.id)}`); await loadScenes(); });
          },
        }));
      }
      grid.append(h("article", { class: "scene", "data-id": sc.id }, thumb,
        h("div", { class: "meta" }, h("div", { class: "name" }, sceneName(sc), ...badges), actions)));
    }
    invalid.replaceChildren();
    if (data.invalid.length) {
      invalid.append(h("p", { class: "muted", text: t("invalid_scenes") }),
        h("ul", { class: "log" }, data.invalid.map((x) => h("li", { text: `${x.path}: ${x.error}` }))));
    }
  }

  async function loadScenes() {
    const data = await api("GET", "/scenes");
    S.scenes = data.scenes;
    renderScenes(data);
  }

  async function refresh() {
    try { S.status = await api("GET", "/status"); } catch (e) { S.status = { player: { available: false } }; }
    renderNow();
  }

  (async () => {
    try { await loadScenes(); } catch (e) { toast(errText(e), true); }
    await refresh();
  })();
  every(3000, refresh);
  return root;
}

// ------------------------------------------------------------------ upload

function jobsBox() {
  const box = h("section", { class: "card" }, h("h2", { text: t("jobs_title") }));
  const list = h("div");
  box.append(list);
  box.hidden = true;
  async function load() {
    let data;
    try { data = await api("GET", "/jobs"); } catch { return; }
    box.hidden = !data.jobs.length;
    list.replaceChildren(...data.jobs.map((j) => {
      const active = j.state === "queued" || j.state === "running";
      const bar = h("div", { class: "bar" }, h("i"));
      bar.firstChild.style.width = `${Math.round((j.state === "done" ? 1 : j.progress) * 100)}%`;
      const label = j.state === "running" ? `${t("stage_" + j.stage)} ${Math.round(j.progress * 100)}%` : t(`job_${j.state}`);
      return h("div", { class: "job" },
        h("div", { class: "row spread" }, h("strong", { text: j.name }), h("span", { class: j.state === "failed" ? "bad" : "muted", text: label })),
        active ? bar : null,
        j.error ? h("div", { class: "error", text: j.error }) : null,
        active ? h("div", { class: "row" }, h("button", {
          text: t("job_cancel"),
          onclick: async () => { try { await api("POST", `/jobs/${j.id}/cancel`); load(); } catch (e) { toast(errText(e), true); } },
        })) : null);
    }));
  }
  load();
  every(2000, load);
  return { box, load };
}

function uploadView() {
  const err = h("div", { class: "error", role: "alert" });
  const video = h("input", { type: "file", accept: "video/*,.mkv,.mov,.mp4,.m4v,.webm,.avi,.mts,.ts", required: true, id: "video" });
  const name = h("input", { type: "text", maxlength: "80", required: true, id: "name" });
  const start = h("input", { type: "number", min: "0", step: "1", value: "0", id: "start" });
  const duration = h("input", { type: "number", min: "2", max: "1800", step: "1", value: "60", id: "duration" });
  const crossfade = h("input", { type: "number", min: "0", max: "10", step: "0.5", value: "1.5", id: "crossfade" });
  const audio = h("input", { type: "file", accept: "audio/*,.flac,.ogg,.opus,.m4a,.mp3,.wav", id: "audio" });
  const noAudio = h("input", { type: "checkbox", id: "noaudio" });
  const gain = h("input", { type: "number", min: "-20", max: "20", step: "1", value: "0", id: "gain" });
  const license = h("select", { id: "license" },
    h("option", { value: "LicenseRef-personal-use", text: t("license_personal") }),
    h("option", { value: "CC0-1.0", text: "CC0 1.0" }),
    h("option", { value: "CC-BY-4.0", text: "CC BY 4.0" }),
    h("option", { value: "CC-BY-SA-4.0", text: "CC BY-SA 4.0" }));
  const creator = h("input", { type: "text", maxlength: "100", id: "creator" });
  const source = h("input", { type: "url", maxlength: "500", id: "source", placeholder: "https://" });
  const play = h("input", { type: "checkbox", id: "play", checked: true });
  const bar = h("div", { class: "bar", hidden: true }, h("i"));
  const progress = h("div", { class: "muted" });
  const submit = h("button", { class: "primary", type: "submit", text: t("upload_submit") });
  const jobs = jobsBox();

  video.addEventListener("change", () => {
    if (!name.value && video.files[0]) name.value = video.files[0].name.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ").slice(0, 80);
  });

  const form = h("form", {
    onsubmit: (e) => {
      e.preventDefault();
      err.textContent = "";
      if (!video.files[0]) return;
      const dur = Number(duration.value) || 60;
      // the loop seam needs a segment at least three times the crossfade
      const xf = Math.min(Number(crossfade.value) || 0, Math.floor((dur / 3) * 2) / 2);
      if (xf !== Number(crossfade.value)) crossfade.value = String(xf);
      const meta = {
        name: name.value.trim(), start: Number(start.value) || 0, duration: dur,
        crossfade: xf, audio_gain: Number(gain.value) || 0, no_audio: noAudio.checked,
        license: license.value, creator: creator.value.trim() || null, source_url: source.value.trim() || null,
        play: play.checked,
      };
      const fd = new FormData();
      fd.append("meta", new Blob([JSON.stringify(meta)], { type: "application/json" }));
      fd.append("video", video.files[0]);
      if (audio.files[0]) fd.append("audio", audio.files[0]);
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/v1/uploads");
      xhr.setRequestHeader("X-CSRF-Token", S.csrf || "");
      bar.hidden = false;
      submit.disabled = true;
      xhr.upload.onprogress = (ev) => {
        if (!ev.lengthComputable) return;
        const pct = Math.round((ev.loaded / ev.total) * 100);
        bar.firstChild.style.width = `${pct}%`;
        progress.textContent = t("upload_sending", { pct });
      };
      xhr.onload = () => {
        submit.disabled = false;
        let data = null;
        try { data = JSON.parse(xhr.responseText); } catch { data = null; }
        if (xhr.status === 202) {
          progress.textContent = `${t("upload_done")} ${t("upload_hint_time")}`;
          form.reset();
          play.checked = true;
          jobs.load();
        } else {
          const er = (data && data.error) || {};
          err.textContent = errText(new ApiError(xhr.status, er.code || "generic", er.message, er));
          bar.hidden = true;
          progress.textContent = "";
        }
      };
      xhr.onerror = () => { submit.disabled = false; err.textContent = t("err_network"); bar.hidden = true; };
      xhr.send(fd);
    },
  },
    h("label", { for: "video", text: t("upload_video") }), video,
    h("label", { for: "name", text: t("upload_name") }), name,
    h("div", { class: "two" },
      h("div", {}, h("label", { for: "start", text: t("upload_start") }), start),
      h("div", {}, h("label", { for: "duration", text: t("upload_duration") }), duration)),
    h("label", { for: "crossfade", text: t("upload_crossfade") }), crossfade,
    h("div", { class: "hint", text: t("upload_crossfade_hint") }),
    h("details", {}, h("summary", { text: t("advanced") }),
      h("label", { for: "audio", text: t("upload_audio") }), audio,
      h("div", { class: "hint", text: t("upload_audio_hint") }),
      h("label", { class: "check" }, noAudio, t("upload_no_audio")),
      h("label", { for: "gain", text: t("upload_gain") }), gain,
      h("label", { for: "license", text: t("upload_license") }), license,
      h("label", { for: "creator", text: t("upload_creator") }), creator,
      h("label", { for: "source", text: t("upload_source") }), source),
    h("label", { class: "check" }, play, t("upload_play")),
    err, bar, progress,
    h("div", { class: "row" }, submit));
  return h("div", {},
    h("h1", { text: t("upload_title") }),
    h("p", { class: "muted", text: t("upload_intro") }),
    h("section", { class: "card" }, form),
    jobs.box,
    packageCard());
}

function packageCard() {
  const err = h("div", { class: "error", role: "alert" });
  const file = h("input", { type: "file", accept: ".emberscene,.zip", required: true, id: "package" });
  const bar = h("div", { class: "bar", hidden: true }, h("i"));
  const progress = h("div", { class: "muted" });
  const submit = h("button", { class: "primary", type: "submit", text: t("package_submit") });

  function send(replace) {
    const fd = new FormData();
    fd.append("package", file.files[0]);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/v1/packages${replace ? "?replace=1" : ""}`);
    xhr.setRequestHeader("X-CSRF-Token", S.csrf || "");
    bar.hidden = false;
    submit.disabled = true;
    xhr.upload.onprogress = (ev) => {
      if (!ev.lengthComputable) return;
      const pct = Math.round((ev.loaded / ev.total) * 100);
      bar.firstChild.style.width = `${pct}%`;
      progress.textContent = pct < 100 ? t("upload_sending", { pct }) : t("package_checking");
    };
    xhr.onload = () => {
      submit.disabled = false;
      bar.hidden = true;
      progress.textContent = "";
      let data = null;
      try { data = JSON.parse(xhr.responseText); } catch { data = null; }
      if (xhr.status === 200 && data) {
        toast(t("package_done", { name: data.name }));
        form.reset();
        return;
      }
      const er = (data && data.error) || {};
      if (xhr.status === 409 && er.code === "exists" && !replace) {
        if (confirm(t("package_replace_confirm"))) send(true);
        return;
      }
      err.textContent = errText(new ApiError(xhr.status, er.code || "generic", er.message, er));
    };
    xhr.onerror = () => { submit.disabled = false; bar.hidden = true; err.textContent = t("err_network"); };
    xhr.send(fd);
  }

  const form = h("form", {
    onsubmit: (e) => {
      e.preventDefault();
      err.textContent = "";
      if (file.files[0]) send(false);
    },
  },
    h("label", { for: "package", text: t("package_file") }), file,
    err, bar, progress,
    h("div", { class: "row" }, submit));
  return h("section", { class: "card" },
    h("h2", { text: t("package_title") }),
    h("p", { class: "muted", text: t("package_intro") }),
    form);
}

// ------------------------------------------------------------------ schedule

function scheduleView() {
  const root = h("div", {}, h("h1", { text: t("schedule_title") }), h("p", { class: "muted", text: t("schedule_intro") }));
  const info = h("div", { class: "muted" });
  const enabled = h("input", { type: "checkbox", id: "sch-on" });
  const list = h("div");
  let rules = [];
  let scenes = [];

  function ruleEditor(rule, idx) {
    const days = h("div", { class: "days", role: "group", "aria-label": t("rule_days") });
    for (const d of DAY_ORDER[currentLanguage()]) {
      const b = h("button", { type: "button", text: t(`day_${d}`), "aria-pressed": String(rule.days.includes(d)) });
      b.addEventListener("click", () => {
        rule.days = rule.days.includes(d) ? rule.days.filter((x) => x !== d) : [...rule.days, d].sort();
        b.setAttribute("aria-pressed", String(rule.days.includes(d)));
      });
      days.append(b);
    }
    const nameIn = h("input", { type: "text", maxlength: "60", value: rule.name, oninput: (e) => { rule.name = e.target.value; } });
    const from = h("input", { type: "time", value: rule.start, onchange: (e) => { rule.start = e.target.value; renderHint(); } });
    const to = h("input", { type: "time", value: rule.end, onchange: (e) => { rule.end = e.target.value; renderHint(); } });
    const hint = h("div", { class: "hint" });
    function renderHint() { hint.textContent = rule.end < rule.start ? t("rule_overnight") : ""; }
    renderHint();
    const action = h("select", {}, ["play", "stop", "standby"].map((a) => h("option", { value: a, text: t(`action_${a}`) })));
    action.value = rule.action;
    const sceneSel = h("select", {}, h("option", { value: "", text: t("rule_scene_keep") }),
      scenes.map((sc) => h("option", { value: sc.id, text: sceneName(sc) })));
    sceneSel.value = rule.scene || "";
    const volSel = h("input", { type: "number", min: "0", max: "100", placeholder: t("rule_volume_keep"), value: rule.volume ?? "" });
    const playOpts = h("div", { class: "two" },
      h("div", {}, h("label", { text: t("rule_scene") }), sceneSel),
      h("div", {}, h("label", { text: t("rule_volume") }), volSel));
    const sync = () => {
      rule.action = action.value;
      playOpts.hidden = rule.action !== "play";
      rule.scene = rule.action === "play" && sceneSel.value ? sceneSel.value : null;
      rule.volume = rule.action === "play" && volSel.value !== "" ? Math.max(0, Math.min(100, Number(volSel.value))) : null;
    };
    [action, sceneSel, volSel].forEach((el) => el.addEventListener("change", sync));
    sync();
    const on = h("input", { type: "checkbox", checked: rule.enabled, onchange: (e) => { rule.enabled = e.target.checked; } });
    return h("div", { class: "rule" },
      h("div", { class: "row spread" },
        h("label", { class: "check" }, on, t("rule_enabled")),
        h("button", { type: "button", class: "danger", text: t("rule_delete"), onclick: () => { rules.splice(idx, 1); render(); } })),
      h("label", { text: t("rule_name") }), nameIn,
      h("label", { text: t("rule_days") }), days,
      h("div", { class: "two" }, h("div", {}, h("label", { text: t("rule_from") }), from), h("div", {}, h("label", { text: t("rule_to") }), to)),
      hint,
      h("label", { text: t("rule_action") }), action,
      playOpts);
  }

  function render() {
    list.replaceChildren(...rules.map(ruleEditor));
  }

  const add = h("button", {
    type: "button", text: t("rule_add"),
    onclick: () => { rules.push({ name: "", days: [0, 1, 2, 3, 4, 5, 6], start: "23:00", end: "07:00", action: "standby", scene: null, volume: null, enabled: true }); render(); },
  });
  const save = h("button", {
    class: "primary", type: "button", text: t("schedule_save"),
    onclick: async () => {
      try {
        const r = await api("PUT", "/schedule", { enabled: enabled.checked, rules });
        rules = r.rules;
        render();
        toast(t("saved"));
        loadInfo();
      } catch (e) { toast(e.code === "invalid_schedule" ? t("err_invalid_schedule", { msg: e.message }) : errText(e), true); }
    },
  });

  async function loadInfo() {
    try {
      const st = await api("GET", "/status");
      const sch = st.schedule;
      const active = sch.active_rule ? rules.find((r) => r.id === sch.active_rule) : null;
      info.replaceChildren(...[
        h("div", { text: active ? t("schedule_now", { rule: active.name || t(`action_${active.action}`) }) : t("schedule_none_active") }),
        sch.next_change ? h("div", { text: t("schedule_next", { time: fmtTime(sch.next_change) }) }) : null,
        sch.last_error ? h("div", { class: "bad", text: sch.last_error }) : null,
      ].filter(Boolean));
    } catch { /* shown elsewhere */ }
  }

  (async () => {
    try {
      const [sch, sc] = await Promise.all([api("GET", "/schedule"), api("GET", "/scenes")]);
      scenes = sc.scenes;
      rules = sch.rules;
      enabled.checked = sch.enabled;
      root.querySelector(".tz").textContent = `${t("timezone")}: ${sch.timezone}`;
      render();
      loadInfo();
    } catch (e) { toast(errText(e), true); }
  })();

  root.append(
    h("section", { class: "card" },
      h("label", { class: "check" }, enabled, t("schedule_enabled")),
      info, h("div", { class: "hint tz" })),
    h("section", { class: "card" }, list, h("div", { class: "row" }, add)),
    h("div", { class: "row" }, save));
  return root;
}

// ------------------------------------------------------------------ system

function systemView() {
  const root = h("div", {}, h("h1", { text: t("system_title") }));
  const dl = h("dl", { class: "kv" });
  const log = h("ul", { class: "log" });
  root.append(h("section", { class: "card" }, dl));

  function kv(k, v, cls) { dl.append(h("dt", { text: k }), h("dd", { class: cls || null, dir: "auto", text: v ?? "–" })); }

  (async () => {
    try {
      const [sys, st] = await Promise.all([api("GET", "/system"), api("GET", "/status")]);
      const p = st.player || {};
      const d = sys.device || {};
      dl.replaceChildren();
      kv(t("version"), sys.version);
      kv(t("hostname"), sys.hostname);
      kv(t("address"), sys.ip ? `http://${sys.ip}` : null);
      kv(t("timezone"), sys.timezone);
      if (d.temperature_c != null) kv(t("temperature"), `${d.temperature_c} °C`, d.temperature_c > 75 ? "bad" : null);
      if (d.throttled) {
        const flags = d.throttled.flags || [];
        kv(t("throttling"), flags.length ? flags.join(", ") : t("throttling_ok"), flags.length ? "warn" : "ok");
      }
      if (d.memory_mb) kv(t("memory"), `${d.memory_mb.available} / ${d.memory_mb.total} ${t("mb")}`);
      if (d.disk) kv(t("disk"), d.disk.free_mb != null ? `${d.disk.free_mb} ${t("mb")}` : null);
      kv(t("your_scenes_size"), `${sys.storage.user_scenes_mb} ${t("mb")}`);
      kv(t("uptime"), fmtUptime(d.uptime_s));
      if (p.player) {
        kv(t("decoder"), `${p.player.hwdec || "–"} (${p.player.hardware_decoding ? t("hw_decoding") : t("sw_decoding")})`);
        kv(t("dropped"), String(p.player.dropped_frames ?? "–"));
      }
      if (p.display) kv(t("display"), p.display.connected ? `${p.display.connector}` : t("state_waiting_for_display"));
      if (p.display && p.display.power_control) kv(t("tv"), p.display.power_control.available ? "HDMI-CEC" : t("tv_unsupported"));
      log.replaceChildren(...sys.audit.map((a) => h("li", { dir: "auto", text: `${new Date(a.t * 1000).toLocaleString()} · ${a.event}${a.detail ? " · " + a.detail : ""}` })));
    } catch (e) { toast(errText(e), true); }
  })();

  // security
  const err = h("div", { class: "error", role: "alert" });
  const cur = h("input", { type: "password", autocomplete: "current-password", required: true });
  const nw = h("input", { type: "password", autocomplete: "new-password", required: true, minlength: "8" });
  const nw2 = h("input", { type: "password", autocomplete: "new-password", required: true });
  const form = h("form", {
    onsubmit: async (e) => {
      e.preventDefault();
      err.textContent = "";
      if (nw.value !== nw2.value) { err.textContent = t("err_password_mismatch"); return; }
      try { await api("POST", "/auth/password", { current: cur.value, new: nw.value }); form.reset(); toast(t("password_changed")); } catch (ex) { err.textContent = errText(ex); }
    },
  },
    h("label", { text: t("password_current") }), cur,
    h("label", { text: t("password_new") }), nw,
    h("div", { class: "hint", text: t("password_hint") }),
    h("label", { text: t("password_repeat") }), nw2,
    err, h("div", { class: "row" }, h("button", { type: "submit", text: t("change_password") })));
  const restart = h("button", { text: t("restart"), onclick: async () => { try { await api("POST", "/player/restart"); toast("OK"); } catch (e) { toast(errText(e), true); } } });
  const logout = h("button", {
    class: "danger", text: t("logout"),
    onclick: async () => { try { await api("POST", "/auth/logout"); } catch { /* ignore */ } S.authenticated = false; S.csrf = null; route(); },
  });
  root.append(
    h("h2", { text: t("device") }), deviceSection(),
    h("h2", { text: t("clock_title") }), clockSection(),
    h("h2", { text: "Wi-Fi" }), wifiSection(),
    h("h2", { text: "Home Assistant" }), haSection(),
    h("h2", { text: t("alerts_title") }), alertsSection(),
    h("h2", { text: t("storage_title") }), storageSection(),
    h("h2", { text: t("backup_title") }), backupSection(),
    h("h2", { text: t("security") }), httpsSection(), h("section", { class: "card" }, form),
    h("h2", { text: t("language") }), h("section", { class: "card" }, langSwitch()),
    h("section", { class: "card row" }, restart, logout),
    h("h2", { text: t("activity") }), h("section", { class: "card" }, log));
  return root;
}

// ------------------------------------------------------------------ Home Front Command alerts

function alertsSection() {
  const box = h("section", { class: "card" }, h("p", { class: "muted", text: t("loading") }));
  let a = null;
  const send = async (patch) => {
    try { a = await api("PUT", "/player/alerts", patch).then((r) => r.value); render(); } catch (e) { toast(errText(e), true); render(); }
  };
  function check(key, labelKey) {
    return h("label", { class: "check" },
      h("input", { type: "checkbox", checked: a[key], onchange: (e) => send({ [key]: e.target.checked }) }), t(labelKey));
  }
  const test = (level) => h("button", {
    text: t(`alerts_test_${level}`),
    onclick: async () => { try { await api("POST", "/player/alert-test", { level }); toast(t("alerts_test_sent")); } catch (e) { toast(errText(e), true); } },
  });
  function render() {
    if (!a) return;
    const lang = h("select", { onchange: (e) => send({ language: e.target.value }) },
      h("option", { value: "he", text: "עברית" }), h("option", { value: "en", text: "English" }));
    lang.value = a.language;
    box.replaceChildren(
      h("p", { class: "note", text: t("alerts_disclaimer") }),
      check("enabled", "alerts_enable"),
      check("mute", "alerts_mute"),
      check("tv_on", "alerts_tv_on"),
      h("label", { text: t("alerts_language") }), lang,
      h("div", { class: "hint", text: t("alerts_how") }),
      h("label", { text: t("alerts_test") }),
      h("div", { class: "row" }, test("pre_alert"), test("alert"), test("end")),
    );
  }
  (async () => {
    try {
      const st = await api("GET", "/status");
      if (!st.player || st.player.available === false || !st.player.alerts) {
        box.replaceChildren(h("p", { class: "muted", text: t("clock_unavailable") }));
        return;
      }
      a = st.player.alerts;
      render();
    } catch (e) { box.replaceChildren(h("p", { class: "error", text: errText(e) })); }
  })();
  return box;
}

// ------------------------------------------------------------------ Home Assistant

function haSection() {
  const box = h("section", { class: "card" }, h("p", { class: "muted", text: t("loading") }));
  let timers = [];
  function statusLine(d) {
    if (!d.enabled) return h("p", { class: "muted", text: t("ha_off") });
    if (d.status && d.status.connected) return h("p", { class: "ok", text: t("ha_connected") });
    if (d.status && d.status.error) return h("p", { class: "error", text: t("ha_error", { error: d.status.error }) });
    return h("p", { class: "muted", text: t("ha_connecting") });
  }
  function render(d) {
    const enabled = h("input", { type: "checkbox", checked: d.enabled });
    const host = h("input", { type: "text", value: d.host, maxlength: "253", placeholder: "homeassistant.local", autocapitalize: "off", spellcheck: "false" });
    const port = h("input", { type: "number", value: String(d.port), min: "1", max: "65535" });
    const user = h("input", { type: "text", value: d.username, maxlength: "128", autocomplete: "off", autocapitalize: "off", spellcheck: "false" });
    const pw = h("input", { type: "password", maxlength: "256", autocomplete: "new-password", placeholder: d.password_set ? t("ha_password_kept") : "" });
    const err = h("div", { class: "error" });
    const status = statusLine(d);
    const form = h("form", {
      onsubmit: async (ev) => {
        ev.preventDefault();
        err.textContent = "";
        const body = { enabled: enabled.checked, host: host.value.trim(), port: Number(port.value), username: user.value };
        if (pw.value) body.password = pw.value;
        try {
          const r = await api("PUT", "/homeassistant", body);
          toast(t("saved"));
          render(r);
          timers.forEach(clearTimeout);
          timers = [2000, 5000, 12000].map((ms) => setTimeout(load, ms));  // show the connection result
        } catch (e) { err.textContent = errText(e); }
      },
    },
    h("p", { class: "hint", text: t("ha_intro") }),
    h("label", { class: "check" }, enabled, t("ha_enable")),
    h("label", { text: t("ha_host") }), host,
    h("label", { text: t("ha_port") }), port,
    h("label", { text: t("ha_username") }), user,
    h("label", { text: t("ha_password") }), pw,
    err,
    h("div", { class: "row" }, h("button", { class: "primary", type: "submit", text: t("save") })),
    status,
    d.enabled && d.node_id ? h("p", { class: "hint" }, t("ha_node"), " ", h("bdi", { dir: "ltr", text: d.node_id })) : null,
    h("p", { class: "hint", text: t("ha_remote_hint") }));
    box.replaceChildren(form);
  }
  async function load() {
    try { render(await api("GET", "/homeassistant")); } catch (e) { box.replaceChildren(h("p", { class: "error", text: errText(e) })); }
  }
  load();
  return box;
}

// ------------------------------------------------------------------ on-screen clock

function clockSection() {
  const box = h("section", { class: "card" }, h("p", { class: "muted", text: t("loading") }));
  let c = null;
  let weather = null;
  const send = async (patch) => {
    try { c = await api("PUT", "/player/clock", patch).then((r) => r.value); render(); } catch (e) { toast(errText(e), true); render(); }
  };
  const sendOpacity = debounce((v) => send({ opacity: v }), 300);
  const sendMessage = debounce((v) => send({ message: v }), 800);
  function seg(label, key, values, labelKey) {
    const g = h("div", { class: "seg", role: "group", "aria-label": label });
    values.forEach((v) => g.append(h("button", {
      text: t(`${labelKey}_${v.replace("-", "_")}`), "aria-pressed": String(c[key] === v),
      // turning the clock on picks the page language for the date; it can be changed below
      onclick: () => send(key === "mode" && c.mode === "off" && v !== "off" ? { mode: v, language: currentLanguage() } : { [key]: v }),
    })));
    return g;
  }
  function select(key, values, fmt) {
    const el = h("select", { onchange: (e) => send({ [key]: Number(e.target.value) }) },
      values.map((v) => h("option", { value: String(v), text: fmt(v) })));
    if (!values.includes(c[key])) el.prepend(h("option", { value: String(c[key]), text: fmt(c[key]) }));
    el.value = String(c[key]);
    return el;
  }
  function check(key, labelKey) {
    return h("label", { class: "check" },
      h("input", { type: "checkbox", checked: c[key], onchange: (e) => send({ [key]: e.target.checked }) }), t(labelKey));
  }
  function render() {
    if (!c) return;
    const kids = [
      h("div", { class: "row" }, seg(t("clock_title"), "mode", ["off", "always", "interval"], "clock_mode")),
      h("div", { class: "hint", text: t(`clock_mode_${c.mode}_hint`) }),
    ];
    if (c.mode === "interval") {
      kids.push(
        h("label", { text: t("clock_every") }),
        select("interval_minutes", [5, 10, 15, 20, 30, 60, 120], (v) => t("clock_minutes", { n: v })),
        h("label", { text: t("clock_for") }),
        select("duration_seconds", [5, 10, 15, 30, 60, 120], (v) => t("clock_seconds", { n: v })),
      );
    }
    if (c.mode !== "off") {
      const opacity = h("input", { type: "range", min: "20", max: "100", step: "5", value: String(c.opacity), "aria-label": t("clock_opacity") });
      const out = h("output", { text: `${c.opacity}%` });
      opacity.addEventListener("input", () => { out.textContent = `${opacity.value}%`; sendOpacity(Number(opacity.value)); });
      const lang = h("select", { onchange: (e) => send({ language: e.target.value }) },
        h("option", { value: "en", text: "English" }), h("option", { value: "he", text: "עברית" }));
      lang.value = c.language;
      const message = h("input", { type: "text", maxlength: "80", value: c.message, placeholder: t("clock_message_hint"), "aria-label": t("clock_message") });
      message.addEventListener("input", () => sendMessage(message.value));
      const weatherNote = weather
        ? t("clock_weather_last", { min: Math.round(weather.age_seconds / 60) })
        : t("clock_weather_none");
      kids.push(
        check("show_time", "clock_show_time"),
        check("show_date", "clock_show_date"),
        check("show_weather", "clock_show_weather"),
      );
      if (c.show_weather) kids.push(h("div", { class: "hint", text: weatherNote }));
      kids.push(
        h("label", { text: t("clock_message") }), message,
        h("label", { text: t("clock_effect") }),
        h("div", { class: "row" }, seg(t("clock_effect"), "effect", ["none", "fade", "move"], "clock_effect")),
        h("div", { class: "hint", text: t(`clock_effect_${c.effect}_hint`) }),
      );
      if (c.effect === "move" && c.mode === "always") {
        kids.push(h("label", { text: t("clock_move_every") }),
          select("move_minutes", [1, 5, 10, 15, 30, 60], (v) => t("clock_minutes", { n: v })));
      }
      kids.push(
        check("hour24", "clock_hour24"),
        h("label", { text: t("clock_language") }), lang,
        h("label", { text: t("clock_position") }),
        h("div", { class: "row" }, seg(t("clock_position"), "position", ["top-left", "top-right", "bottom-left", "bottom-right"], "clock_pos")),
        h("label", { text: t("clock_size") }),
        h("div", { class: "row" }, seg(t("clock_size"), "size", ["small", "medium", "large"], "clock_size")),
        h("div", { class: "volume" }, h("span", { class: "muted", text: t("clock_opacity") }), opacity, out),
      );
      if (c.mode === "always") kids.push(h("div", { class: "hint", text: t("clock_burnin_hint") }));
    }
    box.replaceChildren(...kids);
  }
  (async () => {
    try {
      const st = await api("GET", "/status");
      if (!st.player || st.player.available === false || !st.player.clock) {
        box.replaceChildren(h("p", { class: "muted", text: t("clock_unavailable") }));
        return;
      }
      c = st.player.clock;
      weather = st.player.weather || null;
      render();
    } catch (e) { box.replaceChildren(h("p", { class: "error", text: errText(e) })); }
  })();
  return box;
}

// ------------------------------------------------------------------ device and Wi-Fi

function deviceSection() {
  const box = h("section", { class: "card" }, h("p", { class: "muted", text: t("loading") }));
  (async () => {
    let dev;
    try { dev = await api("GET", "/device"); } catch (e) { box.replaceChildren(h("p", { class: "error", text: errText(e) })); return; }
    if (!dev.available) { box.replaceChildren(h("p", { class: "muted", text: t("device_unavailable") })); return; }
    const name = h("input", { type: "text", value: dev.hostname, maxlength: "63", autocapitalize: "none", spellcheck: "false", dir: "ltr" });
    const tz = h("select", { dir: "ltr" }, h("option", { value: dev.timezone, text: dev.timezone }));
    api("GET", "/device/timezones").then((r) => {
      const zones = r.timezones.includes(dev.timezone) ? r.timezones : [dev.timezone, ...r.timezones];
      tz.replaceChildren(...zones.map((z) => h("option", { value: z, text: z })));
      tz.value = dev.timezone;
    }).catch(() => {});
    const save = (what, body, okKey) => async () => {
      try { await api("PUT", `/device/${what}`, body()); toast(t(okKey)); } catch (e) { toast(errText(e), true); }
    };
    const power = (action) => async () => {
      if (!confirm(t(`confirm_${action}`))) return;
      try { await api("POST", `/device/${action}`); toast(t(`${action}_started`)); } catch (e) { toast(errText(e), true); }
    };
    box.replaceChildren(
      h("label", { text: t("device_name") }),
      h("div", { class: "row" }, name, h("button", { text: t("save"), onclick: save("hostname", () => ({ hostname: name.value.trim().toLowerCase() }), "hostname_saved") })),
      h("div", { class: "hint", text: t("device_name_hint") }),
      h("label", { text: t("timezone") }),
      h("div", { class: "row" }, tz, h("button", { text: t("save"), onclick: save("timezone", () => ({ timezone: tz.value }), "saved") })),
      h("div", { class: "row" },
        h("button", { text: t("reboot"), onclick: power("reboot") }),
        h("button", { class: "danger", text: t("poweroff"), onclick: power("poweroff") })),
    );
  })();
  return box;
}

function httpsSection() {
  const box = h("section", { class: "card" }, h("p", { class: "muted", text: t("loading") }));
  (async () => {
    let info;
    try { info = await api("GET", "/tls"); } catch { info = { enabled: false }; }
    if (!info.enabled) {
      box.replaceChildren(h("p", { class: "note", text: t("http_note") }),
        info.error ? h("p", { class: "muted", dir: "auto", text: t("https_error", { msg: info.error }) }) : null);
      return;
    }
    box.replaceChildren(
      h("p", { class: info.secure ? "ok" : "note", text: info.secure ? t("https_on") : t("http_note") }),
      h("p", { class: "muted", text: t("https_intro") }),
      h("ol", { class: "steps" },
        h("li", {}, t("https_step1"), " ",
          h("a", { class: "btn", href: "/ca.crt", download: "", text: t("https_download_ca") })),
        h("li", { text: t("https_step2") }),
        h("li", {}, t("https_step3"), " ", h("a", { href: info.url, dir: "ltr", text: info.url }))),
      h("label", { text: t("https_fingerprint") }),
      h("code", { class: "fp", dir: "ltr", text: info.fingerprint || "–" }),
      h("div", { class: "hint", text: t("https_fingerprint_hint") }),
      h("div", { class: "hint", dir: "auto" }, t("https_names"), " ",
        h("bdi", { dir: "ltr", text: (info.names || []).join(", ") }),
        info.expires ? ` · ${t("https_expires")} ` : null,
        info.expires ? h("bdi", { dir: "ltr", text: info.expires }) : null),
    );
  })();
  return box;
}

function fmtBytes(n) {
  // isolated, so "59.1 GB" keeps its order inside Hebrew text
  const v = n >= 2 ** 30 ? `${(n / 2 ** 30).toFixed(1)} GB` : `${Math.max(0, Math.round(n / 2 ** 20))} MB`;
  return `\u2066${v}\u2069`;
}

function storageSection() {
  const box = h("section", { class: "card" }, h("p", { class: "muted", text: t("loading") }));
  async function load() {
    let u;
    try { u = await api("GET", "/storage"); } catch (e) { box.replaceChildren(h("p", { class: "error", text: errText(e) })); return; }
    const bar = h("div", { class: "bar" }, h("i"));
    bar.firstChild.style.width = `${Math.min(100, Math.round((u.used_bytes / u.total_bytes) * 100))}%`;
    const low = u.free_bytes < u.min_free_bytes * 1.5;
    const rows = u.scenes.map((sc) => h("li", { class: "row spread" },
      h("bdi", { text: sc.name }),
      h("span", { class: "row" }, h("span", { class: "muted", dir: "ltr", text: fmtBytes(sc.bytes) }),
        h("button", {
          class: "danger", text: t("scene_delete"),
          onclick: async () => {
            if (!confirm(t("scene_delete_confirm", { name: sc.name }))) return;
            try { await api("DELETE", `/scenes/${encodeURIComponent(sc.id)}`); toast(t("saved")); load(); } catch (e) { toast(errText(e), true); }
          },
        }))));
    box.replaceChildren(
      h("p", { class: low ? "warn" : null }, t("storage_free", { free: fmtBytes(u.free_bytes), total: fmtBytes(u.total_bytes) })),
      bar,
      h("p", { class: "muted", text: t("storage_scenes", { size: fmtBytes(u.scenes_bytes), n: u.scenes.length }) }),
      rows.length ? h("ul", { class: "log storage-list" }, rows) : null,
      u.leftover_count ? h("div", { class: "row spread" },
        h("span", { class: "muted", text: t("storage_leftovers", { n: u.leftover_count, size: fmtBytes(u.leftover_bytes) }) }),
        h("button", {
          text: t("storage_clean"), disabled: u.busy,
          onclick: async () => {
            try { const r = await api("POST", "/storage/cleanup"); toast(t("storage_cleaned", { size: fmtBytes(r.freed_bytes) })); load(); } catch (e) { toast(errText(e), true); }
          },
        })) : null,
    );
  }
  load();
  return box;
}

function backupSection() {
  const file = h("input", { type: "file", accept: ".json,application/json", id: "restore-file" });
  const withDevice = h("input", { type: "checkbox", id: "restore-device" });
  const result = h("div", { "aria-live": "polite" });
  const restore = h("button", {
    text: t("restore_submit"),
    onclick: async () => {
      result.replaceChildren();
      const f = file.files[0];
      if (!f) return;
      if (f.size > 60000) { result.append(h("p", { class: "error", text: t("err_invalid_backup", { msg: t("err_too_large") }) })); return; }
      let data;
      try { data = JSON.parse(await f.text()); } catch {
        result.append(h("p", { class: "error", text: t("err_invalid_backup", { msg: "JSON" }) }));
        return;
      }
      if (!confirm(t("restore_confirm"))) return;
      try {
        const r = await api("POST", `/settings/restore${withDevice.checked ? "?device=1" : ""}`, data);
        toast(t("restore_done"));
        result.append(h("p", { class: "muted", text: t("restore_applied", { n: r.applied.length }) }));
        if (r.skipped.length) {
          result.append(h("ul", { class: "log" }, r.skipped.map((x) => {
            const reason = t(`restore_skip_${x.reason}`);
            const key = `restore_item_${x.item.replace(".", "_")}`;
            const item = t(key) === key ? x.item : t(key);
            return h("li", {}, h("bdi", { text: item }), ": ",
              h("bdi", { text: reason === `restore_skip_${x.reason}` ? x.reason : reason }));
          })));
        }
      } catch (e) {
        result.append(h("p", { class: "error", text: errText(e) }));
      }
    },
  });
  return h("section", { class: "card" },
    h("p", { class: "muted", text: t("backup_intro") }),
    h("div", { class: "row" }, h("a", { class: "btn", href: "/api/v1/settings/backup", download: "", text: t("backup_download") })),
    h("label", { for: "restore-file", text: t("restore_file") }), file,
    h("label", { class: "check" }, withDevice, t("restore_device")),
    h("div", { class: "row" }, restore),
    result);
}

function wifiSection() {
  const box = h("section", { class: "card" });
  const list = h("div", { class: "wifi-list" });
  const status = h("div", { class: "muted" });
  const scanBtn = h("button", { text: t("wifi_scan") });
  const setupNote = h("p", { class: "note", hidden: true, text: t("setup_wifi_active") });

  async function loadStatus() {
    try {
      const dev = await api("GET", "/device");
      const w = dev.wifi;
      if (!dev.available || !w || !w.available) { status.textContent = t("wifi_unavailable"); scanBtn.hidden = true; return false; }
      const lines = w.devices.map((d) => `${d.type === "wifi" ? "Wi-Fi" : t("ethernet")}: ${d.connection || t("not_connected")}`);
      status.textContent = lines.join(" · ") + (w.hotspot ? ` · ${t("hotspot_on")}` : "");
      const setup = dev.setup_wifi;
      setupNote.hidden = !(setup && setup.active);
      setupNote.textContent = setup && setup.active && setup.failed_ssid
        ? `${t(setup.failed_wrong_password ? "setup_wifi_failed_password" : "setup_wifi_failed", { ssid: setup.failed_ssid })} ${t("setup_wifi_active")}`
        : t("setup_wifi_active");
      if (setup && setup.active) scan();
      return true;
    } catch (e) { status.textContent = errText(e); return false; }
  }

  function connectForm(net) {
    const pw = h("input", { type: "password", autocomplete: "off", minlength: "8", maxlength: "64", placeholder: t("wifi_password") });
    const err = h("div", { class: "error" });
    const btn = h("button", { class: "primary", type: "submit", text: t("wifi_connect") });
    return h("form", {
      class: "wifi-connect",
      onsubmit: async (e) => {
        e.preventDefault();
        btn.disabled = true; err.textContent = t("wifi_connecting");
        try {
          const r = await api("POST", "/wifi/connect", { ssid: net.ssid, password: net.secure ? pw.value : "" });
          if (r.switching) {
            box.replaceChildren(h("p", { class: "ok", text: t("setup_wifi_switching", { ssid: r.ssid }) }),
              h("p", {}, t("setup_wifi_then"), " ", h("bdi", { dir: "ltr", text: r.address })),
              h("p", { class: "muted", text: t("setup_wifi_retry") }));
            return;
          }
          err.textContent = r.connected ? "" : `${t("wifi_failed")} ${r.message || ""}`;
          if (r.connected) { toast(t("wifi_connected")); loadStatus(); scan(); }
        } catch (ex) { err.textContent = errText(ex); } finally { btn.disabled = false; }
      },
    }, net.secure ? pw : null, btn, err);
  }

  async function scan() {
    scanBtn.disabled = true;
    list.replaceChildren(h("p", { class: "muted", text: t("wifi_scanning") }));
    try {
      const r = await api("GET", "/wifi/scan");
      list.replaceChildren(...r.networks.map((n) => {
        const slot = h("div");
        const row = h("div", { class: "row spread wifi-net" },
          h("span", { dir: "auto", text: `${n.ssid}${n.in_use ? " ✓" : ""}` }),
          h("span", { class: "muted", text: `${n.signal}%${n.secure ? " 🔒" : ""}` }));
        row.addEventListener("click", () => { slot.replaceChildren(n.in_use ? h("button", {
          text: t("wifi_forget"),
          onclick: async () => {
            if (!confirm(t("wifi_forget_confirm", { ssid: n.ssid }))) return;
            try { await api("POST", "/wifi/forget", { ssid: n.ssid }); toast(t("saved")); } catch (e) { toast(errText(e), true); }
          },
        }) : connectForm(n)); });
        return h("div", {}, row, slot);
      }));
      if (!r.networks.length) list.replaceChildren(h("p", { class: "muted", text: t("wifi_none") }));
    } catch (e) { list.replaceChildren(h("p", { class: "error", text: errText(e) })); } finally { scanBtn.disabled = false; }
  }

  scanBtn.addEventListener("click", scan);
  box.append(status, setupNote, h("p", { class: "note", text: t("wifi_note") }), h("div", { class: "row" }, scanBtn), list);
  loadStatus();
  return box;
}

// ------------------------------------------------------------------ router

const ROUTES = { "": homeView, upload: uploadView, schedule: scheduleView, system: systemView };

async function route() {
  clearTimers();
  translateStatic();
  const view = document.getElementById("view");
  const nav = document.getElementById("nav");
  try {
    const st = await api("GET", "/auth/state");
    S.setupRequired = st.setup_required;
    S.authenticated = st.authenticated;
    if (st.csrf) S.csrf = st.csrf;
  } catch (e) {
    view.replaceChildren(h("p", { class: "error", text: errText(e) }));
    setTimeout(route, 5000);
    return;
  }
  if (!S.authenticated) {
    nav.hidden = true;
    document.getElementById("top-status").replaceChildren();
    view.replaceChildren(S.setupRequired ? setupView() : loginView());
    return;
  }
  nav.hidden = false;
  const name = location.hash.replace(/^#\/?/, "").split("?")[0];
  const fn = ROUTES[name] || homeView;
  nav.querySelectorAll("a").forEach((a) => {
    const cur = (a.dataset.route === "home" ? "" : a.dataset.route) === (ROUTES[name] ? name : "");
    if (cur) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  view.replaceChildren(fn());
  view.focus({ preventScroll: true });
}

setLanguage(detectLanguage());
window.addEventListener("hashchange", route);
route();
