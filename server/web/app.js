/* Painel da assistente ESP32 — JavaScript puro, sem build. */
"use strict";

const $ = (sel) => document.querySelector(sel);
const DIAS = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"];
const PRESETS = {
  groq: { llm_base_url: "https://api.groq.com/openai/v1", llm_model: "llama-3.3-70b-versatile" },
  gemini: { llm_base_url: "https://generativelanguage.googleapis.com/v1beta/openai", llm_model: "gemini-2.5-flash" },
  openai: { llm_base_url: "https://api.openai.com/v1", llm_model: "gpt-4o-mini" },
  anthropic: { llm_base_url: "https://api.anthropic.com/v1", llm_model: "claude-haiku-4-5" },
  ollama: { llm_base_url: "http://localhost:11434/v1", llm_model: "llama3.1" },
};

const state = { token: "", devices: [], settings: {}, ringingKeys: "", audioCtx: null, alarmLoop: null };

// ---------------- utilidades ----------------
function store(key, value) {
  try { value === undefined ? localStorage.removeItem(key) : localStorage.setItem(key, value); } catch (_) {}
}
function load(key) { try { return localStorage.getItem(key) || ""; } catch (_) { return ""; } }
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast show" + (err ? " err" : "");
  clearTimeout(t._h);
  t._h = setTimeout(() => (t.className = "toast"), Math.max(3000, String(msg).length * 60));
}
async function api(path, opts = {}) {
  const headers = { Authorization: "Bearer " + state.token, ...(opts.headers || {}) };
  let body = opts.body;
  if (body && !(body instanceof ArrayBuffer) && !(body instanceof Blob) && typeof body !== "string") {
    body = JSON.stringify(body);
    headers["Content-Type"] = "application/json";
  }
  const res = await fetch(path, { ...opts, headers, body });
  if (res.status === 401 && !path.startsWith("/api/auth/")) { showLogin(); throw new Error("Faça login"); }
  if (res.status === 403) { showFirstLogin(); throw new Error("Troque a senha padrão"); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || "Erro " + res.status);
  return data;
}
function fmtDate(iso) {
  const d = new Date(iso);
  return d.toLocaleString("pt-BR", { weekday: "short", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

// ---------------- login ----------------
let started = false;
function showOnly(id) {
  ["#login", "#first-login", "#app"].forEach((sel) => $(sel).classList.toggle("hidden", sel !== id));
}
// Põe o foco no primeiro campo, sem roubar de quem já começou a digitar em outro
function focusLater(screen, field) {
  setTimeout(() => { if (!$(screen).contains(document.activeElement)) $(field).focus(); }, 50);
}
function showLogin() {
  state.token = "";
  store("token");
  showOnly("#login");
  focusLater("#login", "#login-user");
}
function showFirstLogin() {
  showOnly("#first-login");
  focusLater("#first-login", "#first-new");
}
function enterApp() {
  showOnly("#app");
  if (!started) { started = true; start(); }
}
async function checkSession() {
  try {
    const me = await api("/api/auth/me");
    state.username = me.username;
    me.must_change ? showFirstLogin() : enterApp();
  } catch (_) { showLogin(); }
}
$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("#login-error").textContent = "";
  try {
    const r = await api("/api/auth/login", { method: "POST", body: {
      username: $("#login-user").value.trim(), password: $("#login-pass").value } });
    state.token = r.token;
    store("token", r.token);
    $("#login-pass").value = "";
    state.username = r.username;
    $("#first-user").value = r.username;
    r.must_change ? showFirstLogin() : enterApp();
  } catch (err) { $("#login-error").textContent = err.message; }
});
$("#first-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("#first-error").textContent = "";
  if ($("#first-new").value !== $("#first-confirm").value) { $("#first-error").textContent = "As senhas não são iguais."; return; }
  try {
    await api("/api/auth/password", { method: "POST", body: {
      current: "alexaclone", new: $("#first-new").value, username: $("#first-user").value.trim() } });
    $("#first-new").value = $("#first-confirm").value = "";
    toast("Senha criada. Bem-vindo!");
    enterApp();
  } catch (err) { $("#first-error").textContent = err.message; }
});
async function logout() {
  try { await api("/api/auth/logout", { method: "POST" }); } catch (_) {}
  showLogin();
}
$("#logout").addEventListener("click", logout);

// ---------------- abas ----------------
document.querySelectorAll(".tab").forEach((btn) =>
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b === btn));
    document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("active", p.id === "tab-" + btn.dataset.tab));
    const loaders = { alarms: loadAlarms, events: loadEvents, lists: loadLists, devices: loadDevices, settings: loadSettings };
    if (loaders[btn.dataset.tab]) loaders[btn.dataset.tab]();
  })
);

// ---------------- chat ----------------
function addBubble(text, who, meta = "") {
  const div = document.createElement("div");
  div.className = "bubble " + who;
  div.innerHTML = esc(text) + (meta ? `<span class="meta">${esc(meta)}</span>` : "");
  $("#chat").appendChild(div);
  $("#chat").scrollTop = $("#chat").scrollHeight;
  return div;
}
async function loadChat() {
  const rows = await api("/api/history?limit=20");
  $("#chat").innerHTML = "";
  if (!rows.length) addBubble("Oi! Pergunte algo, peça um alarme ou diga “o que tenho hoje?”.", "bot");
  rows.reverse().forEach((r) => {
    addBubble(r.user_text, "user", `${r.source}${r.device_id ? " · " + r.device_id : ""}`);
    if (r.reply) addBubble(r.reply, "bot");
  });
}
function playAudio(b64, mime) {
  if (!b64) return;
  const audio = new Audio(`data:${mime || "audio/mpeg"};base64,${b64}`);
  audio.play().catch(() => {});
}
async function showReply(promise, thinkingText) {
  const thinking = addBubble(thinkingText, "bot thinking");
  try {
    const r = await promise;
    thinking.remove();
    if (r.text && thinkingText === "Ouvindo…") addBubble(r.text, "user", "voz");
    if (!r.text && !r.reply) { addBubble("Não entendi o áudio. Tente de novo.", "bot"); return; }
    if (r.reply) addBubble(r.reply, "bot");
    playAudio(r.audio, r.audio_mime);
    refreshStatus();
  } catch (e) {
    thinking.remove();
    addBubble("Erro: " + e.message, "bot");
  }
}
$("#ask-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const text = $("#ask-text").value.trim();
  if (!text) return;
  $("#ask-text").value = "";
  addBubble(text, "user");
  const device = $("#reply-on").value;
  showReply(api("/api/ask", { method: "POST", body: { text, device_id: device || null, speak_on_device: !!device } }), "Pensando…");
});

// ---------------- microfone do navegador ----------------
const mic = { stream: null, ctx: null, node: null, chunks: [], rate: 48000, recording: false, silence: 0, spoke: false, started: 0 };

const WORKLET = `
class Grab extends AudioWorkletProcessor {
  process(inputs) { const ch = inputs[0][0]; if (ch) this.port.postMessage(ch.slice(0)); return true; }
}
registerProcessor("grab", Grab);`;

async function startMic() {
  if (!window.isSecureContext) {
    $("#mic-hint").textContent = "O microfone do navegador só funciona em HTTPS ou localhost. Use o texto, ou abra o painel pelo https:// (veja /instalar-ca.html).";
    return;
  }
  try {
    mic.stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
  } catch (e) {
    toast("Sem permissão para o microfone", true);
    return;
  }
  mic.ctx = new (window.AudioContext || window.webkitAudioContext)();
  mic.rate = mic.ctx.sampleRate;
  const url = URL.createObjectURL(new Blob([WORKLET], { type: "application/javascript" }));
  await mic.ctx.audioWorklet.addModule(url);
  const src = mic.ctx.createMediaStreamSource(mic.stream);
  mic.node = new AudioWorkletNode(mic.ctx, "grab");
  mic.chunks = [];
  mic.silence = 0;
  mic.spoke = false;
  mic.started = performance.now();
  mic.node.port.onmessage = (ev) => {
    if (!mic.recording) return;
    const data = ev.data;
    mic.chunks.push(data);
    let sum = 0;
    for (let i = 0; i < data.length; i++) sum += data[i] * data[i];
    const level = Math.sqrt(sum / data.length);
    const ms = (data.length / mic.rate) * 1000;
    if (level > 0.02) { mic.spoke = true; mic.silence = 0; } else if (mic.spoke) mic.silence += ms;
    const elapsed = performance.now() - mic.started;
    if ((mic.spoke && mic.silence > 1200) || elapsed > 12000 || (!mic.spoke && elapsed > 6000)) stopMic();
  };
  src.connect(mic.node);
  mic.recording = true;
  $("#mic").classList.add("recording");
  $("#mic-hint").textContent = "Ouvindo… fale e faça uma pausa (ou toque de novo).";
}

function downsample(chunks, fromRate) {
  const total = chunks.reduce((n, c) => n + c.length, 0);
  const input = new Float32Array(total);
  let off = 0;
  chunks.forEach((c) => { input.set(c, off); off += c.length; });
  const ratio = fromRate / 16000;
  const outLen = Math.floor(input.length / ratio);
  const out = new Int16Array(outLen);
  for (let i = 0; i < outLen; i++) {
    const start = Math.floor(i * ratio), end = Math.min(input.length, Math.floor((i + 1) * ratio));
    let acc = 0;
    for (let j = start; j < end; j++) acc += input[j];
    const v = Math.max(-1, Math.min(1, acc / Math.max(1, end - start)));
    out[i] = v < 0 ? v * 0x8000 : v * 0x7fff;
  }
  return out;
}

function stopMic() {
  if (!mic.recording) return;
  mic.recording = false;
  $("#mic").classList.remove("recording");
  $("#mic-hint").textContent = "";
  mic.stream.getTracks().forEach((t) => t.stop());
  const pcm = downsample(mic.chunks, mic.rate);
  mic.ctx.close();
  if (pcm.length < 16000 * 0.4) return;
  const device = $("#reply-on").value;
  const qs = device ? `?device_id=${encodeURIComponent(device)}&speak_on_device=1` : "";
  showReply(api("/api/voice" + qs, { method: "POST", body: pcm.buffer, headers: { "Content-Type": "application/octet-stream" } }), "Ouvindo…");
}
$("#mic").addEventListener("click", () => (mic.recording ? stopMic() : startMic()));

// ---------------- status / alarme tocando ----------------
function beepLoop(on) {
  if (on && !state.alarmLoop) {
    try {
      state.audioCtx = state.audioCtx || new (window.AudioContext || window.webkitAudioContext)();
      const ctx = state.audioCtx;
      state.alarmLoop = setInterval(() => {
        [0, 0.25].forEach((t) => {
          const o = ctx.createOscillator(), g = ctx.createGain();
          o.frequency.value = 880; g.gain.value = 0.15;
          o.connect(g).connect(ctx.destination);
          o.start(ctx.currentTime + t); o.stop(ctx.currentTime + t + 0.15);
        });
      }, 1000);
    } catch (_) {}
  } else if (!on && state.alarmLoop) {
    clearInterval(state.alarmLoop);
    state.alarmLoop = null;
  }
}
async function refreshStatus() {
  let st;
  try { st = await api("/api/status"); } catch (_) { return; }
  state.devices = st.devices;
  const pills = [];
  const online = st.devices.filter((d) => d.online).length;
  pills.push(`<span class="pill ${online ? "ok" : ""}">${online} aparelho(s) online</span>`);
  pills.push(st.llm_configured ? `<span class="pill ok">IA ok</span>` : `<span class="pill warn">IA não configurada</span>`);
  if (st.vosk_error && st.stt_engine === "vosk") pills.push(`<span class="pill warn" title="${esc(st.vosk_error)}">Vosk sem modelo</span>`);
  if (st.calendar === "google") pills.push(`<span class="pill ok">Google Agenda</span>`);
  if (st.stopwatch.running) {
    const e = st.stopwatch.elapsed, m = Math.floor(e / 60), sec = String(e % 60).padStart(2, "0");
    pills.push(`<span class="pill ok">⏱ ${m}:${sec}</span>`);
  }
  $("#status-pills").innerHTML = pills.join("");

  // seletor "responder em"
  const sel = $("#reply-on"), cur = sel.value;
  sel.innerHTML = `<option value="">Este aparelho</option>` +
    st.devices.filter((d) => d.online).map((d) => `<option value="${esc(d.id)}">${esc(d.name || d.id)}</option>`).join("");
  sel.value = [...sel.options].some((o) => o.value === cur) ? cur : "";

  // alarme tocando
  const ring = st.ringing;
  const keys = ring.map((r) => r.id).join(",");
  $("#ringing").classList.toggle("hidden", !ring.length);
  if (ring.length) {
    const r = ring[0];
    $("#ringing-text").textContent = r.kind === "timer" ? `Timer: ${r.label || "acabou"}` : r.kind === "reminder" ? r.label : `Alarme ${r.label || ""}`;
    if (keys !== state.ringingKeys && "Notification" in window && Notification.permission === "granted") {
      try { new Notification("Assistente", { body: $("#ringing-text").textContent }); } catch (_) {}
    }
  }
  beepLoop(ring.some((r) => r.kind !== "reminder"));
  state.ringingKeys = keys;
  if (document.querySelector("#tab-devices.active")) renderDevices();
}
$("#ringing-stop").addEventListener("click", async () => {
  await api("/api/alarms/stop", { method: "POST" });
  beepLoop(false);
  refreshStatus();
});

// ---------------- alarmes ----------------
let alarmKind = "alarm";
const selectedDays = new Set();
$("#alarm-days").innerHTML = DIAS.map((d, i) => `<button type="button" class="day" data-day="${i}">${d}</button>`).join("");
$("#alarm-days").addEventListener("click", (e) => {
  const b = e.target.closest(".day");
  if (!b) return;
  const d = +b.dataset.day;
  selectedDays.has(d) ? selectedDays.delete(d) : selectedDays.add(d);
  b.classList.toggle("on", selectedDays.has(d));
});
$("#alarm-kind").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  alarmKind = b.dataset.kind;
  document.querySelectorAll("#alarm-kind button").forEach((x) => x.classList.toggle("active", x === b));
  document.querySelectorAll(".kind-alarm").forEach((x) => x.classList.toggle("hidden", alarmKind !== "alarm"));
  document.querySelectorAll(".kind-timer").forEach((x) => x.classList.toggle("hidden", alarmKind !== "timer"));
});
$("#alarm-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const body = { kind: alarmKind, label: $("#alarm-label").value.trim() };
  if (alarmKind === "timer") body.seconds = (+$("#timer-min").value || 0) * 60 + (+$("#timer-sec").value || 0);
  else { body.time = $("#alarm-time").value; body.days = [...selectedDays]; body.date = $("#alarm-date").value || null; }
  try {
    await api("/api/alarms", { method: "POST", body });
    toast(alarmKind === "timer" ? "Timer iniciado" : "Alarme criado");
    $("#alarm-label").value = "";
    loadAlarms();
    if ("Notification" in window && Notification.permission === "default") Notification.requestPermission();
  } catch (err) { toast(err.message, true); }
});
async function loadAlarms() {
  const list = await api("/api/alarms");
  const el = $("#alarm-list");
  if (!list.length) { el.innerHTML = `<div class="empty">Nenhum alarme. Crie aqui ou diga “me acorda às sete”.</div>`; return; }
  el.innerHTML = list.map((a) => `
    <div class="item ${a.enabled ? "" : "off"}">
      <div class="main">
        <div class="big">${a.kind === "timer" ? "⏱ " + new Date(a.next_fire).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : esc(a.time)}</div>
        <div class="sub">${esc(a.descricao)}${a.enabled && a.next_fire ? " · próximo: " + fmtDate(a.next_fire) : ""}</div>
      </div>
      ${a.kind === "alarm" ? `<label class="switch"><input type="checkbox" data-toggle="${a.id}" ${a.enabled ? "checked" : ""}><span></span></label>` : ""}
      <button class="btn ghost small danger" data-del="${a.id}">Excluir</button>
    </div>`).join("");
}
$("#alarm-list").addEventListener("click", async (e) => {
  const del = e.target.closest("[data-del]");
  if (del) { await api("/api/alarms/" + del.dataset.del, { method: "DELETE" }); loadAlarms(); }
});
$("#alarm-list").addEventListener("change", async (e) => {
  const t = e.target.closest("[data-toggle]");
  if (t) { await api("/api/alarms/" + t.dataset.toggle, { method: "PUT", body: { enabled: t.checked } }); loadAlarms(); }
});

// ---------------- agenda ----------------
$("#event-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const remind = $("#event-remind").value;
  try {
    await api("/api/events", { method: "POST", body: {
      title: $("#event-title").value.trim(), start: $("#event-start").value,
      duration_minutes: +$("#event-duration").value || 60,
      notes: $("#event-notes").value.trim(), remind_minutes: remind === "" ? null : +remind } });
    e.target.reset();
    toast("Compromisso adicionado");
    loadEvents();
  } catch (err) { toast(err.message, true); }
});
async function loadEvents() {
  const el = $("#event-list");
  let data;
  try { data = await api("/api/events"); }
  catch (err) { el.innerHTML = `<div class="empty">Erro ao ler a agenda: ${esc(err.message)}</div>`; return; }
  $("#event-source").textContent = data.source === "google" ? "Google Agenda" : "Agenda local";
  $("#event-source").className = "pill " + (data.source === "google" ? "ok" : "");
  const list = data.events;
  if (!list.length) { el.innerHTML = `<div class="empty">Agenda vazia. Adicione aqui ou diga “marca dentista sexta às 14h”.</div>`; return; }
  let lastDay = "";
  el.innerHTML = list.map((ev) => {
    const d = new Date(ev.start);
    const day = d.toLocaleDateString("pt-BR", { weekday: "long", day: "2-digit", month: "long" });
    const head = day !== lastDay ? `<div class="day-title">${esc(day)}</div>` : "";
    lastDay = day;
    const past = d < new Date() ? "off" : "";
    return `${head}<div class="item ${past}">
      <div class="big" style="font-size:1.1rem">${ev.all_day ? "dia todo" : d.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" })}</div>
      <div class="main"><b>${esc(ev.title)}</b>
        <div class="sub">${esc([ev.notes, ev.remind_minutes != null ? `aviso ${ev.remind_minutes} min antes` : ""].filter(Boolean).join(" · "))}</div></div>
      <button class="btn ghost small danger" data-del="${esc(ev.id)}">Excluir</button></div>`;
  }).join("");
}
$("#event-list").addEventListener("click", async (e) => {
  const del = e.target.closest("[data-del]");
  if (!del || !confirm("Excluir este compromisso?")) return;
  try { await api("/api/events/" + encodeURIComponent(del.dataset.del), { method: "DELETE" }); loadEvents(); }
  catch (err) { toast(err.message, true); }
});

// ---------------- listas ----------------
async function loadNotes() {
  const all = await api("/api/notes");
  $("#notes").innerHTML = all.length ? all.map((n) => `
    <div class="list-item"><span>${esc(n.text)}</span>
      <button type="button" data-delnote="${n.id}" title="Apagar">✕</button></div>`).join("")
    : `<p class="hint">Nenhuma nota ainda.</p>`;
}
$("#note-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  await api("/api/notes", { method: "POST", body: { name: $("#note-text").value.trim() } });
  $("#note-text").value = "";
  loadNotes();
});
$("#notes").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-delnote]");
  if (b) { await api("/api/notes/" + b.dataset.delnote, { method: "DELETE" }); loadNotes(); }
});

async function loadLists() {
  loadNotes().catch(() => {});
  const all = await api("/api/lists");
  $("#lists").innerHTML = all.map((l) => `
    <div class="card list-card" data-list="${l.id}">
      <div class="row-between"><h3>${esc(l.name)}</h3>
        <span>${l.items.some((i) => i.done) ? `<button class="btn ghost small" data-clear="${l.id}">Limpar feitos</button>` : ""}
        ${["compras", "afazeres"].includes(l.name) ? "" : `<button class="btn ghost small danger" data-dellist="${l.id}">Excluir</button>`}</span>
      </div>
      ${l.items.length ? l.items.map((i) => `
        <label class="list-item ${i.done ? "done" : ""}">
          <input type="checkbox" data-item="${i.id}" ${i.done ? "checked" : ""}>
          <span>${esc(i.text)}</span>
          <button type="button" data-delitem="${i.id}" title="Remover">✕</button>
        </label>`).join("") : `<p class="hint">Vazia.</p>`}
      <form class="list-add" data-add="${l.id}">
        <input placeholder="Adicionar item (use vírgulas para vários)" required>
        <button class="btn small" type="submit">+</button>
      </form>
    </div>`).join("");
}
$("#list-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try { await api("/api/lists", { method: "POST", body: { name: $("#list-name").value.trim() } }); $("#list-name").value = ""; loadLists(); }
  catch (err) { toast(err.message, true); }
});
$("#lists").addEventListener("submit", async (e) => {
  const form = e.target.closest("[data-add]");
  if (!form) return;
  e.preventDefault();
  const input = form.querySelector("input");
  await api(`/api/lists/${form.dataset.add}/items`, { method: "POST", body: { name: input.value.trim(), split: true } });
  loadLists();
});
$("#lists").addEventListener("change", async (e) => {
  const cb = e.target.closest("[data-item]");
  if (cb) { await api("/api/items/" + cb.dataset.item, { method: "PUT", body: { done: cb.checked } }); loadLists(); }
});
$("#lists").addEventListener("click", async (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.dataset.delitem) { e.preventDefault(); await api("/api/items/" + b.dataset.delitem, { method: "DELETE" }); }
  else if (b.dataset.clear) await api(`/api/lists/${b.dataset.clear}/clear_done`, { method: "POST" });
  else if (b.dataset.dellist) { if (!confirm("Excluir a lista inteira?")) return; await api("/api/lists/" + b.dataset.dellist, { method: "DELETE" }); }
  else return;
  loadLists();
});

// ---------------- aparelhos ----------------
const STATE_NAMES = { idle: "esperando", listening: "ouvindo", thinking: "pensando", speaking: "falando", music: "tocando música", paused: "música pausada" };
function fmtUptime(sec) {
  const d = Math.floor(sec / 86400), h = Math.floor(sec % 86400 / 3600), m = Math.floor(sec % 3600 / 60);
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}min` : `${m}min`;
}

function signalText(rssi) {
  if (rssi >= -60) return "ótimo";
  if (rssi >= -70) return "bom";
  if (rssi >= -80) return "ok";
  return "fraco";
}

function healthHtml(d) {
  const h = d.health;
  if (!h) return `<div class="hint">Saúde: esperando o primeiro relatório…</div>`;
  const parts = [];
  if (h.heap != null) parts.push(`memória livre ${Math.round(h.heap / 1024)} KB`);
  if (h.rssi != null) parts.push(`Wi-Fi ${signalText(h.rssi)} (${h.rssi} dBm)`);
  if (h.uptime != null) parts.push(`ligado há ${fmtUptime(h.uptime)}`);
  if (h.alarms != null) parts.push(`${h.alarms} alarme(s) guardado(s) no aparelho`);
  const warns = (d.warnings || []).map((w) => `<span class="pill warn">⚠ ${esc(w)}</span>`).join(" ");
  return `<div class="health"><div class="hint">❤ ${esc(parts.join(" · "))}</div>${warns ? `<div class="health-warn">${warns}</div>` : ""}</div>`;
}

let devicesEditing = false;
function renderDevices() {
  if (devicesEditing) return;
  const el = $("#device-list");
  if (!state.devices.length) { el.innerHTML = `<div class="empty">Nenhum ESP32 conectou ainda.</div>`; return; }
  el.innerHTML = state.devices.map((d) => `
    <div class="card device" data-id="${esc(d.id)}">
      <div class="device-head">
        <span class="dot ${d.online ? "on" : ""}"></span>
        <b style="flex:1">${esc(d.name || d.id)}</b>
        <span class="state ${esc(d.state || "")}">${d.online ? STATE_NAMES[d.state] || d.state : "offline"}</span>
      </div>
      <div class="sub" style="color:var(--muted);font-size:.85rem">${esc(d.id)}${d.ip ? " · " + esc(d.ip) : ""}${d.fw ? " · fw " + esc(d.fw) : ""}
        ${d.last_text ? `<br>Último pedido: “${esc(d.last_text)}”` : ""}</div>
      ${d.music ? `<div class="now-playing">♪ ${esc(d.music)}</div>` : ""}
      ${d.ota ? `<div class="hint">Firmware: ${esc(d.ota)}</div>` : ""}
      ${d.night ? `<div class="hint">🌙 modo noite ativo</div>` : ""}
      ${d.online ? healthHtml(d) : ""}
      ${d.online ? `<div class="music-row">
        <input data-music-q placeholder="Música, artista ou rádio (vazio = sua pasta)">
        <button class="btn small" data-music="play">▶ Tocar</button>
        <button class="btn small" data-music="${d.state === "paused" ? "resume" : "pause"}">${d.state === "paused" ? "Continuar" : "Pausar"}</button>
        <button class="btn small" data-music="next">Próxima</button>
        <button class="btn small" data-music="stop">■ Parar</button>
      </div>` : ""}
      <div class="form-grid">
        <label>Nome <input data-f="name" value="${esc(d.name)}" placeholder="Ex.: Quarto"></label>
        <label>Como ativar
          <select data-f="mode">
            <option value="button" ${d.mode === "button" ? "selected" : ""}>Botão</option>
            <option value="wake" ${d.mode === "wake" ? "selected" : ""}>Palavra de ativação</option>
          </select></label>
        <label>Volume: <span data-vol>${d.volume}</span><input type="range" min="0" max="100" data-f="volume" value="${d.volume}"></label>
        <label>Ganho do microfone <input type="number" min="1" max="64" data-f="mic_gain" value="${d.mic_gain}"></label>
        <label class="check"><input type="checkbox" data-f="led" ${d.led ? "checked" : ""}> LED de status</label>
      </div>
      <div class="device-actions">
        <button class="btn small" data-act="beep" ${d.online ? "" : "disabled"}>Bipe</button>
        <button class="btn small" data-act="listen" ${d.online ? "" : "disabled"}>Ouvir agora</button>
        <button class="btn small" data-act="say" ${d.online ? "" : "disabled"}>Falar texto…</button>
        <button class="btn small" data-act="ota" ${d.online ? "" : "disabled"}>Atualizar firmware</button>
        <button class="btn ghost small danger" data-act="forget">Esquecer</button>
      </div>
    </div>`).join("");
}
async function loadDevices() {
  await refreshStatus();
  renderDevices();
  renderHome();
  loadFirmwareInfo();
}

// ---- casa ----
function renderHome() {
  const items = (state.settings.home_devices || []).filter((d) => d.name);
  $("#home-card").classList.toggle("hidden", !items.length);
  const gate = (n) => /port|cortina|persiana|janela/i.test(n);
  $("#home-list").innerHTML = items.map((d) => `
    <div class="home-item"><span>${esc(d.name)}</span>
      <div><button class="btn small" data-home="${esc(d.name)}" data-on="1">${gate(d.name) ? "Abrir" : "Ligar"}</button>
      <button class="btn small" data-home="${esc(d.name)}" data-on="0">${gate(d.name) ? "Fechar" : "Desligar"}</button></div></div>`).join("");
}
$("#home-list").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-home]");
  if (!b) return;
  try { const r = await api("/api/home/power", { method: "POST", body: { name: b.dataset.home, on: b.dataset.on === "1" } }); toast(r.message); }
  catch (err) { toast(err.message, true); }
});
$("#announce-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try { await api("/api/announce", { method: "POST", body: { text: $("#announce-text").value.trim() } }); $("#announce-text").value = ""; toast("Anunciado"); }
  catch (err) { toast(err.message, true); }
});

// ---- firmware ----
async function loadFirmwareInfo() {
  try {
    const f = await api("/api/firmware");
    $("#fw-info").textContent = f.available ? `Firmware no servidor: ${(f.size / 1024).toFixed(0)} KB, enviado em ${fmtDate(f.uploaded)}.` : "Nenhum firmware enviado ainda.";
  } catch (_) {}
}
$("#fw-upload").addEventListener("click", async () => {
  const file = $("#fw-file").files[0];
  if (!file) return toast("Escolha o firmware.bin", true);
  try {
    await api("/api/firmware", { method: "POST", body: await file.arrayBuffer(), headers: { "Content-Type": "application/octet-stream" } });
    toast("Firmware enviado");
    loadFirmwareInfo();
  } catch (err) { toast(err.message, true); }
});
$("#device-list").addEventListener("focusin", () => (devicesEditing = true));
$("#device-list").addEventListener("focusout", () => (devicesEditing = false));
$("#device-list").addEventListener("input", (e) => {
  if (e.target.dataset.f === "volume") e.target.closest("label").querySelector("[data-vol]").textContent = e.target.value;
});
$("#device-list").addEventListener("change", async (e) => {
  const f = e.target.dataset.f;
  if (!f) return;
  const id = e.target.closest(".device").dataset.id;
  let value = e.target.type === "checkbox" ? e.target.checked : e.target.value;
  if (f === "volume" || f === "mic_gain") value = +value;
  try { await api("/api/devices/" + encodeURIComponent(id), { method: "PUT", body: { [f]: value } }); toast("Salvo"); }
  catch (err) { toast(err.message, true); }
});
$("#device-list").addEventListener("click", async (e) => {
  const mb = e.target.closest("[data-music]");
  if (mb) {
    const card = mb.closest(".device");
    const query = card.querySelector("[data-music-q]").value.trim();
    try {
      const r = await api(`/api/devices/${encodeURIComponent(card.dataset.id)}/music`, { method: "POST", body: { cmd: mb.dataset.music, query } });
      if (r.message) toast(r.message, !r.ok);
    } catch (err) { toast(err.message, true); }
    devicesEditing = false;
    setTimeout(loadDevices, 800);
    return;
  }
  const b = e.target.closest("[data-act]");
  if (!b) return;
  const id = encodeURIComponent(b.closest(".device").dataset.id);
  try {
    if (b.dataset.act === "ota") {
      if (confirm("Atualizar o firmware deste aparelho com o arquivo enviado? Ele vai reiniciar.")) {
        await api(`/api/devices/${id}/ota`, { method: "POST" });
        toast("Atualização enviada. O aparelho reinicia sozinho.");
      }
    } else if (b.dataset.act === "say") {
      const text = prompt("O que o aparelho deve falar?");
      if (text) await api(`/api/devices/${id}/say`, { method: "POST", body: { text } });
    } else if (b.dataset.act === "forget") {
      if (confirm("Remover este aparelho da lista? (Se ele conectar de novo, volta a aparecer.)")) {
        await api(`/api/devices/${id}`, { method: "DELETE" });
        loadDevices();
      }
    } else {
      await api(`/api/devices/${id}/${b.dataset.act}`, { method: "POST" });
    }
  } catch (err) { toast(err.message, true); }
});

// ---------------- ajustes ----------------
// ---- editores (casa e rotinas) ----
const HOME_TYPES = { tasmota: ["IP (ex.: 192.168.0.50)", ""], http: ["URL para ligar/abrir", "URL para desligar/fechar"],
  homeassistant: ["entity_id (ex.: light.sala)", ""], mqtt: ["topico=payload para ligar", "topico=payload para desligar"] };
function renderHomeEditor(items) {
  $("#home-editor").innerHTML = items.map((d, i) => `
    <div class="editor-row home" data-i="${i}">
      <label>Nome <input data-k="name" value="${esc(d.name)}" placeholder="Luz do quarto"></label>
      <label>Tipo <select data-k="type">${Object.keys(HOME_TYPES).map((t) => `<option value="${t}" ${d.type === t ? "selected" : ""}>${t}</option>`).join("")}</select></label>
      <label>Ligar / abrir <input data-k="on" value="${esc(d.on)}" placeholder="${HOME_TYPES[d.type || "tasmota"][0]}"></label>
      <label>Desligar / fechar <input data-k="off" value="${esc(d.off)}" placeholder="${HOME_TYPES[d.type || "tasmota"][1] || "(não usado)"}"></label>
      <button type="button" class="btn ghost small danger" data-remove>✕</button>
    </div>`).join("") || `<p class="hint">Nenhum aparelho cadastrado.</p>`;
}
function readHomeEditor() {
  return [...document.querySelectorAll("#home-editor .editor-row")].map((row) => {
    const get = (k) => row.querySelector(`[data-k="${k}"]`).value.trim();
    return { name: get("name"), type: get("type"), on: get("on"), off: get("off") };
  }).filter((d) => d.name);
}
$("#home-add").addEventListener("click", () => renderHomeEditor([...readHomeEditor(), { name: "", type: "tasmota", on: "", off: "" }]));
$("#home-editor").addEventListener("click", (e) => {
  if (!e.target.closest("[data-remove]")) return;
  const i = +e.target.closest(".editor-row").dataset.i;
  const rows = [...document.querySelectorAll("#home-editor .editor-row")].map((row) => {
    const get = (k) => row.querySelector(`[data-k="${k}"]`).value.trim();
    return { name: get("name"), type: get("type"), on: get("on"), off: get("off") };
  });
  rows.splice(i, 1);
  renderHomeEditor(rows);
});
$("#home-editor").addEventListener("change", (e) => {
  if (e.target.dataset.k === "type") renderHomeEditor([...document.querySelectorAll("#home-editor .editor-row")].map((row) => {
    const get = (k) => row.querySelector(`[data-k="${k}"]`).value.trim();
    return { name: get("name"), type: get("type"), on: get("on"), off: get("off") };
  }));
});

function renderRoutineEditor(items) {
  $("#routine-editor").innerHTML = items.map((r, i) => `
    <div class="editor-row" data-i="${i}">
      <div class="form-grid">
        <label>Nome / frase <input data-k="name" value="${esc(r.name)}" placeholder="boa noite"></label>
        <label>Horário automático (opcional) <input data-k="time" type="time" value="${esc(r.time)}"></label>
      </div>
      <div class="days">${DIAS.map((d, j) => `<button type="button" class="day ${(r.days || []).includes(j) ? "on" : ""}" data-day="${j}">${d}</button>`).join("")}
        <span class="hint">(dias do horário; nenhum = todos)</span></div>
      <label>Comandos (um por linha) <textarea data-k="phrases" placeholder="apaga as luzes&#10;quais alarmes eu tenho&#10;toca música calma por 30 minutos">${esc((r.phrases || []).join("\n"))}</textarea></label>
      <div class="editor-actions">
        <button type="button" class="btn small" data-run>▶ Executar agora</button>
        <button type="button" class="btn ghost small danger" data-remove>Excluir</button>
      </div>
    </div>`).join("") || `<p class="hint">Nenhuma rotina.</p>`;
}
function readRoutineEditor() {
  return [...document.querySelectorAll("#routine-editor .editor-row")].map((row) => ({
    name: row.querySelector('[data-k="name"]').value.trim(),
    time: row.querySelector('[data-k="time"]').value,
    days: [...row.querySelectorAll(".day.on")].map((b) => +b.dataset.day),
    phrases: row.querySelector('[data-k="phrases"]').value.split("\n").map((x) => x.trim()).filter(Boolean),
  }));
}
$("#routine-add").addEventListener("click", () => renderRoutineEditor([...readRoutineEditor(), { name: "", time: "", days: [], phrases: [] }]));
$("#routine-editor").addEventListener("click", async (e) => {
  const day = e.target.closest(".day");
  if (day) { day.classList.toggle("on"); return; }
  const row = e.target.closest(".editor-row");
  if (!row) return;
  if (e.target.closest("[data-remove]")) {
    const rows = readRoutineEditor();
    rows.splice(+row.dataset.i, 1);
    renderRoutineEditor(rows);
  } else if (e.target.closest("[data-run]")) {
    try {
      fillSettings(await api("/api/settings", { method: "PUT", body: collectSettings() }));
      await api("/api/routines/run", { method: "POST", body: { name: row.querySelector('[data-k="name"]').value.trim() } });
      toast("Rotina executada");
    } catch (err) { toast(err.message, true); }
  }
});

function fillSettings(s) {
  state.settings = s;
  renderHomeEditor(s.home_devices || []);
  renderRoutineEditor(s.routines || []);
  const form = $("#settings-form");
  Object.entries(s).forEach(([k, v]) => {
    const input = form.elements[k];
    if (!input) return;
    if (input.type === "checkbox") input.checked = !!v; else input.value = v ?? "";
  });
  const preset = Object.entries(PRESETS).find(([, p]) => p.llm_base_url === s.llm_base_url);
  $("#llm-preset").value = preset ? preset[0] : "";
  toggleSttFields();
  $("#brand-name").textContent = s.assistant_name || "Assistente";
}
function toggleSttFields() {
  const useApi = $("#settings-form").elements.stt_engine.value === "api";
  document.querySelectorAll(".stt-api").forEach((x) => x.classList.toggle("hidden", !useApi));
}
// Busca os ajustes, mas descarta a resposta se a pessoa mexeu no formulário enquanto ela vinha
let settingsEdits = 0, settingsLoaded = false;
["input", "change", "click"].forEach((ev) => $("#settings-form").addEventListener(ev, () => { settingsEdits++; }));
async function fetchSettings() {
  const before = settingsEdits;
  const st = await api("/api/settings");
  if (!settingsLoaded || before === settingsEdits) fillSettings(st);
  settingsLoaded = true;
}
async function loadSettings() {
  await fetchSettings();
  loadLocalBackups();
  api("/api/integrations").then((i) => {
    const t = i.telegram;
    $("#telegram-status").textContent = t.ok ? `Conectado como @${t.bot}.` : t.error ? `Telegram: ${t.error}` : "Telegram desligado (sem token).";
    $("#piper-status").textContent = i.piper ? `Voz offline: ${i.piper}` : "Voz offline (Piper) pronta.";
  }).catch(() => {});
  const rows = await api("/api/history?limit=100");
  $("#history").innerHTML = rows.length ? rows.map((r) => `<div><small>${esc(fmtDate(r.ts))} · ${esc(r.source)}${r.device_id ? " · " + esc(r.device_id) : ""}</small><br>
    <b>${esc(r.user_text)}</b><br>${esc(r.reply)}</div>`).join("") : `<p class="hint">Sem histórico.</p>`;
}
$("#settings-form").elements.stt_engine.addEventListener("change", toggleSttFields);
$("#llm-preset").addEventListener("change", (e) => {
  const p = PRESETS[e.target.value];
  if (!p) return;
  const form = $("#settings-form");
  form.elements.llm_base_url.value = p.llm_base_url;
  form.elements.llm_model.value = p.llm_model;
  if (e.target.value === "groq") { form.elements.stt_base_url.value = p.llm_base_url; form.elements.stt_model.value = "whisper-large-v3"; }
});
function collectSettings() {
  const form = $("#settings-form"), out = { home_devices: readHomeEditor(), routines: readRoutineEditor().filter((r) => r.name) };
  Object.keys(state.settings).forEach((k) => {
    const input = form.elements[k];
    if (!input) return;
    if (input.type === "checkbox") out[k] = input.checked;
    else if (input.type === "number") out[k] = +input.value;
    else out[k] = input.value.trim();
  });
  return out;
}
$("#settings-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const saved = await api("/api/settings", { method: "PUT", body: collectSettings() });
    fillSettings(saved);
    toast(saved._applied_to ? `Salvo e aplicado em ${saved._applied_to} aparelho(s) na hora` : "Ajustes salvos");
    refreshStatus();
  } catch (err) { toast(err.message, true); }
});
$("#llm-test").addEventListener("click", async () => {
  try {
    fillSettings(await api("/api/settings", { method: "PUT", body: collectSettings() }));
    const r = await api("/api/llm/test", { method: "POST" });
    toast("IA respondeu: " + r.reply);
  } catch (err) { toast(err.message, true); }
});
$("#weather-test").addEventListener("click", async () => {
  try {
    fillSettings(await api("/api/settings", { method: "PUT", body: collectSettings() }));
    const r = await api("/api/weather");
    toast(r.text);
  } catch (err) { toast(err.message, true); }
});
$("#gcal-test").addEventListener("click", async () => {
  try {
    fillSettings(await api("/api/settings", { method: "PUT", body: collectSettings() }));
    const r = await api("/api/gcal/test", { method: "POST" });
    toast("Conectado à agenda: " + r.calendar);
  } catch (err) { toast(err.message, true); }
});
$("#password-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if ($("#acc-new").value !== $("#acc-confirm").value) return toast("As senhas novas não são iguais", true);
  try {
    await api("/api/auth/password", { method: "POST", body: {
      current: $("#acc-current").value, new: $("#acc-new").value, username: $("#acc-user").value.trim() || null } });
    e.target.reset();
    $("#acc-user").value = state.username || "";
    toast("Senha trocada. As outras sessões foram desconectadas.");
  } catch (err) { toast(err.message, true); }
});

$("#ble-setup").addEventListener("click", async () => {
  try {
    const info = await api("/api/server-info");
    const params = new URLSearchParams({ host: info.host, port: info.port, token: info.token,
                                         tls_port: info.tls_port, ca: info.ca });
    window.open("/configurar.html#" + params.toString(), "_blank", "noopener");
  } catch (err) { toast(err.message, true); }
});

async function rotate(name) {
  if (!confirm(`Gerar um ${name} novo? O antigo para de funcionar.`)) return;
  try {
    const r = await api("/api/tokens/rotate", { method: "POST", body: { name } });
    $("#token-out").innerHTML = `Novo ${esc(name)}: <code>${esc(r.token)}</code> (guarde agora; também está no server/.env)`;
  } catch (err) { toast(err.message, true); }
}
// ---- backup ----
function restoredText(r) {
  const n = r.restored || {};
  return `Restaurado: ${n.settings || 0} ajustes, ${n.secrets || 0} chaves, ${n.devices || 0} aparelhos, ${n.alarms || 0} alarmes, ` +
    `${n.events || 0} compromissos, ${n.lists || 0} listas e ${n.notes || 0} notas.`;
}

async function loadLocalBackups() {
  try {
    const items = await api("/api/backup/local");
    $("#backup-local").innerHTML = items.length ? items.map((b) => `
      <div class="row-between"><span>${esc(new Date(b.created).toLocaleString("pt-BR"))}</span>
        <button class="btn small" data-restore-local="${esc(b.name)}">Restaurar</button></div>`).join("") : "Nenhum.";
  } catch (e) { $("#backup-local").textContent = e.message; }
}

$("#backup-export").addEventListener("click", async () => {
  const password = $("#backup-pass").value;
  try {
    const doc = await api("/api/backup/export", { method: "POST", body: { password: password || null } });
    const blob = new Blob([JSON.stringify(doc, null, 1)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `jorge-backup-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    $("#backup-out").textContent = password ? "Backup baixado com as chaves cifradas. Guarde a senha: sem ela as chaves não voltam."
      : "Backup baixado (sem chaves de API e tokens).";
  } catch (e) { toast(e.message, true); }
});

$("#backup-file").addEventListener("change", async (ev) => {
  const file = ev.target.files[0];
  ev.target.value = "";
  if (!file) return;
  if (file.size > 5 * 1024 * 1024) { toast("Arquivo grande demais", true); return; }
  let doc;
  try { doc = JSON.parse(await file.text()); } catch { toast("Arquivo de backup ilegível", true); return; }
  if (!confirm("Restaurar este backup? Os ajustes, alarmes, listas e notas atuais serão substituídos.")) return;
  let password = $("#backup-pass").value || null;
  if (doc && doc.secrets && !password) password = prompt("Este backup tem chaves cifradas. Senha do backup:") || null;
  try {
    const r = await api("/api/backup/restore", { method: "POST", body: { backup: doc, password } });
    $("#backup-out").textContent = restoredText(r);
    toast("Backup restaurado");
    loadSettings();
  } catch (e) { toast(e.message, true); }
});

$("#backup-local").addEventListener("click", async (ev) => {
  const btn = ev.target.closest("[data-restore-local]");
  if (!btn || !confirm("Voltar para este backup automático? Os dados atuais serão substituídos.")) return;
  try {
    const r = await api(`/api/backup/local/${encodeURIComponent(btn.dataset.restoreLocal)}/restore`, { method: "POST" });
    $("#backup-out").textContent = restoredText(r);
    toast("Backup restaurado");
    loadSettings();
  } catch (e) { toast(e.message, true); }
});

$("#rotate-admin").addEventListener("click", () => rotate("ADMIN_TOKEN"));
$("#rotate-device").addEventListener("click", () => rotate("DEVICE_TOKEN"));

$("#clear-history").addEventListener("click", async () => {
  if (!confirm("Apagar todo o histórico?")) return;
  await api("/api/history", { method: "DELETE" });
  loadSettings();
});

// ---------------- início ----------------
function start() {
  $("#acc-user").value = state.username || "";
  loadChat().catch(() => {});
  fetchSettings().then(renderHome).catch(() => {});
  refreshStatus();
  setInterval(refreshStatus, 3000);
  setInterval(() => { if (document.querySelector("#tab-alarms.active")) loadAlarms(); }, 15000);
}

if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});

(async () => {
  state.token = load("token");
  if (state.token) checkSession(); else showLogin();
})();
