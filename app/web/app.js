"use strict";
const TOKEN = document.querySelector('meta[name="monfi-token"]').content;
const $ = (s, el = document) => el.querySelector(s);
const view = $("#view");
const PAGE = 100;
let PREFS = {};

const api = async (path, body) => {
  const opt = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Monfi-Token": TOKEN },
    body: JSON.stringify(body),
  };
  const r = await fetch(path, opt);
  return r.json();
};
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const size = (n) => n >= 1073741824 ? (n / 1073741824).toFixed(1) + " GB" : Math.round(n / 1048576) + " MB";
const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const PLAY_ICON = '<svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>';

/* ---------- fondo: collage de portadas (oscurecido y desenfocado por CSS) ---------- */
function mosaic(posters) {
  const m = $("#mosaic");
  posters = posters.filter(Boolean);
  if (m.childElementCount || !posters.length) return;
  for (let i = 0; i < 63; i++) {
    const img = new Image();
    img.src = posters[i % posters.length]; img.alt = ""; img.loading = "lazy";
    m.append(img);
  }
}

/* ---------- tarjetas ---------- */
function card(a, sub, onClick) {
  const c = $("#tplCard").content.firstElementChild.cloneNode(true);
  const img = $("img", c);
  if (a.poster) img.src = a.poster; else img.replaceWith(el('<div class="skel"></div>'));
  if (a.score) $(".poster", c).append(el(`<span class="score">★ ${(a.score / 10).toFixed(1)}</span>`));
  $(".ct", c).textContent = a.title;
  $(".cs", c).textContent = sub || "";
  c.title = a.title_en && a.title_en !== a.title ? `${a.title}\n${a.title_en}` : a.title;
  c.onclick = onClick || (() => go("anime/" + a.id));
  return c;
}

/* Las secciones vienen de AniList; la ficha y los torrents usan Kitsu. */
async function openFromAniList(a) {
  toast("Abriendo " + a.title + "…");
  const r = await api(`/api/kitsu_for/${a.anilist}?title=` + encodeURIComponent(a.title));
  if (!r.kitsu_id) { toast(r.error || "No encuentro este anime", { spin: false, err: true }); hideToast(5000); return; }
  $("#toast").hidden = true;
  go("anime/" + r.kitsu_id);
}
const aniSub = (a) => [a.format, a.year, a.airing > 1 ? `en emisión · ep ${a.airing - 1}` : a.airing === 1 ? "próximamente" : a.episodes ? a.episodes + " eps" : ""]
  .filter(Boolean).join(" · ");

/* ---------- navegación ---------- */
function go(route) { location.hash = route; }
async function route() {
  closeDrawer();
  const h = location.hash.slice(1);
  let m;
  scrollTo(0, 0);
  if (h === "settings") return settingsView();
  if (h === "setup") return setupView();
  if ((m = h.match(/^anime\/(\d+)/))) return openAnime(m[1]);
  return home();
}
addEventListener("hashchange", route);
document.addEventListener("click", (e) => {
  const g = e.target.closest("[data-go]");
  if (!g) return;
  e.preventDefault();
  const r = g.dataset.go;
  if (r === "back") { history.length > 1 ? history.back() : go(""); return; }
  if (r === "home") { $("#q").value = ""; if (location.hash.length > 1) go(""); else home(); } else go(r);
});
addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });

/* ---------- columna izquierda: seguir viendo ---------- */
async function rail() {
  const box = $("#rail");
  const h = await api("/api/history").catch(() => ({}));
  box.innerHTML = "<h2>Seguir viendo</h2>";
  if (!h.items?.length) { box.append(el('<p class="hint">Lo que veas aparecerá aquí para retomarlo en un clic.</p>')); return; }
  for (const it of h.items) {
    const row = el(`<div class="cw" role="button" tabindex="0">
      ${it.poster ? `<img src="${esc(it.poster)}" alt="" loading="lazy">` : '<div class="ph"></div>'}
      <div><b>${esc(it.title)}</b><span>${it.ep ? "Siguiente: ep " + (it.ep + 1) : "Película"}</span></div>
      <button class="x" title="Quitar de la lista" aria-label="Quitar ${esc(it.title)} de seguir viendo">✕</button></div>`);
    row.onclick = () => go("anime/" + it.id);
    row.onkeydown = (e) => { if (e.key === "Enter") go("anime/" + it.id); };
    $(".x", row).onclick = async (e) => {
      e.stopPropagation();
      row.style.opacity = ".3";
      await api("/api/history/remove", { kitsu_id: it.id });
      rail();
    };
    box.append(row);
  }
}

/* ---------- inicio ---------- */
let discoverCache = null, genre = null;
async function home() {
  view.innerHTML = '<div class="empty">Cargando…</div>';
  const d = discoverCache || await api("/api/discover").catch(() => ({ sections: [] }));
  if (d.sections?.length) discoverCache = d;
  view.innerHTML = "";
  const secs = d.sections || [];
  mosaic(secs.flatMap((s) => s.items.map((a) => a.poster)));
  if (!secs.length) return homeFallback();
  const main = secs.filter((s) => !s.key.startsWith("g_"));
  const genres = secs.filter((s) => s.key.startsWith("g_"));
  for (const s of main) view.append(row(s));
  if (!genres.length) return;
  genre = genre && genres.some((g) => g.key === genre) ? genre : genres[0].key;
  const gsec = el('<section class="section"><h2>Por género</h2><div class="chips"></div><div class="slot"></div></section>');
  const paint = () => {
    $(".chips", gsec).replaceChildren(...genres.map((g) => {
      const b = el(`<button class="${g.key === genre ? "on" : ""}">${esc(g.title)}</button>`);
      b.onclick = () => { genre = g.key; paint(); };
      return b;
    }));
    const g = genres.find((x) => x.key === genre);
    $(".slot", gsec).replaceChildren(grid(g.items));
  };
  paint();
  view.append(gsec);
}
function row(s) {
  const sec = el(`<section class="section"><h2>${esc(s.title)}</h2><div class="row"></div></section>`);
  for (const a of s.items) $(".row", sec).append(card(a, aniSub(a), () => openFromAniList(a)));
  return sec;
}
function grid(items) {
  const g = el('<div class="grid"></div>');
  for (const a of items) g.append(card(a, aniSub(a), () => openFromAniList(a)));
  return g;
}
async function homeFallback() {
  const t = await api("/api/search?q=");
  mosaic((t.results || []).map((a) => a.poster));
  const sec = el('<section class="section"><h2>Populares</h2><div class="grid"></div></section>');
  for (const a of t.results || []) $(".grid", sec).append(card(a, [a.year, a.subtype].filter(Boolean).join(" · ")));
  if (!t.results?.length) sec.append(el('<div class="empty">Ni AniList ni Kitsu responden ahora mismo. Revisa la conexión.</div>'));
  view.append(sec);
}

/* ---------- búsqueda ---------- */
let searchTimer, searchSeq = 0;
async function search(q) {
  if (!q.trim()) return route();
  const seq = ++searchSeq;
  const r = await api("/api/search?q=" + encodeURIComponent(q));
  if (seq !== searchSeq) return;
  closeDrawer();
  view.innerHTML = '<section class="section"><h2>Resultados</h2><div class="grid"></div></section>';
  const g = $(".grid", view);
  if (!r.results?.length) { g.replaceWith(el('<div class="empty">Nada por aquí. Prueba con el título en romaji o en inglés.</div>')); return; }
  for (const a of r.results) g.append(card(a, [a.year, a.subtype, a.episodes ? a.episodes + " eps" : ""].filter(Boolean).join(" · ")));
}
$("#searchForm").onsubmit = (e) => { e.preventDefault(); search($("#q").value); };
$("#q").oninput = () => { clearTimeout(searchTimer); searchTimer = setTimeout(() => search($("#q").value), 350); };

/* ---------- ficha ---------- */
let current = null, page = 0;
async function openAnime(id) {
  view.innerHTML = '<div class="empty">Cargando…</div>';
  const a = await api("/api/anime/" + id);
  if (a.error) { view.innerHTML = `<div class="empty">${esc(a.error)}</div>`; return; }
  current = a;
  const isMovie = a.subtype === "movie";
  const next = isMovie ? null : Math.min((a.last_ep || 0) + 1, a.episodes || Infinity);
  page = next ? Math.floor((next - 1) / PAGE) : 0;
  const meta = [a.year, a.subtype && a.subtype.toUpperCase(), a.episodes ? a.episodes + " episodios" : a.aired ? a.aired + " emitidos" : "",
    a.rating ? "★ " + (a.rating / 10).toFixed(1) : ""].filter(Boolean);
  view.innerHTML = "";
  const hero = el(`<div class="hero">
    <div class="ban" style="background-image:url('${esc(a.banner || a.poster)}')"></div>
    <button class="back" data-go="back">◀ Volver</button>
    <div class="in">
      <div class="poster">${a.poster ? `<img src="${esc(a.poster)}" alt="">` : ""}</div>
      <div>
        <h1>${esc(a.title)}</h1>
        ${a.title_en && a.title_en !== a.title ? `<div class="hint" style="margin:-4px 0 12px;font-size:16px">${esc(a.title_en)}</div>` : ""}
        <div class="meta">${meta.map((m) => `<span>${esc(m)}</span>`).join("")}</div>
        <div class="syn clamp">${esc(a.synopsis || "Sin sinopsis.")}</div>
        <button class="more" hidden>Leer más</button>
        <div class="actions">
          <button class="btn primary" id="playMain">${PLAY_ICON}<span>${isMovie ? "Ver película" : "Ver episodio " + next}</span></button>
          <button class="btn ghost" id="pickBtn">Elegir torrent</button>
          <span class="hint">${isMovie ? "" : "Pulsa cualquier episodio para elegir torrent o verlo."}</span>
        </div>
      </div>
    </div></div>`);
  view.append(hero);
  const syn = $(".syn", hero), more = $(".more", hero);
  requestAnimationFrame(() => { more.hidden = syn.scrollHeight <= syn.clientHeight + 2; });
  more.onclick = () => { const open = syn.classList.toggle("clamp"); more.textContent = open ? "Leer más" : "Leer menos"; };
  $("#playMain").onclick = () => play(id, next);
  $("#pickBtn").onclick = () => openEpisode(next);
  if (!isMovie) renderEpisodes(next);
}

function renderEpisodes(next) {
  const a = current;
  let box = $("#eps");
  if (!box) { box = el('<section class="section" id="eps"><h2>Episodios</h2><div class="pages"></div><div class="eps"></div><div class="epnum"></div></section>'); view.append(box); }
  const total = a.episodes || a.aired || 0;
  const pages = $(".pages", box), gridEl = $(".eps", box), extra = $(".epnum", box);
  pages.innerHTML = ""; gridEl.innerHTML = ""; extra.innerHTML = "";
  if (total > PAGE) {
    for (let p = 0; p * PAGE < total; p++) {
      const b = el(`<button class="${p === page ? "on" : ""}">${p * PAGE + 1}–${Math.min(total, (p + 1) * PAGE)}</button>`);
      b.onclick = () => { page = p; renderEpisodes(next); };
      pages.append(b);
    }
  }
  const from = page * PAGE + 1, to = Math.min(total, (page + 1) * PAGE);
  for (let n = from; n <= to; n++) {
    const b = el(`<button class="ep ${n <= (a.last_ep || 0) ? "seen" : ""} ${n === next ? "next" : ""}" title="Episodio ${n}">${n}</button>`);
    b.onclick = () => openEpisode(n);
    gridEl.append(b);
  }
  const inp = el('<label>Otro episodio: <input type="number" min="1" placeholder="nº"></label>');
  $("input", inp).onkeydown = (e) => { if (e.key === "Enter" && e.target.value) openEpisode(+e.target.value); };
  extra.append(inp);
}

/* ---------- panel del episodio: ver automático o elegir torrent ---------- */
const ES = { verified: ["ES ✓", "es"], title: ["ES", "es"], multi: ["MULTI-SUBS", ""], no: ["SIN ES", ""], "": ["", ""] };
const ST = { cached: "Listo al instante", unknown: "Sin comprobar", likely_blocked: "Probablemente bloqueado", not_cached: "No está en caché", unavailable: "No disponible", blocked: "Bloqueado por el debrid", dead: "Sin semillas" };
const OFF = ["blocked", "dead", "not_cached", "unavailable"];
let drawerSeq = 0;
function closeDrawer() { $("#drawer").hidden = true; $("#scrim").hidden = true; drawerSeq++; }
$("#scrim").onclick = closeDrawer;

async function openEpisode(ep) {
  const a = current, seq = ++drawerSeq;
  const d = $("#drawer");
  const label = ep ? "Episodio " + ep : "Película";
  d.innerHTML = `<div class="dh"><h3>${label}<small>${esc(a.title)}</small></h3><button class="close" aria-label="Cerrar">✕</button></div>
    <button class="btn primary" id="dAuto">${PLAY_ICON}<span>Ver ${ep ? "ep " + ep : ""} (automático)</span></button>
    <p class="hint">Automático elige el mejor torrent según tus opciones. Si prefieres otro, elígelo abajo.</p>
    <h2 style="margin-top:22px">Torrents</h2><div class="list"><div class="empty"><div class="spin" style="margin:0 auto 10px"></div>Buscando en Nyaa y nekoBT y comprobando el debrid…</div></div>`;
  d.hidden = false; $("#scrim").hidden = false; d.scrollTop = 0;
  $(".close", d).onclick = closeDrawer;
  $("#dAuto").onclick = () => { closeDrawer(); play(a.id, ep); };
  const r = await api(`/api/streams?kitsu_id=${a.id}` + (ep ? `&ep=${ep}` : "")).catch(() => ({ error: "El servidor no responde" }));
  if (seq !== drawerSeq) return;
  const list = $(".list", d);
  list.innerHTML = "";
  let hidden = 0;
  for (const s of r.streams || []) {
    const off = OFF.includes(s.status);
    if (off && PREFS.show_unplayable === false) { hidden++; continue; }
    const es = ES[s.es] || ES[""];
    const auto = s.infohash === r.auto;
    const it = el(`<div class="item ${auto ? "auto" : ""} ${off ? "off" : ""}">
      <span class="dot ${s.status}" title="${esc(ST[s.status] || s.status)}${s.provider === "tb" ? " (TorBox)" : ""}"></span>
      <div><div class="iname">${esc(s.name)}</div><div class="imeta">
        ${s.res ? `<span class="chip ${s.res >= 2160 ? "k4" : "res"}">${s.res >= 2160 ? "4K" : s.res + "p"}</span>` : ""}${es[0] ? `<span class="chip ${es[1]}">${es[0]}</span>` : ""}${s.audio_es ? '<span class="chip es">AUDIO ES</span>' : ""}
        <span>${esc(s.group)}</span>${s.source === "nekobt" ? '<span title="Encontrado en nekoBT">nekoBT</span>' : ""}<span>${size(s.size)}</span><span>▲ ${s.seeders}</span>${s.pack ? "<span>Pack</span>" : ""}
        ${auto ? '<span class="tag-auto">★ automático</span>' : ""}</div></div>
      <button class="btn ghost small" ${off ? "disabled" : ""}>Ver</button></div>`);
    $("button", it).onclick = () => { closeDrawer(); play(a.id, ep, s.infohash); };
    list.append(it);
  }
  if (!list.childElementCount) list.append(el(`<div class="empty">${esc(r.error || "No hay torrents para este episodio.")}</div>`));
  d.append(el(`<div class="legend">
    <span><i class="dot cached"></i>Listo al instante</span><span><i class="dot unknown"></i>Sin comprobar</span>
    <span><i class="dot not_cached"></i>No en caché</span><span><i class="dot blocked"></i>Bloqueado</span>
    ${hidden ? `<span>${hidden} ocultos (Opciones)</span>` : ""}</div>`));
}

/* ---------- reproducir ---------- */
let polling = null;
function toast(text, { spin = true, err = false, pct = null } = {}) {
  const t = $("#toast");
  t.hidden = false; t.classList.toggle("err", err);
  $("#toastSpin").className = "spin" + (spin ? "" : " done");
  $("#toastText").textContent = text;
  const bar = $("#toastBar");
  bar.hidden = pct === null; if (pct !== null) $("i", bar).style.width = pct + "%";
}
let hideTimer;
const hideToast = (ms) => { clearTimeout(hideTimer); hideTimer = setTimeout(() => ($("#toast").hidden = true), ms); };

async function play(kitsuId, ep, infohash) {
  clearTimeout(hideTimer);
  toast("Buscando el mejor torrent en Nyaa y nekoBT…");
  clearInterval(polling);
  polling = setInterval(poll, 1200);
  const r = await api("/api/play", { kitsu_id: kitsuId, ep, infohash });
  if (!r.ok) { clearInterval(polling); toast(r.error || "No se pudo reproducir", { spin: false, err: true }); hideToast(7000); return; }
  if (current && ep && current.id === kitsuId) current.last_ep = Math.max(current.last_ep || 0, ep);
  rail();
}
const SUBS = {
  embedded: ["subtítulos en español del vídeo", false],
  sync: ["sincronizando subtítulos en español…", true],
  translating: ["la IA está traduciendo los subtítulos…", true],
  translated: ["subtítulos en español (IA) listos", false],
  none: ["sin subtítulos en español para este vídeo", false],
};
async function poll() {
  const s = await api("/api/status");
  setAI(s.ai);
  if (s.stage === "error") { clearInterval(polling); toast(s.text, { spin: false, err: true }); hideToast(7000); return; }
  if (s.stage !== "playing") { toast(s.text || "Preparando…"); return; }
  const [txt, busy] = SUBS[s.subs] || ["abriendo en MPV…", true];
  toast(`▶ ${s.title} — ${txt}`, { spin: busy, pct: s.subs === "translating" ? (s.progress ?? 0) : null });
  if (!busy) { clearInterval(polling); hideToast(6000); }
}

/* ---------- opciones ---------- */
const OPTS = [
  ["max_res", "Resolución máxima", "Nunca elegirá nada por encima.", [[2160, "4K"], [1080, "1080p"], [720, "720p"]]],
  ["min_res", "Calidad mínima buena", "Lo que cuenta como buena calidad al elegir.", [[2160, "4K"], [1080, "1080p"], [720, "720p"], [480, "480p"]]],
  ["priority", "Prioridad", "Español primero: un torrent con subs en español aunque haya otro con más calidad. Calidad: la mejor imagen y la IA traduce.", [["es", "Español primero"], ["quality", "Máxima calidad"]]],
  ["spanish", "Español preferido", "Qué pista elegir cuando el vídeo trae varias.", [["castellano", "Castellano"], ["latino", "Latino"], ["any", "Me da igual"]]],
  ["translator", "Traductor", "Si no hay subs en español, quién traduce los ingleses.", [["auto", "Automático"], ["local", "IA local"], ["deepl", "DeepL"], ["off", "No traducir"]]],
];
async function settingsView() {
  const r = await api("/api/settings");
  PREFS = r.settings;
  view.innerHTML = "";
  view.append(el('<button class="back" data-go="home">◀ Inicio</button>'));
  view.append(el('<h2>Opciones</h2>'));
  const p = el('<div class="panel"><h3>Qué ver y cómo</h3><p>Se aplican al botón «Ver» (elección automática).</p></div>');
  const save = async (patch) => { PREFS = (await api("/api/settings", patch)).settings; paintWait(); settingsView(); };
  for (const [key, label, help, choices] of OPTS) {
    const f = el(`<div class="field"><label>${label}<small>${help}</small></label><div class="seg"></div></div>`);
    for (const [v, t] of choices) {
      const b = el(`<button class="${PREFS[key] === v ? "on" : ""}">${t}</button>`);
      b.onclick = () => save({ [key]: v });
      $(".seg", f).append(b);
    }
    p.append(f);
  }
  const sw = (key, label, help) => {
    const f = el(`<div class="field"><label>${label}<small>${help}</small></label><div><button class="switch ${PREFS[key] ? "on" : ""}" aria-label="${label}"></button></div></div>`);
    $(".switch", f).onclick = () => save({ [key]: !PREFS[key] });
    p.append(f);
  };
  sw("wait_subs", "Esperar los subtítulos en español", "MPV se abre en pausa y arranca solo cuando están (traducidos, sincronizados o los del vídeo). Espacio para ver ya.");
  sw("audio_es", "Audio en español primero", "Pone delante los torrents con doblaje en español (lo saben los de nekoBT) y MPV usa ese audio. Con doblaje no espera a los subtítulos.");
  sw("packs", "Permitir packs", "Temporadas completas (batch) en la elección automática.");
  sw("show_unplayable", "Ver también lo no disponible", "En «Elegir torrent», enseñar lo bloqueado o que no está en caché.");
  const size = el(`<div class="field"><label>Tamaño máximo por episodio<small>En GB. 0 = sin límite (los packs no cuentan).</small></label><div><input type="number" min="0" max="500" step="0.5" value="${PREFS.max_size_gb}"></div></div>`);
  $("input", size).onchange = (e) => save({ max_size_gb: +e.target.value || 0 });
  p.append(size);
  view.append(p);
  const ai = r.ai || {};
  view.append(el(`<div class="panel"><h3>Cuentas, IA y requisitos</h3>
    <p>Traductores disponibles: <b>${esc((r.translators || []).join(", ") || "ninguno")}</b>${ai.available ? ` · IA local: <b>${esc(ai.model)}</b>` : " · IA local no instalada"}.</p>
    <button class="btn primary small" data-go="setup"><span>Abrir el asistente de configuración</span></button></div>`));
  const rs = el(`<div class="panel"><h3>Si algo se queda colgado</h3>
    <p>Reinicia el servidor de MonfiAnime (tarda unos segundos; la app se recarga sola).</p>
    <button class="btn ghost small"><span>Reiniciar MonfiAnime</span></button></div>`);
  $("button", rs).onclick = async (e) => {
    e.currentTarget.disabled = true;
    toast("Reiniciando MonfiAnime…");
    await api("/api/restart", {}).catch(() => {});
    for (let i = 0; i < 40; i++) {
      await sleep(1500);
      try { if ((await fetch("/health")).ok) { location.reload(); return; } } catch (err) { /* aún no */ }
    }
    toast("No vuelve a arrancar: mira logs\\addon.log", { spin: false, err: true });
  };
  view.append(rs);
  view.append(await updatePanel());
}

/* ---------- actualizaciones ---------- */
async function updatePanel() {
  const u = await api("/api/update/status?force=1").catch(() => ({ error: "red" }));
  const p = el('<div class="panel"><h3>Actualizaciones</h3><div class="upd"></div></div>');
  const box = $(".upd", p);
  if (u.dev) { box.append(el("<p>Copia de desarrollo (git): se actualiza con git, no desde aquí.</p>")); return p; }
  if (u.error === "token") { box.append(el(`<p>No puedo leer el repo de MonfiAnime. Si es privado, pon tu código de GitHub en el <a href="#setup">asistente</a> (paso de cuentas).</p>`)); return p; }
  if (u.error) { box.append(el("<p>No se pudo comprobar (¿sin internet?).</p>")); return p; }
  if (!u.available) { box.append(el(`<p>Tienes la última versión${u.current ? ` (${esc(u.current.slice(0, 7))})` : ""}.</p>`)); return p; }
  box.append(el(`<p>Hay una versión nueva. Novedades:</p>`));
  box.append(changes(u.commits));
  const b = el('<button class="btn primary small"><span>Actualizar ahora</span></button>');
  b.onclick = () => runUpdate(b);
  box.append(b);
  return p;
}
function changes(commits) {
  const ul = el('<ul class="changes"></ul>');
  for (const c of (commits || []).slice(0, 8)) ul.append(el(`<li><b>${esc(c.date)}</b> ${esc(c.msg)}</li>`));
  return ul;
}
async function runUpdate(btn) {
  if (btn) btn.disabled = true;
  const r = await api("/api/update/apply", {});
  if (!r.ok) { toast(r.error || "No se pudo actualizar", { spin: false, err: true }); hideToast(6000); if (btn) btn.disabled = false; return; }
  for (let i = 0; i < 200; i++) {
    await sleep(1500);
    let s;
    try { s = await api("/api/update/status"); } catch (e) { s = null; }
    const j = s?.job || {};
    if (j.state === "error") { toast(j.step, { spin: false, err: true }); if (btn) btn.disabled = false; return; }
    if (j.state === "running") toast(j.step, { pct: j.pct });
    if (!s || j.state === "done") {
      toast("Actualizado. Reiniciando MonfiAnime…");
      for (let k = 0; k < 40; k++) {
        await sleep(1500);
        try { const h = await api("/api/update/status"); if (!h.job?.state) { location.reload(); return; } } catch (e) { /* reiniciando */ }
      }
    }
  }
}
async function updateNotice() {
  const u = await api("/api/update/status").catch(() => ({}));
  if (!u.available) return;
  const n = el(`<div class="notice"><div><b>Hay una actualización de MonfiAnime</b><span>${esc(u.commits?.[0]?.msg || "Mejoras y arreglos")}${u.commits?.length > 1 ? ` y ${u.commits.length - 1} más` : ""}</span></div>
    <button class="btn primary small">Actualizar</button><button class="close" aria-label="Ahora no">✕</button></div>`);
  $(".btn", n).onclick = () => { n.remove(); runUpdate(); };
  $(".close", n).onclick = () => n.remove();
  document.body.append(n);
}

/* ---------- asistente de configuración ---------- */
let step = 0;
const STEPS = ["Bienvenida", "Requisitos", "Debrid", "Subtítulos e IA", "Listo"];
async function setupView() {
  const s = await api("/api/setup/status");
  view.innerHTML = "";
  if (s.configured) view.append(el('<button class="back" data-go="settings">◀ Opciones</button>'));
  view.append(el('<h2>Configuración</h2>'));
  const bar = el('<div class="steps"></div>');
  STEPS.forEach((t, i) => bar.append(el(`<span class="${i === step ? "on" : i < step ? "done" : ""}">${i + 1}. ${t}</span>`)));
  view.append(bar);
  const p = el('<div class="panel"></div>');
  view.append(p);
  const nav = (back, next, label = "Siguiente") => {
    const d = el('<div class="actions"></div>');
    if (back) { const b = el('<button class="btn ghost small"><span>Atrás</span></button>'); b.onclick = () => { step--; setupView(); }; d.append(b); }
    if (next) { const b = el(`<button class="btn primary small"><span>${label}</span></button>`); b.onclick = next; d.append(b); }
    p.append(d);
  };
  const check = (ok, title, detail, optional) => el(`<div class="check ${ok ? "ok" : optional ? "opt" : "no"}"><b>${ok ? "✓" : optional ? "!" : "✗"}</b><span>${title}<small>${detail}</small></span></div>`);

  if (step === 0) {
    p.append(el(`<div><h3>Bienvenido a MonfiAnime</h3>
      <p>Buscas un anime, pulsas «Ver» y se abre en MPV con subtítulos en español: los del vídeo, unos sincronizados o una traducción hecha por IA.</p>
      <p>Necesitas: Windows 10/11, una cuenta <b>premium de Real-Debrid</b> (o TorBox) y, para traducir con IA en tu PC, una <b>NVIDIA con 6 GB de VRAM o más</b> (con 16 GB, el modelo grande). Sin gráfica así se puede traducir con DeepL (gratis hasta 1 millón de caracteres).</p></div>`));
    nav(false, () => { step = 1; setupView(); }, "Empezar");
  } else if (step === 1) {
    const c = el('<div class="checks"></div>');
    const g = s.gpu || {};
    c.append(check(!!s.suggested_model, "Gráfica para la IA local",
      g.name ? `${g.name} · ${Math.round(g.vram_mb / 1024)} GB → ${s.suggested_model ? "modelo " + s.suggested_model : "no llega (usarás DeepL)"}` : "No se detecta una NVIDIA (usarás DeepL)", true));
    c.append(check(s.ffmpeg, "ffmpeg", s.ffmpeg ? "Instalado" : "Falta: lo instala el instalador (vuelve a ejecutarlo)"));
    c.append(check(s.alass, "alass (sincronizar subtítulos)", s.alass ? "Instalado" : "Falta: lo instala el instalador", true));
    const mpvRow = check(!!s.mpv, "MPV (reproductor)", s.mpv || "No encontrado");
    c.append(mpvRow);
    p.append(el("<h3>Requisitos del PC</h3>"), c);
    const f = el(`<div class="field"><label>Ruta de MPV<small>Si ya tienes uno (portable o con tu configuración), pon aquí su mpv.exe.</small></label><div><input id="mpvPath" placeholder="${esc(s.mpv || "C:\\ruta\\a\\mpv.exe")}"></div></div>`);
    p.append(f);
    c.append(check(s.mpv_profile, "Configuración de anime para MPV",
      s.mpv_own ? "La de MonfiAnime (Anime4K, menú, atajos de subtítulos)"
        : s.mpv_portable ? "Usando la de tu MPV portable" : "Falta: se instala con el botón de abajo", true));
    if (!s.mpv || !s.mpv_own) {
      const label = !s.mpv ? "Instalar MPV (con configuración de anime)"
        : "Usar la configuración de anime de MonfiAnime (tu MPV y tu config no se tocan)";
      const b = el(`<button class="btn ghost small"><span>${label}</span></button>`);
      b.onclick = async () => { await api("/api/setup/install_mpv", {}); watchJob("mpv", b); };
      const d = el('<div class="actions"></div>');
      d.append(b);
      p.append(d);
    }
    nav(true, () => { const v = $("#mpvPath").value.trim(); if (v) pending.mpv_path = v; step = 2; setupView(); });
  } else if (step === 2) {
    p.append(el(`<div><h3>Real-Debrid o TorBox</h3><p>Tu token de Real-Debrid está en <a href="https://real-debrid.com/apitoken" target="_blank">real-debrid.com/apitoken</a>. Déjalo vacío si ya está guardado (${s.keys.rd_token ? "✓ guardado" : "no guardado"}).</p></div>`));
    p.append(keyField("rd_token", "Token de Real-Debrid", "rd"));
    p.append(keyField("torbox_key", "Clave de TorBox (opcional)", "torbox", s.keys.torbox_key));
    if (s.keys.update_token) p.append(el(`<div><h3 style="margin-top:18px">Actualizaciones (repo privado)</h3><p>Crea un código en <a href="https://github.com/settings/tokens/new?description=MonfiAnime&scopes=repo" target="_blank">github.com/settings/tokens/new</a>: deja marcado «repo», elige la caducidad y pulsa «Generate token». Se guarda solo en este PC. Si el repo es público, déjalo vacío.</p></div>`));
    if (s.keys.update_token) p.append(keyField("update_token", "Código de GitHub", "github", s.keys.update_token));
    nav(true, () => { if (!s.configured && !pending.rd_token && !pending.torbox_key) return alertField("Pon al menos el token de Real-Debrid (o TorBox)."); step = 3; setupView(); });
  } else if (step === 3) {
    p.append(el(`<div><h3>Subtítulos</h3><p>OpenSubtitles (opcional, gratis): busca subtítulos en español hechos por personas. Crea una cuenta y una API key en <a href="https://www.opensubtitles.com/consumers" target="_blank">opensubtitles.com/consumers</a>.</p></div>`));
    p.append(keyField("os_key", "API key de OpenSubtitles", null, s.keys.os_key));
    p.append(keyField("os_user", "Usuario de OpenSubtitles", null, s.keys.os_user, "text"));
    p.append(keyField("os_pass", "Contraseña de OpenSubtitles", null, s.keys.os_pass));
    p.append(el(`<div><h3 style="margin-top:18px">Traducción</h3><p>DeepL (opcional): clave gratuita en <a href="https://www.deepl.com/pro-api" target="_blank">deepl.com/pro-api</a> (plan Developer).</p></div>`));
    p.append(keyField("deepl_key", "Clave de DeepL", "deepl", s.keys.deepl_key));
    const ai = el(`<div class="field"><label>IA local<small>${s.suggested_model ? `Recomendado para tu gráfica: ${s.suggested_model}. Descarga de 2-10 GB, una sola vez.` : "Tu PC no tiene una NVIDIA con memoria suficiente."}</small></label><div></div></div>`);
    if (s.model_installed) $("div", ai).append(el('<span class="msg ok">✓ Instalada</span>'));
    else if (s.suggested_model) {
      const b = el('<button class="btn ghost small"><span>Descargar e instalar la IA</span></button>');
      b.onclick = async () => { const r = await api("/api/setup/install_ai", {}); if (r.ok) watchJob("ai", b); else alertField(r.error); };
      $("div", ai).append(b);
    }
    p.append(ai);
    nav(true, () => { step = 4; setupView(); });
  } else {
    p.append(el(`<div><h3>¡Listo!</h3><p>Al guardar, MonfiAnime se reinicia unos segundos para cargar tu configuración.</p>
      <p>Para usarlo también en <b>Stremio</b>: Addons → pega <span class="code">http://127.0.0.1:7000/manifest.json</span> → Instalar. Y el addon «Anime Kitsu» para el catálogo.</p></div>`));
    nav(true, async () => {
      if (Object.keys(pending).length) {
        toast("Guardando y reiniciando…");
        await api("/api/setup/save", pending).catch(() => {});
        pending = {};
        for (let i = 0; i < 40; i++) { await sleep(1000); try { if ((await fetch("/health")).ok) break; } catch (e) { /* reiniciando */ } }
        toast("Configuración guardada", { spin: false }); hideToast(3000);
      }
      step = 0; go("");
    }, "Guardar y empezar");
  }
}
let pending = {};
function alertField(msg) { toast(msg, { spin: false, err: true }); hideToast(5000); }
function keyField(name, label, service, saved, type = "password") {
  const f = el(`<div class="field"><label>${label}<small>${saved ? "✓ ya guardada (déjalo vacío para mantenerla)" : ""}</small></label><div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap"><input type="${type}" autocomplete="off" value="${esc(pending[name] || "")}"></div></div>`);
  const inp = $("input", f);
  inp.oninput = () => { if (inp.value.trim()) pending[name] = inp.value.trim(); else delete pending[name]; };
  if (service) {
    const b = el('<button class="btn ghost small"><span>Comprobar</span></button>');
    const msg = el('<span class="msg"></span>');
    b.onclick = async () => {
      if (!inp.value.trim()) return;
      msg.textContent = "…"; msg.className = "msg";
      const r = await api("/api/setup/test", { service, key: inp.value.trim() });
      msg.textContent = r.ok ? `✓ ${r.user || "OK"}${r.until ? " · premium hasta " + r.until : ""}` : `✗ ${r.error}`;
      msg.className = "msg " + (r.ok ? "ok" : "no");
    };
    $("div", f).append(b, msg);
  }
  return f;
}
async function watchJob(name, btn) {
  btn.disabled = true;
  for (;;) {
    const s = await api("/api/setup/status");
    const j = (s.jobs || {})[name];
    if (!j) { await sleep(1000); continue; }
    toast(j.step, { spin: j.state === "running", err: j.state === "error", pct: j.state === "running" ? j.pct : null });
    if (j.state !== "running") { hideToast(6000); setupView(); return; }
    await sleep(1500);
  }
}

/* ---------- IA: encendida mientras la app está abierta ---------- */
const AI_TXT = { off: "IA apagada", starting: "IA arrancando", loading: "IA cargando", ready: "IA lista", error: "IA con error" };
function setAI(ai) {
  if (!ai || ai.error) return;
  const b = $("#ai");
  b.className = "ai " + (ai.available ? ai.state : "off");
  const slow = ai.state === "ready" && ai.gpu_pct != null && ai.gpu_pct < 90;
  $("span", b).textContent = ai.available ? (slow ? "IA lista (lenta)" : AI_TXT[ai.state] || "IA") : "Sin IA local";
  b.title = ai.available ? `Modelo ${ai.model}${ai.gpu_pct != null ? ` · ${ai.gpu_pct}% en la gráfica` : ""}${slow ? " · no cabe entero en la gráfica: traduce más lento" : ""}` : "Traductor con IA en este PC";
}
api("/api/ai/open", {}).then(setAI);
setInterval(() => api("/api/ai/ping", {}).then(setAI), 4000);
addEventListener("pagehide", () => navigator.sendBeacon("/api/ai/close", JSON.stringify({ token: TOKEN })));

/* ---------- interruptor «Esperar subs ES» (arriba, junto a la IA) ---------- */
function paintWait() { $("#waitSw").classList.toggle("on", PREFS.wait_subs !== false); }
$("#waitSw").onclick = async () => {
  PREFS = (await api("/api/settings", { wait_subs: PREFS.wait_subs === false })).settings;
  paintWait();
  toast(PREFS.wait_subs ? "MPV esperará a los subtítulos en español" : "MPV arrancará sin esperar a los subtítulos", { spin: false });
  hideToast(2500);
  if (location.hash === "#settings") settingsView();
};

/* ---------- arranque ---------- */
(async () => {
  try { PREFS = (await api("/api/settings")).settings || {}; } catch (e) { /* sin opciones */ }
  paintWait();
  const s = await api("/api/setup/status").catch(() => ({ configured: true }));
  if (!s.configured && location.hash !== "#setup") { go("setup"); return; }
  rail();
  route();
  updateNotice();
})();
