/* ════════════════════════════════════════════════════════════════
   Asistente del Albacete Balompié — chat EFÍMERO.
   El historial vive solo en memoria (este array) y se manda al backend en
   cada petición. Al refrescar la página se reinicia todo. No se guarda nada.
   ════════════════════════════════════════════════════════════════ */
"use strict";

const CREST = `<img src="/escudo.png?v=3" alt="Albacete Balompié" class="crest-img" />`;

// Sugerencias mostradas bajo el chat.
const SUGGESTIONS = [
  "¿Cómo saco el abono de temporada?",
  "¿Cómo compro entradas para un partido?",
  "¿Cuándo es el primer partido de la temporada?",
  "¿Qué fue el Queso Mecánico?",
];

const $ = (id) => document.getElementById(id);
const chat = $("chat"), input = $("input"), composer = $("composer"),
      sendBtn = $("send"), suggest = $("suggest");

// Historial en memoria (se pierde al refrescar). Cada elemento: {role, content}.
let messages = [];
let busy = false;

// Id de sesión efímero (solo para el rate limit; no se persiste).
const SESSION_ID = (crypto.randomUUID && crypto.randomUUID()) ||
  ("s-" + Date.now() + "-" + Math.random().toString(16).slice(2));

function api(path, opts = {}){
  const headers = Object.assign({ "X-User-Id": SESSION_ID }, opts.headers || {});
  return fetch(path, Object.assign({}, opts, { headers }));
}

/* ── Render ───────────────────────────────────────────────────── */
function esc(s){ return s.replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c])); }
function inline(s){ return esc(s).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>"); }
function stripCites(t){ return (t || "").replace(/\s*\[\d+(?:\s*,\s*\d+)*\]/g, ""); }

function markdown(text){
  const lines = (text || "").split(/\r?\n/);
  let html = "", list = null, para = [];
  const fp = () => { if(para.length){ html += "<p>" + para.map(inline).join("<br>") + "</p>"; para = []; } };
  const fl = () => { if(list){ html += "<ul>" + list.map(li => "<li>" + inline(li) + "</li>").join("") + "</ul>"; list = null; } };
  for(const raw of lines){
    const line = raw.trim();
    const m = line.match(/^[\*\-•]\s+(.*)$/);
    if(m){ fp(); (list = list || []).push(m[1]); }
    else if(!line){ fp(); fl(); }
    else { fl(); para.push(line); }
  }
  fp(); fl();
  return html || "<p></p>";
}

function scrollDown(){ chat.scrollTop = chat.scrollHeight; }

function addUser(text){
  const row = document.createElement("div");
  row.className = "row user";
  row.innerHTML = `<div class="bubble">${markdown(text)}</div>`;
  chat.appendChild(row); scrollDown();
}
function addBot(text){
  const row = document.createElement("div");
  row.className = "row bot";
  row.innerHTML = `<div class="avatar">${CREST}</div><div class="bubble">${markdown(stripCites(text))}</div>`;
  chat.appendChild(row); scrollDown();
}
function addTyping(){
  const row = document.createElement("div");
  row.className = "row bot";
  row.innerHTML = `<div class="avatar">${CREST}</div><div class="bubble"><div class="typing"><span></span><span></span><span></span></div></div>`;
  chat.appendChild(row); scrollDown();
  return row;
}
function addError(msg){
  const row = document.createElement("div");
  row.className = "row bot";
  row.innerHTML = `<div class="avatar">${CREST}</div><div class="bubble error">${esc(msg)}</div>`;
  chat.appendChild(row); scrollDown();
}

/* ── Envío ────────────────────────────────────────────────────── */
async function send(text){
  if(busy || !text.trim()) return;
  busy = true; sendBtn.disabled = true;

  const history = messages.slice();          // turnos previos (contexto)
  addUser(text);
  messages.push({ role: "user", content: text });
  input.value = "";
  const typing = addTyping();

  try{
    const res = await api("/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: text, history }),
    });
    typing.remove();
    if(!res.ok){
      let msg = "Ups, no he podido conectar con el servidor. Inténtalo de nuevo en un momento.";
      try{ const e = await res.json(); if(e && e.detail) msg = e.detail; }catch(_){}
      addError(msg);
      return;
    }
    const data = await res.json();
    addBot(data.answer);
    messages.push({ role: "assistant", content: data.answer });
  }catch(err){
    typing.remove();
    addError("Ups, no he podido conectar con el servidor. Inténtalo de nuevo en un momento.");
    console.error(err);
  }finally{
    busy = false; sendBtn.disabled = false; input.focus();
  }
}

/* ── Sugerencias y bienvenida ─────────────────────────────────── */
function renderSuggestions(){
  suggest.innerHTML = SUGGESTIONS.map(q =>
    `<button class="suggest__chip" type="button" data-q="${esc(q)}">${esc(q)}</button>`).join("");
}

/* ── Eventos ──────────────────────────────────────────────────── */
composer.addEventListener("submit", (e) => { e.preventDefault(); send(input.value); });
document.addEventListener("click", (e) => {
  const chip = e.target.closest("[data-q]");
  if(chip) send(chip.dataset.q);
});

/* ── Arranque ─────────────────────────────────────────────────── */
// Fondo del campo: una imagen al azar en cada carga.
const _bg = 1 + Math.floor(Math.random() * 3);
chat.style.setProperty("--chat-bg", `url('/bg${_bg}.jpg?v=3')`);

addBot("¡Pregúntame lo que quieras sobre el Albacete Balompié!");
renderSuggestions();
input.focus();
