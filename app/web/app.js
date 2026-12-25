"use strict";
const TOKEN = document.querySelector('meta[name="monfi-token"]').content;
/* En el iPad (puerto de casa) la misma app: sin MPV ni IA en este dispositivo; el vídeo va a VLC. */
const REMOTE = document.querySelector('meta[name="monfi-remote"]')?.content === "1";
if (REMOTE) document.documentElement.classList.add("remote");
const $ = (s, el = document) => el.querySelector(s);
const view = $("#view");
const PAGE = 100;
let PREFS = {};

const api = async (path, body) => {
  const opt = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Monfi-Token": TOKEN, "X-Monfi-Remote": "1" },
    body: JSON.stringify(body),
  };
  let r;
  try { r = await fetch(path, opt); } catch (e) { throw noAnswer(); }
  if (REMOTE && r.status === 401) { location.reload(); return {}; } // emparejamiento caducado
  try { return await r.json(); } catch (e) { throw noAnswer(); }
};
/* `net`: el servidor de este PC no contesta (se está reiniciando, se ha cerrado…). */
const noAnswer = () => Object.assign(new Error("MonfiAnime no contesta. Suele volver solo en unos segundos."), { net: true });
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
/* Nombre que se enseña (inglés) y el japonés que va debajo. Al servidor se le manda siempre `title`. */
const nm = (a) => a?.title_en || a?.title || "";
const jp = (a) => (a?.title_en && a.title !== a.title_en ? a.title || "" : "");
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

/* El fondo de la columna izquierda mezcla lo que estás viendo (o, si no hay nada, lo pendiente). */
let railBgKey = null;
function railMix(posters) {
  posters = posters.filter(Boolean).slice(0, 8);
  const key = posters.join("|");
  if (key === railBgKey) return;
  railBgKey = key;
  const n = posters.length ? Math.max(6, posters.length + (posters.length % 2)) : 0;
  $("#railBg").replaceChildren(...Array.from({ length: n }, (_, i) => {
    const img = new Image();
    img.src = posters[(i + (i >> 1)) % posters.length]; img.alt = ""; // desplazado: no repite en columna
    return img;
  }));
}

/* ---------- lo que quieres ver: "Pendientes" (lo próximo) y "Algún día" (sin prisa) ---------- */
const MARK_ICON = '<svg viewBox="0 0 24 24"><path d="M6 3h12v18l-6-4.5L6 21z"/></svg>';
const LATER_ICON = '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8.6"/><path d="M12 7v5.4l3.6 2.2"/></svg>';
let WL = [];
const pendingOf = (a) => WL.find((x) => (a.id && x.id === a.id) || (a.anilist && x.anilist === a.anilist));
const inList = (a, later) => { const x = pendingOf(a); return !!x && !!x.later === later; };
const listed = (later) => WL.filter((x) => !!x.later === later);
async function loadPending() {
  WL = (await api("/api/watchlist").catch(() => ({}))).items || [];
  paintPending();
}
/* Apunta en una de las dos listas, lo cambia de una a otra o, si ya estaba en esa, lo quita. */
async function toggleList(a, later) {
  const had = pendingOf(a), off = inList(a, later);
  let id = had?.id || a.id;
  if (!id) {
    const k = await api(`/api/kitsu_for/${a.anilist}?title=` + encodeURIComponent(a.title)).catch(() => ({}));
    if (!k.kitsu_id) { toast(k.error || "No se ha podido apuntar", { spin: false, err: true }); hideToast(4000); return; }
    id = k.kitsu_id;
  }
  const r = await api("/api/watchlist", { kitsu_id: id, on: !off, later, title: a.title, poster: a.poster, anilist: a.anilist,
    year: a.year, format: a.format || KIND[a.subtype] || a.subtype }).catch(() => ({ error: "El servidor no responde" }));
  if (r.error) { toast(r.error, { spin: false, err: true }); hideToast(4000); return; }
  WL = r.items;
  toast(off ? (later ? "Quitado de Algún día" : "Quitado de Pendientes") : had ? (later ? "Pasa a Algún día" : "Pasa a Pendientes")
    : later ? "Guardado en Algún día" : "Apuntado en Pendientes", { spin: false });
  hideToast(1800);
  paintPending();
}
/* Todo lo que depende de las listas: marcadores de las tarjetas, columna, pestañas y ficha. */
function paintMarker(mk) {
  const on = inList(mk.anime, mk.later);
  mk.classList.toggle("on", on);
  mk.title = mk.later ? (on ? "Quitar de Algún día" : "Algún día: me interesa, sin prisa") : on ? "Quitar de Pendientes" : "Pendiente: lo quiero ver pronto";
}
function markers(a) {
  return [false, true].map((later) => {
    const mk = el(`<span class="mk ${later ? "later" : ""}">${later ? LATER_ICON : MARK_ICON}</span>`);
    mk.anime = a; mk.later = later;
    mk.onclick = (e) => { e.stopPropagation(); toggleList(a, later); };
    paintMarker(mk);
    return mk;
  });
}
function paintPending() {
  document.querySelectorAll(".mk").forEach(paintMarker);
  paintTabs();
  const next = listed(false), box = $("#railWl");
  box.innerHTML = `<h2>Pendientes${next.length ? "<button>Ver todos</button>" : ""}</h2>`;
  if (!next.length) box.append(el('<p class="hint">Apunta lo próximo que quieras ver con el marcador de cada carátula. Lo que te interese sin prisa, con el reloj.</p>'));
  else {
    $("button", box).onclick = () => go("pendientes");
    const g = el('<div class="wlgrid"></div>');
    for (const x of next.slice(0, 12)) {
      const b = el(`<button title="${esc(nm(x) + "\n" + pendingLine(x))}" aria-label="${esc(nm(x))}"><img src="${esc(x.poster)}" alt="" loading="lazy"></button>`);
      b.onclick = () => go("anime/" + x.id);
      g.append(b);
    }
    box.append(g);
  }
  paintMarkBtn();
}

/* ---------- Mi lista: todo lo tuyo en pestañas ---------- */
const TABS = [["viendo", "Viendo"], ["vistos", "Vistos"], ["pendientes", "Pendientes"], ["algundia", "Algún día"]];
let watching = [];
const tabCount = (k) => ({ viendo: watching.length, vistos: SEEN.k.size, pendientes: listed(false).length, algundia: listed(true).length })[k];
function listTabs(on) {
  try { localStorage.setItem("monfi.lista", on); } catch (e) { /* sin almacenamiento */ }
  const t = el('<div class="tabs" role="tablist" aria-label="Mi lista"></div>');
  for (const [k, name] of TABS) {
    const b = el(`<button role="tab" data-tab="${k}" aria-selected="${k === on}">${name}<i></i></button>`);
    b.onclick = () => { if (k !== on) go(k, { replace: true }); };
    t.append(b);
  }
  queueMicrotask(paintTabs);
  return t;
}
function paintTabs() { document.querySelectorAll(".tabs [data-tab]").forEach((b) => { $("i", b).textContent = tabCount(b.dataset.tab); }); }
function lastTab() { try { const t = localStorage.getItem("monfi.lista"); if (TABS.some(([k]) => k === t)) return t; } catch (e) { /* nada */ } return "vistos"; }
async function listView(tab) {
  const h = tab === "viendo" ? api("/api/history").catch(() => ({})) : null;
  await loadPending();
  view.innerHTML = "";
  const later = tab === "algundia";
  if (h) watching = (await h).items || [];
  const items = h ? watching : listed(later);
  const text = { viendo: "Lo que tienes a medias, por donde lo dejaste.", pendientes: "Lo próximo que vas a ver, lo que más ganas te da.", algundia: "Te interesa, pero sin prisa. Cuando te apetezca, pásalo a Pendientes con el marcador." }[tab];
  const empty = { viendo: "No tienes nada a medias.", pendientes: "Aún no hay nada. En cada carátula, el marcador lo apunta aquí.", algundia: "Aún no hay nada. En cada carátula, el reloj lo guarda aquí." }[tab];
  const sec = el(`<section class="section"><p class="hint lead">${text}</p><div class="grid"></div></section>`);
  for (const x of items) $(".grid", sec).append(card(x, h ? progressLine(x, x.ep == null && x.eps?.["0"]) : pendingLine(x)));
  if (!items.length) $(".grid", sec).replaceWith(el(`<div class="empty">${empty}</div>`));
  view.append(listTabs(tab), sec);
}

/* ---------- vistos: marca discreta en las carátulas ---------- */
let SEEN = { k: new Set(), a: new Set() }, seenKey = "";
const seenOf = (a) => (a.anilist && SEEN.a.has(a.anilist)) || (a.id && SEEN.k.has(String(a.id)));
async function loadSeen() {
  const items = (await api("/api/library/seen").catch(() => ({}))).items;
  if (!items) return;
  const key = items.map((x) => x.id + (x.anilist || "")).join();
  if (key === seenKey) return;
  seenKey = key;
  SEEN = { k: new Set(items.map((x) => x.id)), a: new Set(items.map((x) => x.anilist).filter(Boolean)) };
  document.querySelectorAll(".card, .sgi").forEach(paintSeen);
  paintTabs();
}
function paintSeen(c) { if (c.anime) c.classList.toggle("seen", !!seenOf(c.anime)); }
const SEEN_TAG = '<span class="seentag"><svg viewBox="0 0 24 24"><path d="M9.5 17.6 4 12.1l1.8-1.8 3.7 3.7 8.7-8.7L20 7.1z"/></svg>Visto</span>';

/* ---------- tarjetas ---------- */
const KIND = { TV: "TV", movie: "Película", OVA: "OVA", ONA: "ONA", special: "Especial", music: "Música" };
function card(a, sub, onClick) {
  const c = $("#tplCard").content.firstElementChild.cloneNode(true);
  const img = $("img", c);
  if (a.poster) img.src = a.poster; else img.replaceWith(el('<div class="skel"></div>'));
  if (a.score) $(".poster", c).append(el(`<span class="score">★ ${(a.score / 10).toFixed(1)}</span>`));
  $(".poster", c).append(...markers(a), el(SEEN_TAG));
  c.anime = a;
  paintSeen(c);
  $(".ct", c).textContent = nm(a);
  $(".cs", c).textContent = sub || "";
  c.title = jp(a) ? `${nm(a)}\n${jp(a)}` : nm(a);
  c.onclick = onClick || (() => go("anime/" + a.id));
  return c;
}

/* Las secciones vienen de AniList; la ficha y los torrents usan Kitsu. */
async function openFromAniList(a) {
  toast("Abriendo " + nm(a) + "…");
  const r = await api(`/api/kitsu_for/${a.anilist}?title=` + encodeURIComponent(a.title));
  if (!r.kitsu_id) { toast(r.error || "No encuentro este anime", { spin: false, err: true }); hideToast(5000); return; }
  $("#toast").hidden = true;
  go("anime/" + r.kitsu_id);
}
const aniSub = (a) => [a.format, a.year, a.airing > 1 ? `en emisión · ep ${a.airing - 1}` : a.airing === 1 ? "próximamente" : a.episodes ? a.episodes + " eps" : ""]
  .filter(Boolean).join(" · ");

/* Pregunta con el estilo de la app. Devuelve true si se acepta; Esc o pulsar fuera = no. */
function ask({ title, text = "", name = "", poster = "", ok = "Aceptar" }) {
  const back = document.activeElement;
  const d = el(`<dialog class="ask" aria-label="${esc(title)}"><div class="abody">
    ${poster ? `<img src="${esc(poster)}" alt="">` : ""}<div><h3>${esc(title)}</h3>${name ? `<b>${esc(name)}</b>` : ""}<p>${esc(text)}</p></div></div>
    <div class="aacts"><button class="btn ghost small" value="no">Cancelar</button><button class="btn primary small" value="yes">${esc(ok)}</button></div></dialog>`);
  document.body.append(d);
  return new Promise((done) => {
    d.onclick = (e) => { if (e.target === d) d.close(); else if (e.target.closest("button")) d.close(e.target.closest("button").value); };
    d.onkeydown = (e) => e.stopPropagation(); // que Esc no salga también de la ficha
    d.onclose = () => { d.remove(); back?.focus?.(); done(d.returnValue === "yes"); };
    d.showModal();
  });
}

/* ---------- navegación ----------
   Cada pantalla es una entrada del historial (#, #search?…, #anime/ID): el botón Atrás (y
   Alt+← o el botón lateral del ratón) vuelve justo a donde estabas, con el scroll. */
let freshNav = false, rendering = false;
const scrolls = {};
function go(r, { replace = false } = {}) {
  const d = (history.state?.d || 0) + (replace ? 0 : 1);
  history[replace ? "replaceState" : "pushState"]({ d }, "", "#" + r);
  freshNav = !replace;
  route();
}
function goBack() { (history.state?.d || 0) > 0 ? history.back() : go("", { replace: true }); }
addEventListener("popstate", route);
addEventListener("scroll", () => { if (!rendering) scrolls[location.hash] = scrollY; }, { passive: true });
let routeSeq = 0;
async function route() {
  closeDrawer();
  closeReels();
  closeQuiz();
  const seq = ++routeSeq;
  const h = location.hash.slice(1);
  const fresh = freshNav; freshNav = false;
  $("#backBtn").hidden = !h;
  const zone = !h ? "home" : h === "parati" ? h : h.startsWith("reto") ? "reto" : h.startsWith("vistos") || h === "resumen" || ["lista", ...TABS.map((t) => t[0])].includes(h) ? "lista" : "";
  document.querySelectorAll("[data-nav]").forEach((b) => b.classList.toggle("on", b.dataset.nav === zone));
  document.documentElement.classList.toggle("wizard", h === "setup");
  rendering = true;
  // Entrando directo a una ficha también hace falta el collage del fondo.
  if (h && !$("#mosaic").childElementCount) api("/api/discover").then((d) => mosaic((d.sections || []).flatMap((s) => s.items.map((a) => a.poster)))).catch(() => {});
  let m;
  try {
    if (h === "settings") await settingsView();
    else if (h === "setup") await setupView();
    else if (h === "lista") { rendering = false; return go(lastTab(), { replace: true }); }
    else if (["viendo", "pendientes", "algundia"].includes(h)) await listView(h);
    else if (h === "vistos") await seenView();
    else if (h === "vistos/lista") await importView();
    else if (h === "vistos/temporadas") await seasonsView();
    else if (h === "parati") await reelsView(fresh);
    else if (h === "reto") await retoView();
    else if ((m = h.match(/^reto\/(\w+)$/))) await quizView(m[1]);
    else if (h === "resumen") await resumenView();
    else if ((m = h.match(/^anime\/(\d+)/))) await openAnime(m[1]);
    else if (h === "search" || h.startsWith("search?")) await searchView(new URLSearchParams(h.split("?")[1] || ""));
    else { $("#q").value = ""; await home(); }
  } catch (e) {
    // Nada de quedarse en "Cargando…": se dice y se puede volver a probar.
    tell(h, e);
    if (seq === routeSeq) { closeReels(); view.replaceChildren(failBox(e.net ? e.message : "Esta pantalla ha fallado. Vuelve a probar.", route)); }
  } finally {
    if (seq === routeSeq) {
      const y = fresh ? 0 : scrolls[location.hash] || 0;
      requestAnimationFrame(() => { scrollTo(0, y); rendering = false; });
    }
  }
}
document.addEventListener("click", (e) => {
  const g = e.target.closest("[data-go]");
  if (!g) return;
  e.preventDefault();
  const r = g.dataset.go;
  if (r === "back") return goBack();
  if (r === "home") { $("#q").value = ""; go("", { replace: !location.hash.slice(1) }); } else go(r);
});
$("#backBtn").onclick = goBack;
addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if (!$("#drawer").hidden) return closeDrawer();
    if (!["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement?.tagName) && location.hash.length > 1) goBack();
  }
});

/* ---------- columna izquierda: seguir viendo ---------- */
const clock = (s) => {
  s = Math.max(0, Math.round(s || 0));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${x}` : `${m}:${x}`;
};
function progressLine(p, movie) {
  if (movie) return p.resume ? `A medias · ${clock(p.resume.pos)} de ${clock(p.resume.dur)}` : p.eps?.["0"]?.done ? "Vista ✓" : "Película";
  if (p.complete) return `Completada ✓ · ${p.watched} eps`;
  const air = AIR[p.id];
  if (isNew(p)) return `Ep ${p.next} recién salido`;
  if (air?.next && p.watched && p.next === air.next.episode) return `Al día · ep ${p.next} ${whenAirs(air.next.airingAt)}`;
  const of = p.total ? ` de ${p.total}` : "";
  if (p.resume) return `Ep ${p.next} a medias · ${clock(p.resume.pos)}`;
  return p.watched ? `${p.watched}${of} vistos · sigue el ${p.next}` : `Empieza por el ep ${p.next}`;
}
/* Episodios nuevos: nada de avisos; un punto junto al anime y la línea de siempre lo dicen. */
let AIR = {}, airAt = 0;
async function loadAiring() {
  if (Date.now() - airAt < 15 * 60000) return;
  airAt = Date.now();
  const r = await api("/api/airing").catch(() => ({}));
  if (JSON.stringify(r.items || {}) === JSON.stringify(AIR)) return;
  AIR = r.items || {};
  rail();
}
/* Solo si te falta justo el último: si vas por detrás, no hay prisa que meter. */
const isNew = (p) => { const a = AIR[p.id]; return !!a && p.watched > 0 && !p.resume && p.next === a.aired && (a.status === "RELEASING" || a.recent); };
function whenAirs(ts) {
  const d = new Date(ts * 1000), day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate());
  const n = Math.round((day(d) - day(new Date())) / 86400000);
  if (n <= 0) return "hoy a las " + d.toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" });
  if (n === 1) return "mañana";
  return n < 7 ? "el " + d.toLocaleDateString("es-ES", { weekday: "long" }) : `el ${d.getDate()} ${MONTHS[d.getMonth()]}`;
}
function pendingLine(x) {
  const a = AIR[x.id];
  if (a?.status === "NOT_YET_RELEASED") return a.next ? "Se estrena " + whenAirs(a.next.airingAt) : ymd(a.start) ? "Se estrena: " + ymd(a.start) : "Anunciado";
  if (a?.status === "RELEASING" && a.aired) return `En emisión · va por el ep ${a.aired}`;
  return [x.format, x.year].filter(Boolean).join(" · ");
}
async function rail() {
  const box = $("#rail");
  const h = await api("/api/history").catch(() => ({}));
  loadAiring();
  loadSeen();
  loadPending(); // al empezar un anime sale solo de pendientes
  railMix((h.items || []).map((x) => x.poster));
  watching = h.items || [];
  box.innerHTML = "<h2>Seguir viendo</h2>";
  if (!h.items?.length) { box.append(el('<p class="hint">Lo que veas aparecerá aquí con el episodio y el minuto por el que vas.</p>')); return; }
  for (const it of h.items) {
    const movie = it.ep == null && it.eps?.["0"];
    const pct = it.resume?.dur ? Math.round(100 * it.resume.pos / it.resume.dur) : it.total ? Math.round(100 * it.watched / it.total) : 0;
    const row = el(`<div class="cw ${it.complete ? "complete" : ""} ${isNew(it) ? "new" : ""}" role="button" tabindex="0">
      ${it.poster ? `<img src="${esc(it.poster)}" alt="" loading="lazy">` : '<div class="ph"></div>'}
      <div><b title="${esc(jp(it))}">${esc(nm(it))}</b><span>${esc(progressLine(it, movie))}</span>
        <div class="mini ${it.resume ? "partial" : ""}"><i style="width:${pct}%"></i></div></div>
      <button class="x" title="Quitar de la lista (borra el progreso)" aria-label="Quitar ${esc(nm(it))} de seguir viendo">✕</button></div>`);
    row.onclick = () => go("anime/" + it.id);
    row.onkeydown = (e) => { if (e.key === "Enter") go("anime/" + it.id); };
    $(".x", row).onclick = async (e) => {
      e.stopPropagation();
      if (!await ask({ title: "¿Quitar de Seguir viendo?", name: nm(it), poster: it.poster, ok: "Quitar",
        text: it.watched ? `Se borra tu progreso (${it.watched} ${it.watched === 1 ? "episodio visto" : "episodios vistos"}).` : "Se borra por dónde ibas." })) return;
      row.style.opacity = ".3";
      await api("/api/history/remove", { kitsu_id: it.id });
      rail();
      if (current?.id === it.id && location.hash.startsWith("#anime/")) refreshProgress();
    };
    box.append(row);
  }
}

/* ---------- vistos: lo que has terminado, con tu nota ---------- */
const note = (n) => n == null ? "" : String(n).replace(".", ",");
function rateBox(id, score) {
  const b = el(`<label class="rate" title="Tu nota, de 0 a 10">★ <input type="text" inputmode="decimal" maxlength="4" placeholder="Tu nota" aria-label="Tu nota, de 0 a 10" value="${note(score)}"></label>`);
  const i = $("input", b);
  let last = i.value;
  const save = async () => {
    const v = i.value.trim().replace(",", ".");
    if (i.value.trim() === last) return;
    const r = await api("/api/library/rate", { kitsu_id: id, score: v === "" ? null : v }).catch(() => ({ error: "El servidor no responde" }));
    if (r.error) { toast(r.error, { spin: false, err: true }); hideToast(3000); i.value = last; return; }
    last = i.value = note(r.score);
    b.classList.toggle("has", r.score != null);
    b.dispatchEvent(new CustomEvent("rated", { detail: r.score }));
  };
  b.classList.toggle("has", score != null);
  b.onclick = (e) => e.stopPropagation();
  i.onkeydown = (e) => { e.stopPropagation(); if (e.key === "Enter") i.blur(); };
  i.onchange = i.onblur = save;
  return b;
}
let seenSort = "score", seenQ = "";
async function seenView() {
  const { items = [] } = await api("/api/library").catch(() => ({}));
  view.innerHTML = "";
  const rated = items.filter((x) => x.score != null), eps = items.reduce((n, x) => n + (x.watched || 1), 0);
  const sec = el(`<section class="section"><div class="h2row">${items.length ? `<span class="hint">${items.length} ${items.length === 1 ? "anime" : "animes"} · ${eps.toLocaleString("es-ES")} episodios${rated.length ? ` · nota media ${note((rated.reduce((n, x) => n + x.score, 0) / rated.length).toFixed(1))}` : ""}</span>` : ""}</div>
    <div class="actions seenacts"><button class="btn primary small" data-go="vistos/lista"><span>Pegar mi lista</span></button></div><div class="grid"></div></section>`);
  view.append(listTabs("vistos"), sec);
  const g = $(".grid", sec);
  if (!items.length) {
    g.replaceWith(el(`<div class="empty">Aquí irá lo que termines, con tu nota. ¿Ya has visto un montón? Pega tu lista y se apunta todo de golpe.</div>`));
    return;
  }
  const acts = $(".seenacts", sec);
  acts.prepend(el('<button class="btn primary small" data-go="resumen"><span>Mi resumen</span></button>'));
  acts.append(el('<button class="btn ghost small" data-go="vistos/temporadas" title="Marca de golpe las temporadas que también has visto"><span>¿Me falta alguna temporada?</span></button>'));
  const copy = el('<button class="btn ghost small" title="Una línea por anime, con tu nota"><span>Copiar mi lista</span></button>');
  copy.onclick = async () => {
    await navigator.clipboard.writeText(items.map((x) => x.title + (x.score != null ? " - " + x.score : "")).join("\n"));
    toast("Lista copiada", { spin: false }); hideToast(1800);
  };
  const tools = el(`<div class="seentools"><input type="search" placeholder="Buscar en vistos" aria-label="Buscar en vistos"><div class="seg"></div></div>`);
  acts.append(copy, tools);
  const paint = () => {
    $(".seg", tools).replaceChildren(...[["score", "Tu nota"], ["ts", "Recientes"], ["title", "A-Z"]].map(([k, t]) => {
      const b = el(`<button class="${k === seenSort ? "on" : ""}">${t}</button>`);
      b.onclick = () => { seenSort = k; paint(); };
      return b;
    }));
    const by = { score: (a, b) => (b.score ?? -1) - (a.score ?? -1) || b.ts - a.ts, ts: (a, b) => b.ts - a.ts, title: (a, b) => nm(a).localeCompare(nm(b)) }[seenSort];
    const q = seenQ.toLowerCase();
    g.replaceChildren(...items.filter((x) => `${nm(x)} ${x.title}`.toLowerCase().includes(q)).sort(by).map((x) => {
      const w = el('<div class="seenc"></div>');
      const c = card({ id: x.id, title: x.title, title_en: x.title_en, poster: x.poster }, x.watched ? `${x.watched} ${x.watched === 1 ? "episodio" : "episodios"}` : "Película");
      c.querySelectorAll(".mk").forEach((m) => m.remove());
      $(".seentag", c)?.remove();
      c.anime = null; c.classList.remove("seen"); // aquí ya se sabe
      const r = rateBox(x.id, x.score);
      r.addEventListener("rated", (e) => { x.score = e.detail; });
      w.append(c, r);
      return w;
    }));
  };
  const s = $("input", tools);
  s.value = seenQ;
  s.oninput = () => { seenQ = s.value.trim(); paint(); };
  s.onkeydown = (e) => e.stopPropagation();
  paint();
}

/* Pegar una lista: la app propone y tú confirmas; hasta entonces no se apunta nada. */
const AI_PROMPT = `Convierte mi lista de animes vistos a este formato, para pegarla en una app:
- Una línea por anime, nada más (sin números delante, sin comentarios ni títulos de sección).
- Título en romaji o en inglés, el oficial, y si tiene nota: " - " y la nota de 0 a 10 con punto decimal.
- Si puntúo una serie entera, pon solo la primera temporada.
Ejemplo:
Shigatsu wa Kimi no Uso - 9.4
Toradora! - 7.5
Horimiya
Mi lista es la que ya te he contado o la que pego a continuación:`;
let importText = "";
async function importView() {
  view.innerHTML = "";
  const sec = el(`<section class="section import"><h2>Pegar mi lista</h2>
    <p class="hint">Un anime por línea y, si quieres, tu nota detrás de un guion: <span class="code">Your Lie in April - 9.4</span>. Vale el título en japonés o en inglés. Antes de apuntar nada te enseño lo que he encontrado.</p>
    <textarea rows="12" spellcheck="false" placeholder="Shigatsu wa Kimi no Uso - 9.4&#10;Toradora - 7.5&#10;Horimiya"></textarea>
    <div class="actions"><button class="btn primary"><span>Buscar mis animes</span></button><button class="btn ghost small"><span>Copiar instrucciones para mi IA</span></button></div>
    <p class="hint">¿Tienes la lista en ChatGPT, Claude u otra IA, o en una nota desordenada? Copia las instrucciones, pégaselas y trae aquí lo que te devuelva.</p>
    <div class="found"></div></section>`);
  view.append(sec);
  const ta = $("textarea", sec), out = $(".found", sec), [find, ai] = sec.querySelectorAll(".actions button");
  ta.value = importText;
  ta.oninput = () => { importText = ta.value; };
  ta.onkeydown = (e) => e.stopPropagation();
  ai.onclick = async () => { await navigator.clipboard.writeText(AI_PROMPT); toast("Copiado: pégaselo a tu IA", { spin: false }); hideToast(2500); };
  find.onclick = async () => {
    if (!ta.value.trim()) { ta.focus(); return; }
    find.disabled = true;
    out.innerHTML = '<div class="empty"><div class="spin" style="margin:0 auto 10px"></div>Buscando cada anime…</div>';
    const r = await api("/api/library/match", { text: ta.value }).catch(() => ({ error: "El servidor no responde" }));
    find.disabled = false;
    if (r.error || !r.items?.length) { out.innerHTML = `<div class="empty">${esc(r.error || "No he entendido ninguna línea.")}</div>`; return; }
    paintFound(out, r.items, new Set(r.have));
    out.scrollIntoView({ behavior: "smooth", block: "start" });
  };
}
/* Una línea de la lista. Se puede cambiar a mano: elegir otra opción o buscarla con otro nombre. */
function foundRow(r, have, changed) {
  const info = (p) => [KIND[p.subtype] || p.subtype, p.year, p.total ? p.total + " eps" : ""].filter(Boolean).join(" · ");
  const row = el(`<div class="frow"><input type="checkbox" aria-label="Apuntar"><img alt="" loading="lazy"><div><b></b><small></small><button type="button" class="other"></button></div><em>${r.score != null ? "★ " + note(r.score) : ""}</em></div>`);
  const box = $("input", row), img = $("img", row), other = $(".other", row);
  let panel = null;
  const fill = () => {
    const p = r.options[r.pick];
    box.hidden = img.hidden = !p;
    box.checked = !!p && r.on;
    if (p) img.src = p.poster;
    $("b", row).textContent = p ? nm(p) : r.asked;
    $("small", row).textContent = p ? [`«${r.asked}»`, info(p), have.has(p.id) ? "ya lo tenías" : ""].filter(Boolean).join(" · ") : "Sin elegir";
    other.textContent = panel ? "Cerrar" : p ? "¿Es otro?" : "Buscarlo";
  };
  const close = () => { panel?.remove(); panel = null; row.classList.remove("open"); fill(); };
  const open = (focus) => {
    panel = el(`<div class="fpick"><form><input type="text" value="${esc(r.asked)}" aria-label="Buscar con otro nombre"><button>Buscar</button></form><div class="fopts"></div></div>`);
    const list = $(".fopts", panel), q = $("input", panel);
    const paint = (opts) => list.replaceChildren(...opts.map((p) => {
      const b = el(`<button type="button" class="${r.on && p.id === r.options[r.pick]?.id ? "on" : ""}"><img src="${esc(p.poster)}" alt="" loading="lazy"><span><b title="${esc(jp(p))}">${esc(nm(p))}</b><small>${esc(info(p))}</small></span></button>`);
      b.onclick = () => { r.options = opts; r.pick = opts.indexOf(p); r.on = true; close(); changed(); };
      return b;
    }));
    q.onkeydown = (e) => e.stopPropagation();
    $("form", panel).onsubmit = async (e) => {
      e.preventDefault();
      if (!q.value.trim()) return;
      list.innerHTML = "<p>Buscando…</p>";
      const x = await api("/api/library/match", { text: q.value.trim(), one: true }).catch(() => ({}));
      const opts = x.items?.[0]?.options || [];
      if (opts.length) paint(opts); else list.innerHTML = `<p>${esc(x.error || "Nada con ese nombre. Prueba con otro.")}</p>`;
    };
    if (r.level !== "none") paint(r.options);
    row.append(panel);
    row.classList.add("open");
    fill();
    if (focus) q.focus();
  };
  box.onchange = () => { r.on = box.checked; changed(); };
  other.onclick = () => (panel ? close() : open(true));
  row.onclick = (e) => { if (!e.target.closest("button,input,.fpick") && r.pick >= 0) { box.checked = !box.checked; box.onchange(); } };
  fill();
  if (r.level !== "sure") open(false);
  return row;
}
function paintFound(out, items, have) {
  const dup = new Set(), rows = [];
  for (const x of items) {
    const o = x.options[0];
    if (o && x.level !== "none" && dup.has(o.id)) continue; // la misma línea dos veces
    if (o && x.level !== "none") dup.add(o.id);
    rows.push({ ...x, pick: x.level === "none" ? -1 : 0, on: x.level === "sure" });
  }
  out.innerHTML = "";
  const group = (level, title, hint) => {
    const list = rows.filter((r) => r.level === level);
    if (!list.length) return;
    const s = el(`<div class="fgroup ${level}"><h3>${title} <small>${list.length}</small></h3><p class="hint">${hint}</p><div class="flist"></div></div>`);
    for (const r of list) $(".flist", s).append(foundRow(r, have, () => count()));
    out.append(s);
  };
  group("maybe", "Dudosos", "Pulsa el bueno. Si no sale, escribe el título de otra forma y búscalo.");
  group("none", "No encontrados", "Búscalos con otro nombre: en japonés (romaji) o en inglés.");
  group("sure", "Encontrados", "Desmarca lo que no sea, o pulsa «¿Es otro?» para cambiarlo.");
  const bar = el('<div class="importbar"><button class="btn primary"><span></span></button><span class="hint">Se apuntan con todos sus episodios vistos.</span></div>');
  const btn = $("button", bar);
  const chosen = () => rows.filter((r) => r.on && r.pick >= 0).map((r) => ({ ...r.options[r.pick], score: r.score }));
  const count = () => { const n = chosen().length; $("span", btn).textContent = `Apuntar ${n} ${n === 1 ? "anime" : "animes"}`; btn.disabled = !n; };
  count();
  btn.onclick = async () => {
    btn.disabled = true;
    const list = chosen();
    const r = await api("/api/library/import", { items: list }).catch(() => ({ error: "El servidor no responde" }));
    if (r.error) { toast(r.error, { spin: false, err: true }); hideToast(4000); btn.disabled = false; return; }
    importText = "";
    rail();
    askSeasons(out, list);
  };
  out.append(bar);
}
async function seasonsView() {
  view.innerHTML = "";
  const sec = el('<section class="section import"><h2>Temporadas que faltan</h2><div class="found"></div></section>');
  view.append(sec);
  const { items = [] } = await api("/api/library").catch(() => ({}));
  await askSeasons($(".found", sec), items, true);
}
/* "Kaguya-sama - 9" suele querer decir la serie entera: se ofrecen las demás temporadas. */
async function askSeasons(out, list, review = false) {
  const before = review ? list.length : 0;
  const done = () => { const n = list.length - before; toast(n ? `${n} ${n === 1 ? "anime apuntado" : "animes apuntados"}` : review ? "No falta ninguna" : "Listo", { spin: false }); hideToast(2500); go("vistos", { replace: true }); };
  out.innerHTML = `<div class="empty"><div class="spin" style="margin:0 auto 10px"></div>${review ? "" : "Apuntados. "}Miro si tienen más temporadas… Con listas largas puede tardar un minuto.</div>`;
  const r = await api("/api/library/seasons", { ids: list.map((x) => x.id) }).catch(() => ({}));
  const have = new Set(list.map((x) => x.id)), more = (r.items || []).filter((x) => !have.has(x.id));
  const pos = Object.fromEntries(list.map((x, i) => [x.id, i]));
  more.sort((a, b) => pos[a.of] - pos[b.of] || String(a.year).localeCompare(String(b.year)));
  if (!out.isConnected) return;
  if (!more.length) return done();
  const from = Object.fromEntries(list.map((x) => [x.id, x]));
  out.innerHTML = "";
  const s = el(`<div class="fgroup"><h3>¿Has visto también las continuaciones? <small>${more.length}</small></h3>
    <p class="hint">Marca las que hayas visto. Así «Para ti» no te las recomienda como si te faltaran.</p>
    <div class="actions"><button class="btn ghost small"><span>Marcar todas</span></button></div></div>`);
  const sagas = new Map();
  const boxes = more.map((x) => {
    const row = el(`<label class="frow"><input type="checkbox"><img src="${esc(x.poster)}" alt="" loading="lazy"><div><b title="${esc(jp(x))}">${esc(nm(x))}</b><small>${esc([KIND[x.subtype] || x.subtype, x.year, x.total ? x.total + " eps" : ""].filter(Boolean).join(" · "))}</small></div></label>`);
    const c = $("input", row);
    c.onchange = paint;
    (sagas.get(x.of) || sagas.set(x.of, []).get(x.of)).push([row, c]);
    return c;
  });
  for (const [of, rows] of sagas) {
    const g = el(`<div class="sgroup"><div class="sh"><b>${esc(nm(from[of]))}</b><button type="button">La he visto entera</button></div><div class="flist"></div></div>`);
    $(".flist", g).append(...rows.map((r) => r[0]));
    $("button", g).onclick = () => { const all = rows.every((r) => r[1].checked); rows.forEach((r) => { r[1].checked = !all; }); paint(); };
    s.append(g);
  }
  const bar = el('<div class="importbar"><button class="btn primary"><span></span></button></div>');
  function paint() { const n = boxes.filter((b) => b.checked).length; $("button span", bar).textContent = n ? `Apuntar ${n} más` : "No, ninguna"; }
  $(".actions button", s).onclick = () => { const all = boxes.every((b) => b.checked); boxes.forEach((b) => { b.checked = !all; }); paint(); };
  $("button", bar).onclick = async () => {
    const pick = more.filter((_, i) => boxes[i].checked).map((x) => ({ ...x, score: from[x.of]?.score ?? null }));
    if (pick.length) { await api("/api/library/import", { items: pick }).catch(() => {}); list = [...list, ...pick]; }
    done();
  };
  paint();
  out.append(s, bar);
}

/* ---------- para ti: reels de lo tuyo ---------- */
let reels = null, reelMuted = false, reelVol = 0.6;
try { reelMuted = localStorage.getItem("monfi.reels.muted") === "1"; reelVol = +(localStorage.getItem("monfi.reels.vol") ?? 0.6); } catch (e) { /* sin almacenamiento */ }
const keep = (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* nada */ } };
function closeReels() {
  if (!reels) return;
  reels.stop();
  reels.box.remove();
  document.documentElement.classList.remove("inreels");
  reels = null;
}
const SOUND = { on: '<svg viewBox="0 0 24 24"><path d="M4 9v6h4l5 4.5v-15L8 9zm11.5-1.6v9.2a5 5 0 0 0 0-9.2z"/></svg>', off: '<svg viewBox="0 0 24 24"><path d="M4 9v6h4l5 4.5v-15L8 9zm17.4.6L20 8.2l-2.4 2.4-2.4-2.4-1.4 1.4 2.4 2.4-2.4 2.4 1.4 1.4 2.4-2.4 2.4 2.4 1.4-1.4L19 12z"/></svg>' };
let feed = { data: [], i: 0 }; // al volver de una ficha sigues en el mismo reel
async function reelsView(fresh) {
  view.innerHTML = "";
  const box = el(`<div class="reels" tabindex="-1" aria-label="Para ti">
    <div class="rtop"><button class="rback" aria-label="Volver"><svg viewBox="0 0 24 24"><path d="M15.4 5.4 14 4l-8 8 8 8 1.4-1.4L8.8 12z"/></svg><b>Para ti</b></button>
      <div class="rsound"><button aria-label="Sonido"></button><input type="range" min="0" max="1" step="0.05" aria-label="Volumen"></div></div>
    <div class="rlist"><div class="reel wait"><div class="empty"><div class="spin" style="margin:0 auto 12px"></div>Preparando lo tuyo…</div></div></div>
    <div class="rnav"><button aria-label="Anterior"><svg viewBox="0 0 24 24"><path d="M12 8l7 7-1.6 1.6L12 11.2l-5.4 5.4L5 15z"/></svg></button><button aria-label="Siguiente"><svg viewBox="0 0 24 24"><path d="M12 16 5 9l1.6-1.6 5.4 5.4 5.4-5.4L19 9z"/></svg></button></div></div>`);
  document.body.append(box);
  document.documentElement.classList.add("inreels");
  const list = $(".rlist", box), items = [];
  let on = -1, busy = false, end = false;
  const me = reels = { box, stop: () => { io.disconnect(); items.forEach((r) => r.off()); } };
  const io = new IntersectionObserver((es) => {
    for (const e of es) if (e.isIntersecting) activate(items.findIndex((r) => r.node === e.target));
  }, { root: list, threshold: 0.6 });
  const activate = (i) => {
    if (i < 0 || i === on) return;
    items[on]?.off();
    on = i;
    feed.i = i;
    items[i].on();
    items[i + 1]?.pre?.();
    if (!items[i].told) { items[i].told = true; api("/api/foryou", { action: "shown", key: items[i].key }).catch(() => {}); }
    if (items.length - i < 5) more();
  };
  const step = (d) => items[Math.max(0, Math.min(items.length - 1, on + d))]?.node.scrollIntoView({ behavior: "smooth" });
  const more = async () => {
    if (busy || end) return;
    busy = true;
    const r = await api("/api/foryou?skip=" + encodeURIComponent(items.slice(-80).map((x) => x.key).join("|"))).catch(() => ({ error: "El servidor no responde" }));
    busy = false;
    if (reels !== me) return;
    $(".wait", list)?.remove();
    if (!r.items?.length) {
      end = true;
      if (items.length) return;
      const w = el(`<div class="reel wait"><div class="empty">${r.need ? `Esto se hace con lo que has visto, y de momento solo tengo ${r.have === 1 ? "un anime" : r.have + " animes"}. Con ${r.need} ya puedo empezar, y cuantos más, mejor.` : esc(r.error || "Ahora mismo no tengo nada que enseñarte.")}
        ${r.need ? '<div class="actions" style="justify-content:center;margin-top:20px"><button class="btn primary" data-go="vistos/lista"><span>Pegar mi lista</span></button></div>' : ""}</div></div>`);
      list.append(w);
      return;
    }
    add(r.items);
  };
  const add = (data) => {
    feed.data.push(...data);
    for (const x of data) {
      const v = makeReel(x, () => step(1));
      items.push(v); list.append(v.node); io.observe(v.node);
    }
  };
  // Sonido: un solo ajuste para todos.
  const sb = $(".rsound button", box), sv = $(".rsound input", box);
  me.sound = () => {
    sb.innerHTML = reelMuted ? SOUND.off : SOUND.on; sb.title = reelMuted ? "Activar sonido (M)" : "Silenciar (M)"; sv.value = reelMuted ? 0 : reelVol;
    items[on]?.vol?.();
  };
  const mute = (m) => { reelMuted = m; keep("monfi.reels.muted", m ? "1" : "0"); me.sound(); };
  sb.onclick = () => mute(!reelMuted);
  sv.oninput = () => { reelVol = +sv.value || reelVol; keep("monfi.reels.vol", reelVol); mute(+sv.value === 0); };
  $(".rback", box).onclick = goBack;
  const [up, down] = $(".rnav", box).children;
  up.onclick = () => step(-1); down.onclick = () => step(1);
  box.onkeydown = (e) => {
    const k = e.key;
    if (e.target.tagName === "INPUT") return;
    if (k === "ArrowDown" || k === "PageDown") step(1);
    else if (k === "ArrowUp" || k === "PageUp") step(-1);
    else if (k.toLowerCase() === "m") mute(!reelMuted);
    else if (k === " " && e.target.tagName !== "BUTTON") items[on]?.pause?.();
    else if (/^[1-4]$/.test(k)) items[on]?.answer?.(+k - 1);
    else return;
    e.preventDefault();
  };
  me.sound();
  box.focus();
  const old = fresh ? [] : feed.data.slice(feed.i, feed.i + 12);
  feed = { data: [], i: 0 };
  if (old.length) { $(".wait", list).remove(); add(old); } else await more();
}
const GENRE = { Action: "acción", Adventure: "aventura", Comedy: "comedia", Drama: "drama", Ecchi: "ecchi", Fantasy: "fantasía", Horror: "terror", "Mahou Shoujo": "chicas mágicas", Mecha: "mecha", Music: "música", Mystery: "misterio", Psychological: "psicológico", Romance: "romance", "Sci-Fi": "ciencia ficción", "Slice of Life": "recuentos de la vida", Sports: "deportes", Supernatural: "sobrenatural", Thriller: "thriller" };
function makeReel(x, next) {
  const a = x.anime, back = a?.poster || x.roles?.[0]?.image || "";
  const node = el(`<section class="reel ${x.kind}"><div class="rbg" style="background-image:url('${esc(back)}')"></div><div class="rstage"></div><div class="rinfo"></div><div class="racts"></div></section>`);
  const stage = $(".rstage", node), info = $(".rinfo", node), acts = $(".racts", node);
  const r = { node, key: x.key, on() {}, off() {} };
  const act = (icon, label, fn) => { const b = el(`<button><i>${icon}</i><span>${label}</span></button>`); b.onclick = () => fn(b); acts.append(b); return b; };
  const IC = { open: '<svg viewBox="0 0 24 24"><path d="M14 4h6v6h-2V7.4l-8.3 8.3-1.4-1.4L16.6 6H14zM5 6h6v2H7v9h9v-4h2v6H5z"/></svg>', no: '<svg viewBox="0 0 24 24"><path d="M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zm0 2c1.6 0 3 .5 4.2 1.4L6.4 16.2A7 7 0 0 1 12 5zm0 14c-1.6 0-3-.5-4.2-1.4l9.8-9.8A7 7 0 0 1 12 19z"/></svg>' };
  if (x.kind === "theme" || x.kind === "guess") {
    const guess = x.kind === "guess";
    const v = el(`<video playsinline loop preload="none"></video>`);
    stage.append(v);
    if (guess) stage.classList.add("blur");
    r.vol = () => { v.volume = reelVol; v.muted = reelMuted; };
    r.pre = () => { v.preload = "auto"; };
    r.on = () => {
      r.vol();
      v.dataset.play = "1";
      v.play().catch((e) => { if (e.name === "NotAllowedError") { v.muted = true; v.play().catch(() => {}); } });
    };
    r.off = () => { v.dataset.play = ""; v.pause(); };
    r.pause = () => (v.paused ? v.play().catch(() => {}) : v.pause());
    v.onclick = r.pause;
    v.dataset.play = "";
    sturdy(v, x.video, () => { stage.append(el('<div class="rfail">Este vídeo no carga ahora mismo.<br>Baja al siguiente.</div>')); });
    const song = `<h2>${esc(x.song || (x.type === "OP" ? "Opening" : "Ending"))}</h2>${x.artist ? `<p class="by">${esc(x.artist)}</p>` : ""}
      <p><b>${esc(nm(a))}</b>${jp(a) ? ` (${esc(jp(a))})` : ""} · ${x.type === "OP" ? "Opening" : "Ending"} ${esc(x.slug.replace(/\D+/g, ""))}${a.score != null ? ` · le pusiste un ${note(a.score)}` : ""}</p>`;
    const reveal = () => {
      info.innerHTML = song;
      act(IC.open, "Ver ficha", () => go("anime/" + a.id));
    };
    if (!guess) reveal();
    else {
      info.innerHTML = `<h2>¿De qué anime es este ${x.type === "OP" ? "opening" : "ending"}?</h2><div class="opts"></div>`;
      const right = x.right ?? x.options.indexOf(a.title); // sin `right`: servidor aún sin reiniciar
      const btns = x.options.map((o, i) => el(`<button><kbd>${i + 1}</kbd><span>${esc(o.text ?? o)}${o.sub ? `<small>${esc(o.sub)}</small>` : ""}</span></button>`));
      $(".opts", info).append(...btns);
      r.answer = (i) => {
        if (r.done) return;
        r.done = true;
        const ok = i === right;
        let streak = 0;
        try { streak = ok ? +(localStorage.getItem("monfi.reels.streak") || 0) + 1 : 0; } catch (e) { /* nada */ }
        keep("monfi.reels.streak", streak);
        btns.forEach((b, j) => { b.disabled = true; if (j === right) b.classList.add("ok"); else if (j === i) b.classList.add("bad"); });
        stage.classList.remove("blur");
        setTimeout(() => {
          reveal();
          info.prepend(el(`<p class="verdict ${ok ? "ok" : "bad"}">${ok ? (streak > 1 ? `¡Acertaste! Llevas ${streak} seguidos` : "¡Acertaste!") : "Esta vez no"}</p>`));
        }, 900);
      };
      btns.forEach((b, i) => { b.onclick = () => r.answer(i); });
    }
  } else if (x.kind === "voice") {
    const [first, ...rest] = x.roles;
    const pic = (q, i) => `<button class="role ${i ? "hid" : ""}" data-i="${i}"><img src="${esc(q.image)}" alt=""><b>${esc(q.character)}</b><span>${esc(nm(q.anime))}</span></button>`;
    stage.append(el(`<div class="roles">${pic(first, 0)}${rest.map((q, i) => pic(q, i + 1)).join("")}</div>`));
    info.innerHTML = `<h2>Esta voz te suena de más sitios</h2><p>¿Sabes a quién más le ha puesto voz quien hace de <b>${esc(first.character)}</b>? ${rest.length > 1 ? "Son todos de animes que has visto." : "Es de un anime que has visto."}</p>
      <div class="actions"><button class="btn primary small"><span>Descubrirlo</span></button></div>`;
    const cards = [...stage.querySelectorAll(".role")];
    const show = () => {
      cards.forEach((c, i) => setTimeout(() => c.classList.remove("hid"), i * 160));
      info.innerHTML = `<div class="who">${x.image ? `<img src="${esc(x.image)}" alt="">` : ""}<div><h2>${esc(x.name)}</h2><p>Le has oído en ${x.total} historias de las que has visto.</p></div></div>`;
      act(IC.open, "Sus papeles", () => openActor({ id: x.id, name: x.name, image: x.image }));
      r.pause = null;
    };
    $(".btn", info).onclick = show;
    r.pause = show;
    cards.forEach((c) => { c.onclick = () => c.classList.contains("hid") ? show() : go("anime/" + x.roles[+c.dataset.i].anime.id); });
  } else {
    const soon = a.status === "NOT_YET_RELEASED", airing = a.status === "RELEASING", w = x.why;
    let f = null;
    const poster = el(`<div class="rposter"><img src="${esc(a.poster)}" alt=""></div>`);
    stage.append(poster);
    const say = (func, args = "") => f?.contentWindow?.postMessage(JSON.stringify({ event: "command", func, args }), "https://www.youtube-nocookie.com");
    r.vol = () => { say(reelMuted ? "mute" : "unMute"); say("setVolume", [Math.round(reelVol * 100)]); };
    r.on = () => {
      if (!a.trailer) return;
      f = el(`<iframe class="yt" title="Tráiler" allow="autoplay; encrypted-media" referrerpolicy="strict-origin-when-cross-origin"
        src="https://www.youtube-nocookie.com/embed/${encodeURIComponent(a.trailer)}?autoplay=1&mute=${reelMuted ? 1 : 0}&playsinline=1&rel=0&loop=1&playlist=${encodeURIComponent(a.trailer)}&enablejsapi=1&origin=${encodeURIComponent(location.origin)}"></iframe>`);
      f.onload = () => { f?.contentWindow?.postMessage('{"event":"listening","id":1}', "*"); setTimeout(r.vol, 600); };
      stage.append(f);
      stage.classList.add("video");
    };
    r.off = () => { f?.remove(); f = null; stage.classList.remove("video"); };
    const tag = x.kind === "soon" ? (airing ? "Nueva temporada en emisión" : "Nueva temporada en camino") : x.kind === "sequel" ? (soon ? "Tiene continuación en camino" : airing ? "La continuación está en emisión" : "Te falta la continuación")
      : x.kind === "new" ? (soon ? "Próximamente" : "De esta temporada") : "Te puede gustar";
    const g = (x.genres || []).map((q) => GENRE[q] || q.toLowerCase());
    const why = x.kind === "soon" ? `Vuelve <b>${esc(nm(w))}</b>${w.score != null ? `, que tiene un ${note(w.score)} tuyo` : ", que ya has visto"}.` : x.kind === "sequel" ? `Sigue a <b>${esc(nm(w))}</b>${w.score != null ? `, que tiene un ${note(w.score)} tuyo` : ", que ya has visto"}.`
      : x.kind === "rec" ? `Porque ${w.score != null ? `le pusiste un ${note(w.score)} a` : "has visto"} <b>${esc(nm(w))}</b>.`
      : g.length ? `Es de ${esc(g.join(" y "))}, lo que más ves.` : "";
    const when = soon && ymd(a.start) ? "Se estrena: " + ymd(a.start) : a.next ? `Ep ${a.next.episode} ${whenAirs(a.next.airingAt)}` : "";
    info.innerHTML = `<p class="tag">${tag}</p><h2>${esc(nm(a))}</h2>${why ? `<p>${why}</p>` : ""}
      <p class="by">${esc([jp(a), a.format, a.year, a.episodes ? a.episodes + " eps" : "", a.score ? `★ ${(a.score / 10).toFixed(1)}` : "", when].filter(Boolean).join(" · "))}</p>`;
    const mk = act(MARK_ICON, "Pendiente", async () => { await toggleList(a, false); paint(); });
    const lt = act(LATER_ICON, "Algún día", async () => { await toggleList(a, true); paint(); });
    lt.classList.add("line");
    const paint = () => { mk.classList.toggle("on", inList(a, false)); lt.classList.toggle("on", inList(a, true)); };
    paint();
    act(IC.open, "Ver ficha", () => openFromAniList(a));
    act(IC.no, "No me interesa", async (b) => { b.disabled = true; await api("/api/foryou", { action: "hide", anilist: a.anilist }).catch(() => {}); toast("No volverá a salir", { spin: false }); hideToast(1600); next(); });
  }
  return r;
}

/* ---------- inicio ---------- */
/* Temporadas nuevas de lo que has visto: en emisión y anunciadas, con su fecha. */
let soonCache = null, soonFor = "";
async function soonRow() {
  if (!soonCache || soonFor !== seenKey) {
    const r = await api("/api/foryou/soon").catch(() => ({}));
    if (!r.items) return null;
    soonCache = r.items; soonFor = seenKey;
  }
  if (!soonCache.length) return null;
  const sec = el('<section class="section"><h2>Vuelven tus series</h2><div class="row"></div></section>');
  for (const a of soonCache) {
    const sub = a.status === "RELEASING" ? (a.next ? `Ep ${a.next.episode} ${whenAirs(a.next.airingAt)}` : "En emisión") : ymd(a.start) ? "Se estrena: " + ymd(a.start) : "Anunciada, sin fecha";
    $(".row", sec).append(card(a, sub, () => openFromAniList(a)));
  }
  return withArrows(sec);
}
let discoverCache = null, genre = null;
async function home() {
  const seq = routeSeq;
  view.innerHTML = '<div class="empty">Cargando…</div>';
  const d = discoverCache || await api("/api/discover").catch(() => ({ sections: [] }));
  if (seq !== routeSeq) return; // ya estás en otra pantalla
  if (d.sections?.length) discoverCache = d;
  view.innerHTML = "";
  const secs = d.sections || [];
  mosaic(secs.flatMap((s) => s.items.map((a) => a.poster)));
  if (!secs.length) return homeFallback();
  const main = secs.filter((s) => !s.key.startsWith("g_"));
  const genres = secs.filter((s) => s.key.startsWith("g_"));
  view.append(seasonTip(true));
  const slot = el("<div></div>");
  view.append(slot);
  soonRow().then((r) => { if (r) slot.replaceWith(r); }).catch(() => {});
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
    const all = el(`<div class="actions more"><button class="btn ghost small"><span>Ver todos los de ${esc(g.title)}</span></button></div>`);
    $("button", all).onclick = () => go("search?genre=" + ({ slice: "slice-of-life", scifi: "science-fiction" }[g.key.slice(2)] || g.key.slice(2)));
    $(".slot", gsec).replaceChildren(grid(g.items), all);
  };
  paint();
  view.append(gsec);
}
/* Flechas a los lados de una fila: solo aparece la del lado por el que queda algo. */
function withArrows(sec) {
  const r = $(".row", sec), wrap = el('<div class="rowwrap"></div>');
  r.before(wrap); wrap.append(r);
  const icon = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15.4 5.4 14 4l-8 8 8 8 1.4-1.4L8.8 12z"/></svg>';
  const btn = (cls, label, dir) => {
    const b = el(`<button class="arrow ${cls}" aria-label="${label}" title="${label}">${icon}</button>`);
    b.onclick = () => r.scrollBy({ left: dir * Math.max(168, Math.floor(r.clientWidth / 168 - 1) * 168), behavior: "smooth" });
    wrap.append(b);
    return b;
  };
  const prev = btn("prev", "Anteriores", -1), next = btn("next", "Ver más", 1);
  const paint = () => {
    prev.classList.toggle("off", r.scrollLeft < 8);
    next.classList.toggle("off", r.scrollLeft + r.clientWidth > r.scrollWidth - 8);
  };
  r.addEventListener("scroll", paint, { passive: true });
  new ResizeObserver(paint).observe(r);
  return sec;
}
function row(s) {
  const sec = el(`<section class="section"><h2>${esc(s.title)}</h2><div class="row"></div></section>`);
  for (const a of s.items) $(".row", sec).append(card(a, aniSub(a), () => openFromAniList(a)));
  return withArrows(sec);
}
function grid(items) {
  const g = el('<div class="grid"></div>');
  for (const a of items) g.append(card(a, aniSub(a), () => openFromAniList(a)));
  return g;
}
async function homeFallback() {
  const seq = routeSeq, t = await api("/api/search?q=");
  if (seq !== routeSeq) return;
  if (!t.results?.length) { view.replaceChildren(failBox(t.error || "No me llega nada de internet ahora mismo.", route)); return; }
  mosaic((t.results || []).map((a) => a.poster));
  const sec = el('<section class="section"><h2>Populares</h2><div class="grid"></div></section>');
  for (const a of t.results || []) $(".grid", sec).append(card(a, [a.year, a.subtype].filter(Boolean).join(" · ")));
  if (!t.results?.length) sec.append(el('<div class="empty">Ni AniList ni Kitsu responden ahora mismo. Revisa la conexión.</div>'));
  view.append(sec);
}

/* ---------- búsqueda y filtros ---------- */
const TIP_KEY = "monfi.tip.seasons";
function seasonTip(dismissable) {
  let hidden = false;
  try { hidden = dismissable && localStorage.getItem(TIP_KEY) === "1"; } catch (e) { /* sin almacenamiento */ }
  if (hidden) return document.createDocumentFragment();
  const tip = el(`<div class="tip"><b>i</b><div><strong>Cada temporada es una ficha aparte.</strong>
    «Frieren» y «Frieren 2nd Season» son dos fichas distintas, cada una con sus episodios desde el 1.
    Si buscas una temporada concreta, escríbela («2nd Season», «Season 2»…) o entra en la ficha y usa
    <em>Precuela</em> o <em>Secuela</em>, debajo de la sinopsis.</div>${dismissable ? '<button class="close" title="No volver a mostrar" aria-label="Cerrar">✕</button>' : ""}</div>`);
  if (dismissable) $(".close", tip).onclick = () => { try { localStorage.setItem(TIP_KEY, "1"); } catch (e) { /* nada */ } tip.remove(); };
  return tip;
}
const FILTERS = [
  ["type", "Tipo", [["", "Todo"], ["TV", "Serie"], ["movie", "Película"], ["ONA", "ONA"], ["OVA", "OVA"], ["special", "Especial"]]],
  ["status", "Estado", [["", "Cualquiera"], ["current", "En emisión"], ["finished", "Terminado"], ["upcoming", "Próximamente"]]],
  ["genre", "Género", [["", "Todos"], ["action", "Acción"], ["adventure", "Aventura"], ["comedy", "Comedia"], ["drama", "Drama"],
    ["fantasy", "Fantasía"], ["romance", "Romance"], ["science-fiction", "Ciencia ficción"], ["slice-of-life", "Recuentos de la vida"],
    ["sports", "Deportes"], ["mystery", "Misterio"], ["horror", "Terror"], ["psychological", "Psicológico"], ["isekai", "Isekai"],
    ["mecha", "Mecha"], ["music", "Música"], ["supernatural", "Sobrenatural"], ["thriller", "Thriller"]]],
  ["year", "Año", [["", "Cualquiera"], ...Array.from({ length: 40 }, (_, i) => { const y = String(new Date().getFullYear() + 1 - i); return [y, y]; })]],
  ["sort", "Orden", [["", "Relevancia"], ["popular", "Más populares"], ["rating", "Mejor valorados"], ["new", "Más nuevos"]]],
];
const searchRoute = (p) => { const s = new URLSearchParams([...p].filter(([, v]) => v)).toString(); return "search" + (s ? "?" + s : ""); };
let searchTimer, searchSeq = 0, searchMore = null;
const searchCache = new Map(); // lo ya cargado de cada búsqueda: al volver de una ficha sigues donde estabas
async function searchView(p) {
  const q = p.get("q") || "";
  if ($("#q").value.trim() !== q) $("#q").value = q;
  const seq = ++searchSeq;
  const any = q || FILTERS.some(([k]) => p.get(k));
  view.innerHTML = "";
  const bar = el('<div class="filters"></div>');
  for (const [key, label, opts] of FILTERS) {
    const sel = el(`<label><span>${label}</span><select>${opts.map(([v, txt]) => `<option value="${v}">${esc(txt)}</option>`).join("")}</select></label>`);
    $("select", sel).value = p.get(key) || "";
    $("select", sel).onchange = (e) => { p.set(key, e.target.value); go(searchRoute(p), { replace: true }); };
    bar.append(sel);
  }
  const clear = el('<button class="btn ghost small">Limpiar</button>');
  clear.onclick = () => { $("#q").value = ""; go("search", { replace: true }); };
  bar.append(clear);
  view.append(bar, seasonTip(false));
  const sec = el(`<section class="section"><h2>${q ? "Resultados" : any ? "Explorar" : "Lo más popular"}</h2><div class="grid"><div class="empty">Buscando…</div></div></section>`);
  view.append(sec);
  const qs = new URLSearchParams(p); if (!any) qs.set("sort", "popular");
  const key = qs.toString();
  const get = (offset) => { qs.set("offset", offset); return api("/api/search?" + qs).catch(() => ({ results: [], error: "El servidor no responde" })); };
  let st = searchCache.get(key);
  if (!st || Date.now() - st.at > 15 * 60000) {
    const r = await get(0);
    if (seq !== searchSeq) return;
    if (!r.results?.length) { $(".grid", sec).replaceWith(el(`<div class="empty">${esc(r.error || "Nada por aquí. Prueba con el título en romaji o en inglés, o quita algún filtro.")}</div>`)); return; }
    st = { at: Date.now(), items: r.results, next: r.next, total: r.total };
    if (searchCache.size > 20) searchCache.clear();
    searchCache.set(key, st);
  }
  const g = $(".grid", sec), foot = el('<div class="actions more"></div>');
  const add = (items) => { for (const a of items) g.append(card(a, [a.year, a.subtype, a.episodes ? a.episodes + " eps" : ""].filter(Boolean).join(" · "))); };
  g.innerHTML = "";
  add(st.items);
  if (st.total) $("h2", sec).append(el(`<small class="count">${st.total.toLocaleString("es-ES")} ${st.total === 1 ? "anime" : "animes"}</small>`));
  if (!st.next) return;
  sec.append(foot);
  // Al acercarte al final se carga la siguiente tanda; si falla, queda el botón.
  let busy = false;
  const load = async () => {
    if (busy || !st.next) return;
    busy = true;
    foot.innerHTML = '<span class="hint">Cargando más…</span>';
    const r = await get(st.next);
    busy = false;
    if (!foot.isConnected) return;
    if (r.error) {
      foot.innerHTML = '<button class="btn ghost small"><span>No ha cargado. Reintentar</span></button>';
      foot.firstChild.onclick = load;
      return;
    }
    const have = new Set(st.items.map((a) => a.id)), fresh = r.results.filter((a) => !have.has(a.id));
    st.items.push(...fresh); st.next = r.next;
    add(fresh);
    foot.innerHTML = "";
    if (!st.next) { searchMore.disconnect(); foot.remove(); return; }
    searchMore.unobserve(foot); searchMore.observe(foot); // si aún se ve el final, otra tanda
  };
  searchMore?.disconnect();
  searchMore = new IntersectionObserver((e) => { if (e.at(-1).isIntersecting) load(); }, { rootMargin: "900px 0px" });
  searchMore.observe(foot);
}
function searchFromBox(push) {
  const onSearch = location.hash.startsWith("#search");
  const p = new URLSearchParams(onSearch ? location.hash.split("?")[1] || "" : "");
  p.set("q", $("#q").value.trim());
  go(searchRoute(p), { replace: onSearch && !push });
}
$("#searchForm").onsubmit = (e) => { e.preventDefault(); clearTimeout(searchTimer); searchFromBox(false); };
$("#q").oninput = () => { clearTimeout(searchTimer); searchTimer = setTimeout(() => searchFromBox(false), 350); };
$("#filterBtn").onclick = () => searchFromBox(false);

/* ---------- ficha ---------- */
let current = null, page = 0;
const isMovieA = (a) => a.subtype === "movie";
async function openAnime(id) {
  const seq = routeSeq;
  view.innerHTML = '<div class="empty">Cargando…</div>';
  const a = await api("/api/anime/" + id);
  if (seq !== routeSeq) return; // le has dado a Atrás mientras cargaba
  if (a.error) { view.replaceChildren(failBox(a.error, route)); return; }
  current = a; marking = false;
  const next = a.progress?.next;
  page = next ? Math.floor((next - 1) / PAGE) : 0;
  const meta = [a.year, a.subtype && a.subtype.toUpperCase(), a.episodes ? a.episodes + " episodios" : a.aired ? a.aired + " emitidos" : "",
    a.rating ? "★ " + (a.rating / 10).toFixed(1) : ""].filter(Boolean);
  view.innerHTML = "";
  const hero = el(`<div class="hero">
    <div class="ban" style="background-image:url('${esc(a.banner || a.poster)}')"></div>
    <div class="in">
      <div class="poster">${a.poster ? `<img src="${esc(a.poster)}" alt="">` : ""}</div>
      <div>
        <h1>${esc(nm(a))}</h1>
        ${jp(a) ? `<div class="hint" style="margin:-4px 0 12px;font-size:16px">${esc(jp(a))}</div>` : ""}
        <div class="meta">${meta.map((m) => `<span>${esc(m)}</span>`).join("")}</div>
        <div class="prog" id="prog"></div>
        <div class="actions" id="actions"></div>
        <div class="syn clamp">${esc(a.synopsis || "Sin sinopsis.")}</div>
        <button class="more" hidden>Leer más</button>
      </div>
    </div></div>`);
  view.append(hero);
  const syn = $(".syn", hero), more = $(".more", hero);
  requestAnimationFrame(() => { more.hidden = syn.scrollHeight <= syn.clientHeight + 2; });
  more.onclick = () => { const open = syn.classList.toggle("clamp"); more.textContent = open ? "Leer más" : "Leer menos"; };
  view.append(sagaBox(null));
  view.append(el('<div id="extra"></div>'));
  paintProgress();
  loadExtra(a);
  // Si te quedas en la ficha, se va mirando qué torrents van del episodio que te toca.
  setTimeout(() => { if (current === a && location.hash.includes(a.id)) api("/api/warm", { kitsu_id: String(a.id), ep: next || 1 }).catch(() => {}); }, 2500);
}

/* ---------- ficha: precuela/secuela, información y voces (AniList) ---------- */
async function loadExtra(a) {
  const i = await api(`/api/info/${a.id}?` + new URLSearchParams({ title: a.title, year: a.year || "" })).catch(() => ({ error: "sin conexión" }));
  if (current !== a) return;
  if (i.error) { // sin AniList: al menos las temporadas que conoce Kitsu
    const r = await api("/api/relations/" + a.id).catch(() => ({}));
    if (current !== a) return;
    const items = r.items || [], by = (k) => items.filter((x) => x.role === k);
    $("#saga").replaceWith(sagaBox({ prequels: by("prequel"), sequels: by("sequel"), unsure: true }));
    paintRelated(items.filter((x) => !["prequel", "sequel"].includes(x.role)));
    return;
  }
  a.anilist = i.anilist;
  const saved = pendingOf(a);
  if (saved && !saved.anilist) { // apuntado sin saber su id de AniList: así se marca también en el inicio
    saved.anilist = i.anilist;
    api("/api/watchlist", { kitsu_id: a.id, on: true, anilist: i.anilist }).catch(() => {});
  }
  paintMarkBtn();
  $("#saga").replaceWith(sagaBox(i));
  const meta = $(".hero .meta");
  if (i.studios.length) meta.append(el(`<span>${esc(i.studios[0])}</span>`));
  if (i.next) meta.append(el(`<span class="air">Ep ${i.next.episode} ${esc(until(i.next.airingAt))}</span>`));
  if (i.sequels.length) meta.append(el('<span class="hi">Tiene continuación</span>'));
  paintFacts(i);
  if (i.cast.items.length) paintCast(i);
  paintRelated(i.others);
}
const openRel = (x) => x.id ? go("anime/" + x.id) : openFromAniList(x);
function sagaBox(i) {
  const box = el('<section class="saga" id="saga" aria-label="Precuela y secuela"></section>');
  const side = (cls, title, sub, items, none) => {
    const s = el(`<div class="sg ${cls} ${items?.length ? "has" : ""}"><h3>${title}${items?.length ? `<small>${sub}</small>` : ""}</h3></div>`);
    if (!items) s.append(el('<p>Comprobando…</p>'));
    else if (!items.length) s.append(el(`<p>${none}</p>`));
    for (const x of items || []) {
      const st = x.status === "NOT_YET_RELEASED" ? "soon" : x.status === "RELEASING" ? "airing" : "";
      const b = el(`<button class="sgi">${x.poster ? `<img src="${esc(x.poster)}" alt="">` : '<div class="skel"></div>'}
        <div><b title="${esc(jp(x))}">${esc(nm(x))}</b><span>${esc([x.format || KIND[x.subtype], x.year, x.episodes ? x.episodes + " eps" : ""].filter(Boolean).join(" · "))}</span>
        ${st ? `<span class="${st}"> · ${esc(x.status_txt)}</span>` : ""}</div></button>`);
      b.anime = x;
      $("div:not(.skel)", b).append(el(SEEN_TAG));
      paintSeen(b);
      b.onclick = () => openRel(x);
      s.append(b);
    }
    return s;
  };
  const u = i?.unsure;
  box.append(
    side("prev", "← Precuela", "va antes de este", i?.prequels, u ? "No consta ninguna." : "Ninguna: puedes empezar por aquí."),
    side("next", "Secuela →", "la historia sigue aquí", i?.sequels, u ? "No consta ninguna." : "Sin continuación anunciada por ahora."));
  return box;
}
function until(ts) {
  const h = (ts * 1000 - Date.now()) / 3600000;
  if (h <= 0) return "ya emitido";
  if (h < 1) return "en menos de 1 h";
  if (h < 24) return `en ${Math.floor(h)} h`;
  const d = Math.floor(h / 24);
  return d === 1 ? "en 1 día" : `en ${d} días`;
}
const MONTHS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];
const ymd = (d) => d?.year ? [d.day && d.month ? d.day : "", d.month ? MONTHS[d.month - 1] : "", d.year].filter(Boolean).join(" ") : "";
function paintFacts(i) {
  const start = ymd(i.start), end = ymd(i.end);
  const aired = !start ? "" : i.status === "NOT_YET_RELEASED" ? `Desde el ${start}` : end && end !== start ? `${start} – ${end}` : i.status === "RELEASING" ? `${start} – hoy` : start;
  const facts = [["Estudio", i.studios.join(", ")], ["Estado", i.status_txt], ["Formato", i.format], ["Temporada", i.season],
    ["Emisión", aired], ["Duración", i.duration ? i.duration + (i.format === "Película" ? " min" : " min por episodio") : ""], ["Basado en", i.source], ["Título original", i.native]];
  const sec = el(`<section class="section"><h2>Información</h2><dl class="facts">
    ${facts.filter(([, v]) => v).map(([k, v]) => `<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join("")}
    ${i.producers.length ? `<div class="wide"><dt>Producción</dt><dd>${esc(i.producers.join(", "))}</dd></div>` : ""}</dl></section>`);
  if (i.next && i.next.airingAt * 1000 > Date.now()) {
    const when = new Date(i.next.airingAt * 1000).toLocaleString("es-ES", { weekday: "long", day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" }).replace(",", "").replace(/, (?=\d)/, " a las ");
    $("h2", sec).after(el(`<div class="nextep"><b>El episodio ${i.next.episode} sale el ${esc(when)}</b><span>${esc(until(i.next.airingAt))}</span></div>`));
  }
  $("#extra").append(sec);
}
function paintCast(i) {
  const c = i.cast;
  const items = [...c.items];
  let more = c.more, pageN = 1, lang = "ja";
  const sec = el(`<section class="section"><div class="h2row"><h2>Personajes y voces</h2><div class="seg"></div>
    <span class="hint">Pulsa un actor para ver sus otros animes.</span></div><div class="cast"></div></section>`);
  const pic = (p) => p?.image ? `<img src="${esc(p.image)}" alt="" loading="lazy">` : '<div class="noimg"></div>';
  const btn = el('<button class="btn ghost small morebtn">Más personajes</button>');
  const paint = () => {
    $(".seg", sec).replaceChildren(...(items.some((x) => x.es) ? [["ja", "Japonés"], ["es", "Español"]] : []).map(([k, t]) => {
      const b = el(`<button class="${k === lang ? "on" : ""}">${t}</button>`);
      b.onclick = () => { lang = k; paint(); };
      return b;
    }));
    $(".cast", sec).replaceChildren(...items.map((x) => {
      const va = x[lang];
      const r = el(`<div class="cm"><div>${pic(x.character)}<div class="t"><b>${esc(x.character.name)}</b><small>${esc(x.role)}</small></div></div>
        ${va ? `<button class="va" title="Ver los animes de ${esc(va.name)}">${pic(va)}<div class="t"><b>${esc(va.name)}</b><small>${lang === "ja" ? "Japonés" : "Español"}</small></div></button>` : "<div></div>"}</div>`);
      if (va) $(".va", r).onclick = () => openActor(va);
      return r;
    }));
    btn.hidden = !more;
  };
  btn.onclick = async () => {
    btn.disabled = true;
    const r = await api(`/api/cast/${i.anilist}?page=${pageN + 1}`).catch(() => ({ error: "El servidor no responde" }));
    btn.disabled = false;
    if (r.error) { toast(r.error, { spin: false, err: true }); hideToast(4000); return; }
    pageN++; items.push(...r.items); more = r.more; paint();
  };
  paint();
  sec.append(btn);
  $("#extra").append(sec);
}
function paintRelated(items) {
  if (!items.length) return;
  const sec = el('<section class="section"><h2>Relacionados</h2><div class="row"></div></section>');
  for (const x of items) $(".row", sec).append(card(x, [x.label, x.year].filter(Boolean).join(" · "), () => openRel(x)));
  $("#extra").append(withArrows(sec));
}
/* Panel de un actor de voz: primero los papeles en animes que ya conoces. */
async function openActor(va) {
  const seq = ++drawerSeq, d = $("#drawer");
  const head = (s) => `<div class="vah">${s.image ? `<img src="${esc(s.image)}" alt="">` : ""}<div><h3>${esc(s.name)}</h3>
    ${s.native ? `<span>${esc(s.native)}</span>` : ""}${s.from ? `<span>${esc(s.from)}</span>` : ""}</div><button class="close" aria-label="Cerrar">✕</button></div>`;
  d.innerHTML = head(va) + '<div class="empty"><div class="spin" style="margin:0 auto"></div></div>';
  d.hidden = false; $("#scrim").hidden = false; d.scrollTop = 0;
  $(".close", d).onclick = closeDrawer;
  let pageN = 1;
  const s = await api(`/api/staff/${va.id}`).catch(() => ({ error: "El servidor no responde" }));
  if (seq !== drawerSeq) return;
  if (s.error) { $(".empty", d).textContent = s.error; return; }
  d.innerHTML = head(s) + '<div class="known" hidden><h2>En animes que conoces</h2><div class="roles"></div></div><div class="other"><h2>Otros papeles</h2><div class="roles"></div></div>';
  $(".close", d).onclick = closeDrawer;
  const add = (roles) => {
    for (const r of roles) {
      if (r.anilist === current?.anilist) continue; // el que estás mirando
      const b = el(`<button class="ro">${r.poster ? `<img src="${esc(r.poster)}" alt="" loading="lazy">` : '<div class="noimg"></div>'}
        <div><b title="${esc(jp(r))}">${esc(nm(r))}</b><span>${esc([r.character, r.role, r.year].filter(Boolean).join(" · "))}</span>
        ${r.mine ? `<em class="${r.mine === "seen" ? "" : "todo"}">${r.mine === "seen" ? "Lo has visto o empezado" : "En pendientes"}</em>` : ""}</div>
        ${r.character_image ? `<img src="${esc(r.character_image)}" alt="" loading="lazy">` : '<div class="noimg"></div>'}</button>`);
      b.onclick = () => openFromAniList(r);
      $((r.mine ? ".known" : ".other") + " .roles", d).append(b);
      if (r.mine) $(".known", d).hidden = false;
    }
  };
  add(s.roles);
  if (!s.roles.length) $(".other .roles", d).append(el('<p class="hint">AniList no tiene más papeles suyos.</p>'));
  const btn = el('<button class="btn ghost small">Más papeles</button>');
  btn.hidden = !s.more;
  btn.onclick = async () => {
    btn.disabled = true;
    const r = await api(`/api/staff/${va.id}?page=${pageN + 1}`).catch(() => ({ error: "El servidor no responde" }));
    if (seq !== drawerSeq) return;
    btn.disabled = false;
    if (r.error) { toast(r.error, { spin: false, err: true }); hideToast(4000); return; }
    pageN++; add(r.roles); btn.hidden = !r.more;
  };
  d.append(btn);
}
function paintMarkBtn() {
  if (!current) return;
  for (const [id, later, off, on] of [["#markBtn", false, "Pendiente", "En pendientes"], ["#laterBtn", true, "Algún día", "En algún día"]]) {
    const b = $(id);
    if (!b) continue;
    const is = inList(current, later);
    b.classList.toggle("on", is);
    $("span", b).textContent = is ? on : off;
    b.title = is ? "Quitar de la lista" : later ? "Me interesa, pero sin prisa" : "Lo quiero ver pronto";
  }
}

/* Progreso de la ficha: resumen, botones y estado de cada episodio. */
function paintProgress() {
  const a = current, p = a.progress || { eps: {}, watched: 0, next: 1 };
  const movie = isMovieA(a);
  const box = $("#prog"), act = $("#actions");
  if (!box) return;
  const total = a.episodes || a.aired || p.total || 0;
  const pct = total ? Math.min(100, Math.round(100 * p.watched / total)) : 0;
  let head, sub = "";
  if (movie) {
    const m = p.eps?.["0"];
    head = m?.done ? "Película vista ✓" : p.resume ? "Película a medias" : "Aún no la has visto";
    if (p.resume) sub = `Te quedaste en el ${clock(p.resume.pos)} de ${clock(p.resume.dur)}.`;
  } else if (p.complete) {
    head = "Serie completada ✓"; sub = `Has visto los ${p.watched} episodios.`;
  } else if (p.watched || p.resume) {
    head = `Llevas ${p.watched}${total ? " de " + total : ""} episodios`;
    sub = p.resume ? `El episodio ${p.next} está a medias: te quedaste en el ${clock(p.resume.pos)} de ${clock(p.resume.dur)}.` : `Te toca el episodio ${p.next}.`;
  } else {
    head = "Aún no has visto nada de esto";
  }
  box.className = "prog" + (p.complete || p.eps?.["0"]?.done ? " done" : p.watched || p.resume ? " going" : "");
  box.innerHTML = `<div class="ph"><b>${esc(head)}</b>${sub ? `<span>${esc(sub)}</span>` : ""}</div>
    ${!movie && total ? `<div class="pbar"><i style="width:${pct}%"></i></div>` : ""}
    ${movie ? "" : `<div class="adjust"><span>¿La empezaste en otra web?</span>
      <label>Voy por el episodio <input type="number" min="0" ${total ? `max="${total}"` : ""} value="${p.watched || ""}" placeholder="nº"></label>
      <button class="btn ghost small" data-a="upto">Guardar</button>
      ${p.watched || p.resume ? '<button class="link" data-a="reset">Reiniciar progreso</button>' : ""}</div>`}`;
  if (p.watched || p.eps?.["0"]?.done) {
    const r = rateBox(a.id, p.score);
    r.addEventListener("rated", (e) => { p.score = e.detail; });
    $(".ph", box).append(r);
  }
  if (!movie) {
    $('[data-a="upto"]', box).onclick = () => {
      const n = +$("input", box).value;
      if (!(n >= 0)) return;
      n === 0 ? mark("reset") : mark("upto", n);
    };
    $("input", box).onkeydown = (e) => { if (e.key === "Enter") $('[data-a="upto"]', box).click(); };
    const reset = $('[data-a="reset"]', box);
    if (reset) reset.onclick = async () => {
      if (await ask({ title: "¿Empezar de cero?", name: nm(a), poster: a.poster, text: "Se borra todo lo que tienes marcado como visto.", ok: "Reiniciar" })) mark("reset");
    };
  }
  const ep = movie ? null : p.next;
  act.innerHTML = "";
  const main = el(`<button class="btn primary">${PLAY_ICON}<span></span></button>`);
  const label = $("span", main);
  if (p.resume) {
    label.textContent = movie ? `Continuar · ${clock(p.resume.pos)}` : `Continuar ep ${ep} · ${clock(p.resume.pos)}`;
    main.onclick = () => play(a.id, ep);
    act.append(main);
    const fromStart = el('<button class="btn ghost">Desde el principio</button>');
    fromStart.onclick = () => play(a.id, ep, null, true);
    act.append(fromStart);
  } else if (!movie && p.complete) {
    label.textContent = "Volver a ver el ep 1";
    main.onclick = () => play(a.id, 1, null, true);
    act.append(main);
  } else {
    label.textContent = movie ? "Ver película" : `Ver episodio ${ep}`;
    main.onclick = () => play(a.id, ep);
    act.append(main);
  }
  const pick = el('<button class="btn ghost">Elegir torrent</button>');
  pick.onclick = () => openEpisode(movie ? null : ep || 1);
  act.append(pick);
  const mb = el(`<button class="btn ghost mark" id="markBtn">${MARK_ICON}<span></span></button>`);
  mb.onclick = () => toggleList(a, false);
  const lb = el(`<button class="btn ghost mark line" id="laterBtn">${LATER_ICON}<span></span></button>`);
  lb.onclick = () => toggleList(a, true);
  act.append(mb, lb);
  paintMarkBtn();
  if (!movie) renderEpisodes();
}
/* De una en una: marcando varios seguidos, las respuestas no se pisan. */
let markQueue = Promise.resolve();
const mark = (action, ep) => (markQueue = markQueue.then(() => doMark(action, ep, current)).catch(() => {}));
let marking = false; // modo "Marcar vistos": pulsar un episodio lo marca en vez de abrirlo
async function doMark(action, ep, a) {
  const r = await api("/api/progress", { kitsu_id: a.id, action, ep, title: a.title, poster: a.poster, total: a.episodes || a.aired || null });
  if (r.error) { toast(r.error, { spin: false, err: true }); hideToast(4000); return; }
  if (current?.id !== a.id) return;
  a.progress = r.progress?.eps ? r.progress : { eps: {}, watched: 0, next: 1 };
  paintProgress();
  rail();
}
async function refreshProgress() {
  const a = current;
  if (!a || !location.hash.startsWith("#anime/" + a.id)) return;
  const r = await api(`/api/progress?kitsu_id=${a.id}&total=${a.episodes || a.aired || ""}`).catch(() => null);
  if (!r?.progress || current?.id !== a.id) return;
  if (JSON.stringify(r.progress) === JSON.stringify(a.progress)) return;
  a.progress = r.progress;
  paintProgress();
  rail();
}
const epState = (p, n) => {
  const v = p.eps?.[String(n)];
  if (v?.done) return "done";
  if (v && v.pos >= 30) return "partial";
  return "";
};

function renderEpisodes() {
  const a = current, p = a.progress || { eps: {} };
  const next = p.next;
  let box = $("#eps");
  if (!box) {
    box = el(`<section class="section" id="eps"><h2>Episodios</h2>
      <div class="eplegend"><span><i class="lg done">✓</i>Visto</span><span><i class="lg partial"></i>A medias</span><span><i class="lg next"></i>Te toca</span><span><i class="lg"></i>Sin ver</span>
      <button class="btn ghost small" id="markMode"></button></div>
      <div class="pages"></div><div class="eps"></div><div class="epnum"></div></section>`);
    $("#extra").before(box);
  }
  const mode = $("#markMode", box);
  mode.textContent = marking ? "Hecho" : "Marcar vistos";
  mode.title = marking ? "Volver a abrir los episodios al pulsarlos" : "Pulsa los episodios que ya has visto, uno a uno";
  mode.classList.toggle("on", marking);
  mode.onclick = () => { marking = !marking; renderEpisodes(); };
  box.classList.toggle("marking", marking);
  const total = a.episodes || a.aired || 0;
  const pages = $(".pages", box), gridEl = $(".eps", box), extra = $(".epnum", box);
  pages.innerHTML = ""; gridEl.innerHTML = ""; extra.innerHTML = "";
  if (total > PAGE) {
    for (let pg = 0; pg * PAGE < total; pg++) {
      const b = el(`<button class="${pg === page ? "on" : ""}">${pg * PAGE + 1}–${Math.min(total, (pg + 1) * PAGE)}</button>`);
      b.onclick = () => { page = pg; renderEpisodes(); };
      pages.append(b);
    }
  }
  const from = page * PAGE + 1, to = Math.min(total, (page + 1) * PAGE);
  for (let n = from; n <= to; n++) {
    const st = epState(p, n), v = p.eps?.[String(n)];
    const pct = st === "partial" && v.dur ? Math.round(100 * v.pos / v.dur) : 0;
    const tip = st === "done" ? "visto" : st === "partial" ? `a medias (${clock(v.pos)} de ${clock(v.dur)})` : n === next ? "te toca" : "sin ver";
    const b = el(`<button class="ep ${st} ${n === next ? "next" : ""}" title="Episodio ${n} · ${tip}">${n}${st === "partial" ? `<u style="width:${pct}%"></u>` : ""}<s title="${st === "done" ? "Marcar como no visto" : "Marcar como visto"}">✓</s></button>`);
    const toggle = () => { b.classList.toggle("done"); mark(st === "done" ? "unwatched" : "watched", n); };
    b.onclick = () => marking ? toggle() : openEpisode(n);
    $("s", b).onclick = (e) => { e.stopPropagation(); toggle(); };
    gridEl.append(b);
  }
  if (!total) gridEl.append(el('<div class="hint">Kitsu no dice cuántos episodios tiene: escribe el número abajo.</div>'));
  const inp = el('<label>Otro episodio: <input type="number" min="1" placeholder="nº"></label>');
  $("input", inp).onkeydown = (e) => { if (e.key === "Enter" && e.target.value) openEpisode(+e.target.value); };
  extra.append(inp);
}

/* ---------- panel del episodio: ver automático o elegir torrent ---------- */
const ES = { verified: ["ESPAÑOL ✓", "es"], title: ["ESPAÑOL", "es"] };
const ST = { cached: "Listo al instante", unknown: "Sin comprobar", checking: "Comprobando…", likely_blocked: "Probablemente bloqueado", not_cached: "No está en caché", unavailable: "No disponible", blocked: "Bloqueado por el debrid", dead: "Sin semillas" };
const OFF = ["blocked", "dead", "not_cached", "unavailable"];
let drawerSeq = 0;
function closeDrawer() { $("#drawer").hidden = true; $("#scrim").hidden = true; drawerSeq++; }
$("#scrim").onclick = closeDrawer;

async function openEpisode(ep) {
  const a = current, seq = ++drawerSeq;
  const d = $("#drawer");
  const label = ep ? "Episodio " + ep : "Película";
  const p = a.progress || { eps: {} }, v = p.eps?.[String(ep ?? 0)], st = epState(p, ep ?? 0);
  const stTxt = st === "done" ? "Visto ✓" : st === "partial" ? `A medias · ${clock(v.pos)} de ${clock(v.dur)}` : "Sin ver";
  d.innerHTML = `<div class="dh"><h3>${label}<small>${esc(nm(a))}</small></h3><button class="close" aria-label="Cerrar">✕</button></div>
    <div class="epstate ${st}"><b>${stTxt}</b><span class="marks"></span></div>
    <div class="actions" style="margin-top:14px" id="dActs"></div>
    <p class="hint">Normalmente basta con ese botón: elige solo el mejor torrent. Si no te convence el que sale, aquí tienes los demás.</p>
    <h2 style="margin-top:22px">Todos los torrents</h2><div class="list"><div class="empty"><div class="spin" style="margin:0 auto 10px"></div>Buscando y comprobando cuáles funcionan…</div></div>`;
  d.hidden = false; $("#scrim").hidden = false; d.scrollTop = 0;
  $(".close", d).onclick = closeDrawer;
  const acts = $("#dActs", d);
  if (st === "partial") {
    const c = el(`<button class="btn primary">${PLAY_ICON}<span>Continuar · ${clock(v.pos)}</span></button>`);
    c.onclick = () => { closeDrawer(); play(a.id, ep); };
    const s0 = el('<button class="btn ghost">Desde el principio</button>');
    s0.onclick = () => { closeDrawer(); play(a.id, ep, null, true); };
    acts.append(c, s0);
  } else {
    const c = el(`<button class="btn primary">${PLAY_ICON}<span>Ver ${ep ? "ep " + ep : ""}</span></button>`);
    c.onclick = () => { closeDrawer(); play(a.id, ep, null, st === "done"); };
    acts.append(c);
  }
  const marks = $(".marks", d);
  const mk = (txt, fn) => { const b = el(`<button class="link">${txt}</button>`); b.onclick = async () => { await fn(); openEpisode(ep); }; marks.append(b); };
  if (st === "done") mk("Marcar como no visto", () => mark("unwatched", ep ?? 0));
  else mk("Marcar como visto", () => mark("watched", ep ?? 0));
  if (ep && ep > 1) mk(`Vistos del 1 al ${ep}`, () => mark("upto", ep));
  const load = () => api(`/api/streams?kitsu_id=${a.id}` + (ep ? `&ep=${ep}` : "")).catch(() => ({ error: "El servidor no responde" }));
  let r = await load();
  if (seq !== drawerSeq) return;
  d.append(el('<div class="legend"></div>'));
  renderTorrents(d, a, ep, r, st);
  // Real-Debrid no dice de antemano qué funciona: mientras se comprueba, la lista se refresca sola.
  while (r.probing) {
    await sleep(5000);
    if (seq !== drawerSeq) return;
    r = await load();
    if (seq !== drawerSeq) return;
    renderTorrents(d, a, ep, r, st);
  }
}

// Subtítulos: lo comprobado manda; si no trae español pero sí inglés, la app lo traduce.
function langChip(s) {
  if (s.es === "verified" || s.es === "title") return ES[s.es];
  if (s.lang === "other") return ["OTRO IDIOMA", "bad"];
  if (s.lang === "multi") return ["MULTI-SUBS", ""];
  return PREFS.translator === "off" ? ["SUBS EN INGLÉS", ""] : ["INGLÉS → SE TRADUCE", ""];
}
const PARTS = [
  ["Listos para ver", (s) => s.status === "cached"],
  ["Por comprobar", (s) => ["unknown", "checking", "likely_blocked"].includes(s.status)],
  ["Hay que descargarlos", (s) => s.status === "not_cached"],
  ["No funcionan ahora", (s) => ["blocked", "dead", "unavailable"].includes(s.status)],
];
function torrentRow(s, a, ep, r, st) {
  const off = OFF.includes(s.status), [lang, cls] = langChip(s), auto = s.infohash === r.auto;
  const stTxt = (ST[s.status] || s.status) + (s.status === "cached" && s.provider === "tb" ? " · TorBox" : "");
  const it = el(`<div class="item ${auto ? "auto" : ""} ${off ? "off" : ""}">
    <span class="dot ${s.status}" title="${esc(stTxt)}"></span>
    <div><div class="iname">${esc(s.name)}</div><div class="imeta">
      ${s.status === "cached" && s.provider !== "tb" ? "" : `<span class="st ${s.status}">${esc(stTxt)}</span>`}
      ${s.res ? `<span class="chip ${s.res >= 2160 ? "k4" : "res"}">${s.res >= 2160 ? "4K" : s.res + "p"}</span>` : ""}<span class="chip ${cls}">${lang}</span>${s.audio_es ? '<span class="chip es">AUDIO ES</span>' : ""}
      <span>${esc(s.group)}</span>${s.source === "nekobt" ? '<span title="Encontrado en nekoBT">nekoBT</span>' : s.source === "torrentio" ? '<span title="Encontrado con Torrentio">Torrentio</span>' : ""}<span>${size(s.size)}</span><span>▲ ${s.seeders}</span>${s.pack ? "<span>Pack</span>" : ""}
      ${auto ? '<span class="tag-auto">★ automático</span>' : ""}</div></div>
    <button class="btn ghost small">${s.status === "not_cached" ? "Descargar" : off ? "Probar" : "Ver"}</button></div>`);
  $("button", it).onclick = () => { closeDrawer(); play(a.id, ep, s.infohash, st === "done"); };
  return it;
}
function renderTorrents(d, a, ep, r, st) {
  const list = $(".list", d), opened = $(".tparts details", list)?.open;
  const streams = r.streams || [], groups = PARTS.map(([, ok]) => streams.filter(ok));
  const [ready, left, , broken] = groups;
  list.innerHTML = "";
  if (!streams.length) {
    list.append(el(`<div class="empty">${esc(r.error || "No encuentro este episodio. Si acaba de salir, suele tardar unas horas.")}</div>`));
    return;
  }
  if (r.probing) {
    list.append(el(`<div class="probing"><div class="spin"></div><div><b>Comprobando cuáles funcionan en tu debrid…</b>
      <span>${ready.length ? `Ya ${ready.length === 1 ? "hay 1 listo" : `hay ${ready.length} listos`}.` : "Real-Debrid no lo dice de antemano: se prueban de uno en uno."} Quedan ${left.length} y la lista se actualiza sola.</span></div></div>`));
  } else if (!ready.length) {
    list.append(el(`<div class="probing"><div><b>Ninguno está listo todavía</b><span>Pulsa Ver y la app los vuelve a probar, o elige tú uno.</span></div></div>`));
  }
  const box = el('<div class="tparts"></div>');
  PARTS.forEach(([title], i) => {
    if (!groups[i].length || (i === 3 && PREFS.show_unplayable === false)) return;
    const rows = groups[i].map((s) => torrentRow(s, a, ep, r, st));
    const head = `${title} <small>${groups[i].length}</small>`;
    if (i < 3) box.append(el(`<h3 class="tpart">${head}</h3>`), ...rows);
    else {
      const more = el(`<details><summary class="tpart">${head}</summary></details>`);
      more.append(...rows);
      more.open = opened ?? false;
      box.append(more);
    }
  });
  list.append(box);
  $(".legend", d).textContent = broken.length && PREFS.show_unplayable === false ? `${broken.length} que no funcionan, ocultos (Opciones)` : "";
}

/* ---------- reproducir ---------- */
let polling = null;
function toast(text, { spin = true, err = false, pct = null, help = false } = {}) {
  const t = $("#toast");
  t.hidden = false; t.classList.toggle("err", err);
  $("#toastHelp").hidden = !err || !help || REMOTE;
  $("#toastSpin").className = "spin" + (spin ? "" : " done");
  $("#toastText").textContent = text;
  const bar = $("#toastBar");
  bar.hidden = pct === null; if (pct !== null) $("i", bar).style.width = pct + "%";
}
let hideTimer;
const hideToast = (ms) => { clearTimeout(hideTimer); hideTimer = setTimeout(() => ($("#toast").hidden = true), ms); };

async function play(kitsuId, ep, infohash, fromStart = false) {
  if (REMOTE) return remotePlay(kitsuId, ep, infohash, fromStart);
  clearTimeout(hideTimer);
  toast("Buscando el episodio…");
  clearInterval(polling);
  polling = setInterval(poll, 1200);
  const seq = ++playSeq;
  const r = await api("/api/play", { kitsu_id: kitsuId, ep, infohash, from_start: fromStart }).catch((e) => ({ error: e.message }));
  if (seq !== playSeq) return;  // has abierto otro mientras tanto
  if (!r.ok) { clearInterval(polling); toast(r.error || "No se pudo reproducir", { spin: false, err: true, help: true }); hideToast(20000); return; }
  resumedAt = r.start || null;
  rail();
  refreshProgress();
}
let resumedAt = null, playSeq = 0;
/* Al volver a la app (tras ver algo en MPV), el progreso se actualiza solo. */
addEventListener("focus", () => { rail(); refreshProgress(); });
setInterval(() => { if (document.visibilityState === "visible") refreshProgress(); }, 15000);
const SUBS = {
  embedded: ["subtítulos en español del vídeo", false],
  sync: ["sincronizando subtítulos en español…", true],
  translating: ["la IA está traduciendo los subtítulos…", true],
  translated: ["subtítulos en español (IA) listos", false],
  none: ["sin subtítulos en español para este vídeo", false],
};
async function poll() {
  const seq = playSeq, s = await api("/api/status").catch(() => null);
  if (!s || seq !== playSeq) return;
  setAI(s.ai);
  if (s.stage === "error") { clearInterval(polling); toast(s.text || "No se pudo reproducir", { spin: false, err: true, help: true }); hideToast(20000); return; }
  if (s.stage !== "playing") { toast(s.text || "Preparando…"); return; }
  const [txt, busy] = SUBS[s.subs] || ["abriendo en MPV…", true];
  toast(`▶ ${s.title}${resumedAt ? ` (desde el ${clock(resumedAt)})` : ""} — ${txt}`, { spin: busy, pct: s.subs === "translating" ? (s.progress ?? 0) : null });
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
let advOpen = false;
async function settingsView() {
  const r = await api("/api/settings");
  PREFS = r.settings;
  view.innerHTML = "";
  view.append(el('<button class="back" data-go="home">◀ Inicio</button>'));
  view.append(el('<h2>Opciones</h2>'));
  const p = el('<div class="panel"><h3>Cómo quieres verlo</h3><p>Así ya funciona bien: cámbialo solo si quieres otra cosa.</p></div>');
  const adv = el('<details class="adv"><summary>Más opciones</summary></details>');
  adv.open = advOpen;
  adv.ontoggle = () => { advOpen = adv.open; };
  const save = async (patch) => { PREFS = (await api("/api/settings", patch)).settings; paintWait(); settingsView(); };
  for (const [key, label, help, choices] of OPTS) {
    const f = el(`<div class="field"><label>${label}<small>${help}</small></label><div class="seg"></div></div>`);
    for (const [v, t] of choices) {
      const b = el(`<button class="${PREFS[key] === v ? "on" : ""}">${t}</button>`);
      b.onclick = () => save({ [key]: v });
      $(".seg", f).append(b);
    }
    (["max_res", "spanish"].includes(key) ? p : adv).append(f);
  }
  const sw = (key, label, help, box = p) => {
    const f = el(`<div class="field"><label>${label}<small>${help}</small></label><div><button class="switch ${PREFS[key] ? "on" : ""}" aria-label="${label}"></button></div></div>`);
    $(".switch", f).onclick = () => save({ [key]: !PREFS[key] });
    box.append(f);
  };
  sw("wait_subs", "Esperar los subtítulos en español", "MPV se abre en pausa y arranca solo cuando están (traducidos, sincronizados o los del vídeo). Espacio para ver ya.");
  if (!REMOTE) sw("auto_next", "Siguiente episodio automático", "Al acabar, MPV pasa solo al siguiente en la misma ventana. En los últimos segundos sale una tarjeta: Enter para verlo ya, Esc para quedarte. Mayús+N lo pone en cualquier momento.");
  sw("audio_es", "Audio en español primero", "Pone delante los torrents con doblaje en español (lo saben los de nekoBT) y MPV usa ese audio. Con doblaje no espera a los subtítulos.");
  sw("packs", "Permitir packs", "Temporadas completas (batch) en la elección automática.", adv);
  sw("show_unplayable", "Ver también lo no disponible", "En «Elegir torrent», enseñar lo bloqueado o que no está en caché.", adv);
  const size = el(`<div class="field"><label>Tamaño máximo por episodio<small>En GB. 0 = sin límite (los packs no cuentan).</small></label><div><input type="number" min="0" max="500" step="0.5" value="${PREFS.max_size_gb}"></div></div>`);
  $("input", size).onchange = (e) => save({ max_size_gb: +e.target.value || 0 });
  adv.append(size);
  p.append(adv);
  view.append(p);
  if (REMOTE) return;
  const bad = el('<div class="panel"><h3>¿Algo no funciona?</h3><p>Miro qué falla, te digo cómo arreglarlo y te preparo un informe para quien te ayude.</p><div class="actions" style="margin:0"><button class="btn primary small"><span>Algo falla</span></button><button class="btn ghost small"><span>Reiniciar MonfiAnime</span></button></div></div>');
  const [b1, b2] = bad.querySelectorAll(".btn");
  b1.onclick = openReport; b2.onclick = restartApp;
  view.append(bad);
  view.append(await remotePanel());
  view.append(await syncPanel());
  const ai = r.ai || {};
  view.append(el(`<div class="panel"><h3>Cuentas, IA y requisitos</h3>
    <p>Traductores disponibles: <b>${esc((r.translators || []).join(", ") || "ninguno")}</b>${ai.available ? ` · IA local: <b>${esc(ai.model)}</b>` : " · IA local no instalada"}.</p>
    <button class="btn primary small" data-go="setup"><span>Abrir el asistente de configuración</span></button></div>`));
  view.append(await updatePanel());
}
async function restartApp() {
  lock({ title: "Reiniciando", text: "Son unos segundos. No cierres la app." });
  await api("/api/restart", {}).catch(() => {});
  if (await serverBack()) location.reload();
  else lock({ title: "Algo no va bien", text: NO_ANSWER, buttons: [["Reintentar", () => location.reload()]] });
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
    if (j.state === "error") { unlock(); toast(j.step, { spin: false, err: true }); if (btn) btn.disabled = false; return; }
    if (j.state === "running") lock({ title: "Actualizando", text: "No cierres la app ni apagues el PC.", items: [{ id: "upd", label: "MonfiAnime", state: "running", step: j.step, pct: j.pct }] });
    if (!s || j.state === "done") {
      lock({ title: "Actualizado", text: "Reiniciando. Son unos segundos." });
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

/* ---------- pantalla de espera: tapa la app entera mientras se instala o se reinicia ---------- */
let lockEl = null;
function lock({ title, text = "", items = [], buttons = [] }) {
  if (!lockEl) {
    lockEl = el('<div class="lock" role="alertdialog" aria-modal="true" aria-live="polite"><div class="lbox"></div></div>');
    document.body.append(lockEl);
    document.querySelectorAll("header.top, .layout, #drawer, #scrim").forEach((x) => { x.inert = true; });
    document.activeElement?.blur?.();
  }
  const box = $(".lbox", lockEl), busy = items.some((x) => ["queued", "running"].includes(x.state)) || (!items.length && !buttons.length);
  // Se repinta solo lo que cambia: si no, la barra da saltos.
  const key = JSON.stringify([title, text, items.map((x) => [x.id, x.state]), buttons.map((b) => b[0])]);
  if (box.dataset.key !== key) {
    box.dataset.key = key;
    box.replaceChildren(el(`<img class="${busy ? "beat" : ""}" src="/app/logo.svg?v=4" alt="">`), el(`<h2>${esc(title)}</h2>`), el(`<p>${text}</p>`),
      ...items.map((x) => el(`<div class="job ${x.state}" data-id="${x.id}"><div class="jh"><b>${esc(x.label)}</b><strong></strong></div><div class="jbar"><i></i></div><span></span></div>`)));
    if (buttons.length) {
      const d = el('<div class="actions"></div>');
      buttons.forEach(([label, fn, ghost]) => { const b = el(`<button class="btn ${ghost ? "ghost" : "primary"}"><span>${esc(label)}</span></button>`); b.onclick = fn; d.append(b); });
      box.append(d);
    }
  }
  for (const x of items) {
    const j = $(`[data-id="${x.id}"]`, box);
    $("strong", j).textContent = x.state === "done" ? "✓" : x.state === "error" ? "✗" : x.state === "running" && x.pct ? x.pct + " %" : "";
    $("i", j).style.width = (x.state === "done" ? 100 : x.pct || 0) + "%";
    $("span", j).textContent = x.step;
  }
}
function unlock() {
  lockEl?.remove(); lockEl = null;
  document.querySelectorAll("header.top, .layout, #drawer, #scrim").forEach((x) => { x.inert = false; });
}
/* Espera a que el servidor vuelva tras un reinicio (primero tiene que haberse ido). */
async function serverBack() {
  await sleep(2500);
  for (let i = 0; i < 60; i++) {
    try { if ((await fetch("/health")).ok) return true; } catch (e) { /* reiniciando */ }
    await sleep(1000);
  }
  return false;
}
const NO_ANSWER = "MonfiAnime no contesta. Ciérralo, reinicia el PC y vuelve a abrirlo: seguirá por donde iba.";
/* Sigue la instalación hasta el final. Vale también si se cierra la app a medias y se vuelve a abrir. */
async function watchInstall() {
  let lost = 0;
  for (;;) {
    $("#toastHelp").onclick = openReport;
  const s = await api("/api/setup/status").catch(() => null);
    if (!s) {
      if (++lost > 60) { lock({ title: "Algo no va bien", text: NO_ANSWER, buttons: [["Reintentar", () => { unlock(); watchInstall(); }]] }); return; }
      await sleep(1500);
      continue;
    }
    lost = 0;
    const { items, active } = s.install || { items: [], active: false };
    if (active) {
      lock({ title: "Instalando", items, text: "No hace falta que toques nada. Puede tardar un buen rato, según tu internet.<br><b>No apagues el PC.</b> Puedes minimizar esta ventana y hacer otras cosas." });
      await sleep(1000);
      continue;
    }
    const bad = items.filter((x) => x.state === "error");
    const finish = () => { unlock(); step = 0; go("", { replace: true }); location.reload(); };
    if (!bad.length) lock({ title: "¡Todo listo!", text: "Ya puedes buscar un anime y darle a «Ver».", items, buttons: [["Empezar", finish]] });
    else {
      const again = async () => { await api("/api/setup/finish", Object.fromEntries(bad.map((x) => [x.id, true]))).catch(() => {}); lockEl.querySelector(".lbox").dataset.key = ""; await sleep(400); watchInstall(); };
      const mpv = bad.some((x) => x.id === "mpv");
      lock({ title: "Falta algo", items, buttons: [["Reintentar", again], mpv ? ["Ya tengo MPV", () => { unlock(); step = 0; pick.mpv = "own"; go("setup", { replace: true }); }, true] : ["Seguir sin eso", finish, true]],
        text: mpv ? "Sin reproductor no se pueden ver los episodios." : "Puedes usar la app sin el traductor: los subtítulos en español que ya existen funcionan igual." });
    }
    return;
  }
}

/* ---------- asistente de configuración ---------- */
let step = 0, pending = {};
const pick = { mpv: "", ai: null }; // lo elegido: mpv "install" | "own"; ai sí/no
const STEPS = ["Tu PC", "Tu cuenta", "Subtítulos", "Instalar"];
function alertField(msg) { toast(msg, { spin: false, err: true }); hideToast(6000); }
async function setupView() {
  const s = await api("/api/setup/status");
  if (s.install?.active) return watchInstall();
  if (!pick.mpv) pick.mpv = s.mpv ? "own" : "install";
  if (pick.ai === null) pick.ai = !!s.suggested_model;
  const needMpv = !s.mpv && pick.mpv === "install", needAi = pick.ai && !!s.suggested_model && !s.model_installed;
  view.innerHTML = "";
  const w = el(`<div class="wiz"><img class="wlogo" src="/app/logo.svg?v=4" alt=""><ol class="wsteps">${STEPS.map((t, i) => `<li class="${i === step ? "on" : i < step ? "done" : ""}"><i>${i < step ? "✓" : i + 1}</i>${t}</li>`).join("")}</ol><div class="wbody"></div></div>`);
  const p = $(".wbody", w);
  view.append(w);
  scrollTo(0, 0);
  const nav = (label, next) => {
    const d = el('<div class="wnav"></div>');
    if (step) { const b = el('<button class="btn ghost"><span>Atrás</span></button>'); b.onclick = () => { step--; setupView(); }; d.append(b); }
    else if (s.configured) { const b = el('<button class="btn ghost"><span>Salir</span></button>'); b.onclick = () => go("settings", { replace: true }); d.append(b); }
    const b = el(`<button class="btn primary"><span>${label}</span></button>`);
    b.onclick = async () => { b.disabled = true; try { if (await next() !== false) { step++; setupView(); } } finally { b.disabled = false; } };
    d.append(b);
    p.append(d);
  };
  const line = (state, title, detail) => el(`<div class="wline ${state}"><i>${{ ok: "✓", no: "✗", opt: "–", todo: "↓" }[state]}</i><div><b>${title}</b><span>${detail}</span></div></div>`);
  const g = s.gpu || {}, gpuName = g.name ? `${esc(g.name)}, ${Math.round(g.vram_mb / 1024)} GB` : "";

  if (step === 0) {
    p.append(el(`<div><h2>${s.configured ? "Configuración" : "Bienvenido a MonfiAnime"}</h2><p>${s.configured ? "Cambia lo que quieras; lo demás se queda como está." : "Son cuatro pasos y casi todo se instala solo. Lo único que tienes que traer es tu cuenta de Real-Debrid o TorBox."}</p></div>`));
    if (!s.ffmpeg) p.append(line("no", "Falta una pieza (ffmpeg)", "Cierra la app y vuelve a ejecutar «Instalar MonfiAnime.bat»: lo pone él."));
    p.append(el("<h3>Reproductor</h3>"));
    if (s.mpv && !pending.mpv_path) p.append(line("ok", "MPV ya está instalado", esc(s.mpv)));
    const opts = el('<div class="wopts"></div>');
    for (const [k, t, d] of [["install", "Instalar el reproductor", "Recomendado. Trae mejora de imagen para anime y los atajos de subtítulos."], ["own", s.mpv ? "Usar el que tengo" : "Ya tengo MPV", s.mpv ? "No se toca nada." : "Dime dónde está tu mpv.exe."]]) {
      if (s.mpv && k === "install") continue;
      const b = el(`<button class="wopt ${pick.mpv === k ? "on" : ""}" aria-pressed="${pick.mpv === k}"><b>${t}</b><span>${d}</span></button>`);
      b.onclick = () => { pick.mpv = k; setupView(); };
      opts.append(b);
    }
    if (!s.mpv) p.append(opts);
    if (pick.mpv === "own") {
      const f = el(`<label class="wfield"><b>Ruta de mpv.exe</b><input id="mpvPath" spellcheck="false" placeholder="${esc(s.mpv || "C:\\ruta\\a\\mpv.exe")}" value="${esc(pending.mpv_path || "")}"></label>`);
      if (s.mpv) { const d = el("<details class='wmore'><summary>Usar otro MPV</summary></details>"); d.append(f); p.append(d); } else p.append(f);
    }
    nav(s.configured ? "Siguiente" : "Empezar", () => {
      const v = $("#mpvPath")?.value.trim().replace(/^"|"$/g, "");
      delete pending.mpv_path;
      if (v) {
        if (!/mpv\.exe$/i.test(v)) { alertField("La ruta tiene que acabar en mpv.exe"); return false; }
        pending.mpv_path = v;
      } else if (pick.mpv === "own" && !s.mpv) { alertField("Pon la ruta de tu mpv.exe o elige instalarlo."); return false; }
    });
  } else if (step === 1) {
    p.append(el(`<div><h2>Tu cuenta</h2><p>Con una de las dos basta. De ahí salen los vídeos; la clave se guarda solo en este PC.</p></div>`));
    const rd = keyField("rd_token", "Real-Debrid", s.keys.rd_token, "Copia tu clave de", "real-debrid.com/apitoken", "https://real-debrid.com/apitoken");
    const tb = keyField("torbox_key", "TorBox", s.keys.torbox_key, "Copia tu «API key» de", "torbox.app/settings", "https://torbox.app/settings");
    p.append(rd, tb);
    if (s.keys.update_token) p.append(keyField("update_token", "Código de GitHub (actualizaciones)", true, "Se crea en", "github.com/settings/tokens", "https://github.com/settings/tokens/new?description=MonfiAnime&scopes=repo"));
    nav("Siguiente", async () => {
      if (!pending.rd_token && !pending.torbox_key && !s.keys.rd_token && !s.keys.torbox_key) { alertField("Pon la clave de Real-Debrid o la de TorBox."); return false; }
      const ok = await Promise.all([rd, tb].map((f, i) => testKey(f, ["rd", "torbox"][i], ["rd_token", "torbox_key"][i])));
      return ok.every(Boolean);
    });
  } else if (step === 2) {
    p.append(el(`<div><h2>Subtítulos en español</h2><p>Si el episodio ya los trae, se usan esos. Si no, los traduce una IA dentro de tu PC: gratis y sin límite.</p></div>`));
    if (s.model_installed) p.append(line("ok", "El traductor ya está instalado", gpuName));
    else if (s.suggested_model) {
      const b = el(`<button class="wopt tick ${pick.ai ? "on" : ""}" aria-pressed="${pick.ai}"><b>Instalar el traductor</b><span>Recomendado. Tu gráfica sirve (${gpuName}). Ocupa unos ${s.suggested_model.endsWith("12b") ? 13 : 9} GB y se descarga una sola vez.</span></button>`);
      b.onclick = () => { pick.ai = !pick.ai; setupView(); };
      p.append(b);
    } else p.append(line("opt", "Tu PC no puede con el traductor", `${gpuName ? `Tu gráfica (${gpuName}) se queda corta` : "Hace falta una gráfica NVIDIA de 6 GB o más"}. La app funciona igual: usa los subtítulos en español que ya existan. Si quieres traducción, está DeepL en los extras.`));
    const saved = s.keys.os_key || s.keys.deepl_key;
    const more = el(`<details class="wmore"><summary>Extras opcionales <em>${saved ? "Tienes alguno guardado" : "No hacen falta"}</em></summary><p>Puedes saltártelo sin problema y ponerlo otro día desde Opciones.</p></details>`);
    more.append(
      el('<h3>OpenSubtitles <em class="opt">Opcional</em></h3>'), el("<p>Busca subtítulos en español hechos por personas. Para anime encuentra pocos.</p>"),
      keyField("os_key", "API key", s.keys.os_key, "Gratis en", "opensubtitles.com/consumers", "https://www.opensubtitles.com/consumers"),
      keyField("os_user", "Usuario", s.keys.os_user, "", "", "", "text"), keyField("os_pass", "Contraseña", s.keys.os_pass),
      el('<h3>DeepL <em class="opt">Opcional</em></h3>'), el(`<p>Traductor por internet con un límite de texto. ${s.suggested_model ? "Con el de tu PC no lo necesitas." : "Es la alternativa si tu PC no puede con la IA."}</p>`),
      keyField("deepl_key", "Clave", s.keys.deepl_key, "Gratis en", "deepl.com/pro-api", "https://www.deepl.com/pro-api"));
    if (["os_key", "os_user", "os_pass", "deepl_key"].some((k) => pending[k])) more.open = true;
    p.append(more);
    nav("Siguiente", async () => !pending.deepl_key || testKey($('[data-key="deepl_key"]', p), "deepl", "deepl_key"));
  } else {
    const changed = Object.keys(pending).length;
    p.append(el(`<div><h2>${needMpv || needAi ? "Todo preparado" : "¡Ya está!"}</h2><p>${needMpv || needAi ? "Pulsa el botón y espera: se instala todo seguido y te avisa al acabar." : changed ? "Guardo los cambios y listo." : "No hay nada que instalar."}</p></div>`));
    p.append(line(s.mpv || pending.mpv_path ? "ok" : "todo", "Reproductor", s.mpv || pending.mpv_path ? "Listo" : "Se va a instalar. Windows te pedirá permiso: dile que sí."));
    p.append(line("ok", "Cuenta", [["rd_token", "Real-Debrid"], ["torbox_key", "TorBox"]].filter(([k]) => pending[k] || s.keys[k]).map((x) => x[1]).join(" y ")));
    p.append(line(s.model_installed ? "ok" : needAi ? "todo" : "opt", "Traductor", s.model_installed ? "Listo" : needAi ? "Se va a descargar. Es lo que más tarda: de unos minutos a una hora, según tu internet." : "No se instala. Puedes hacerlo otro día desde Opciones."));
    if (needAi && s.free_gb < 16) p.append(line("no", "Queda poco espacio", `Hay ${s.free_gb} GB libres y conviene tener 16. Libera algo antes de seguir.`));
    nav(needMpv || needAi ? "Instalar todo" : changed ? "Guardar" : "Terminar", async () => {
      if (!needMpv && !needAi && !changed) { step = 0; go("", { replace: true }); return false; }
      lock({ title: needMpv || needAi ? "Preparando la instalación" : "Guardando", text: "Un momento, no cierres la app." });
      const r = await api("/api/setup/finish", { ...pending, mpv: needMpv, ai: needAi }).catch(() => ({ error: "El servidor no responde" }));
      if (!r.ok) { unlock(); alertField(r.error || "No se ha podido guardar"); return false; }
      pending = {};
      if (r.restarting && !await serverBack()) { lock({ title: "Algo no va bien", text: NO_ANSWER, buttons: [["Reintentar", () => location.reload()]] }); return false; }
      await sleep(800);
      watchInstall();
      return false;
    });
  }
}
function keyField(name, label, saved, hint = "", linkText = "", link = "", type = "password") {
  // Guardada: puntitos y un ✓; déjala así para mantenerla o escribe otra para cambiarla.
  const f = el(`<label class="wfield" data-key="${name}"><b>${label}${saved ? '<em class="saved">✓ Guardada</em>' : ""}</b>${link ? `<small>${hint} <a href="${link}" target="_blank">${linkText}</a></small>` : ""}
    <input type="${type}" autocomplete="off" spellcheck="false" placeholder="${saved ? (type === "password" ? "••••••••••••••••" : "(guardado)") : ""}" value="${esc(pending[name] || "")}"><span class="msg"></span></label>`);
  const inp = $("input", f);
  if (saved) inp.classList.add("is-saved");
  inp.oninput = () => { $(".msg", f).textContent = ""; if (inp.value.trim()) pending[name] = inp.value.trim(); else delete pending[name]; };
  return f;
}
/* Comprueba una clave recién escrita antes de seguir: mejor aquí que un error al ver algo. */
async function testKey(f, service, name) {
  if (!pending[name]) return true;
  const msg = $(".msg", f);
  msg.className = "msg"; msg.textContent = "Comprobando…";
  const r = await api("/api/setup/test", { service, key: pending[name] }).catch(() => ({ error: "No se pudo comprobar" }));
  const net = !r.ok && /^No se pudo comprobar/.test(r.error || "");
  msg.textContent = r.ok ? `✓ Funciona${r.until ? " · premium hasta el " + r.until.split("-").reverse().join("/") : ""}` : net ? "No la he podido comprobar ahora (¿internet?). Sigo igualmente." : `✗ ${r.error}. Revísala y vuelve a copiarla entera.`;
  msg.className = "msg " + (r.ok ? "ok" : net ? "" : "no");
  if (r.ok || net) await sleep(700);
  return !!r.ok || net;
}

/* ---------- IA: encendida mientras la app está abierta ---------- */
const AI_TXT = { off: "IA apagada", starting: "IA arrancando", loading: "IA cargando", ready: "IA lista", missing: "IA a medias", error: "IA con error" };
let aiNow = {};
function setAI(ai) {
  if (!ai || ai.error) return;
  const b = $("#ai");
  aiNow = ai;
  b.className = "ai " + (ai.available ? ai.state : "off");
  if (ai.state === "installing") { $("span", b).textContent = `Instalando IA ${ai.pct || 0}%`; b.title = ai.why; return; }
  const slow = ai.state === "ready" && ai.gpu_pct != null && ai.gpu_pct < 90;
  $("span", b).textContent = ai.available ? (slow ? "IA lista (lenta)" : AI_TXT[ai.state] || "IA") : "Sin IA local";
  b.title = ai.state === "missing" ? "La descarga no llegó a terminar. Pulsa para seguir." : ai.state === "error" ? `${ai.why || "No ha arrancado"}. Pulsa para volver a probar.` : ai.available ? `Modelo ${ai.model}${ai.gpu_pct != null ? ` · ${ai.gpu_pct}% en la gráfica` : ""}${slow ? " · no cabe entero en la gráfica: traduce más lento" : ""}` : "Traductor con IA en este PC";
}
/* Con un problema, la etiqueta es un botón: dice qué pasa y lo intenta otra vez. */
$("#ai").onclick = async () => {
  const { state, why } = aiNow;
  if (!["missing", "error", "installing"].includes(state)) return;
  if (state === "error") {
    toast(`La IA ha fallado: ${why || "no ha arrancado"}. Pruebo otra vez…`, { spin: false }); hideToast(7000);
    setAI(await api("/api/ai/open", {}).catch(() => null));
    return;
  }
  if (state === "missing") {
    const r = await api("/api/setup/finish", { ai: true }).catch(() => ({ error: "El servidor no responde" }));
    if (!r.ok) { toast(r.error, { spin: false, err: true }); hideToast(5000); return; }
  }
  await sleep(400);
  watchInstall();
};
if (!REMOTE) {
  api("/api/ai/open", {}).then(setAI).catch(() => {});
  // El mismo latido dice si el servidor sigue ahí: si se cae, se avisa y se vuelve solo.
  let lost = 0;
  setInterval(() => api("/api/ai/ping", {}).then((ai) => {
    if (lost >= 3) { $("#offline").hidden = true; if ($(".fail", view)) route(); }
    lost = 0; setAI(ai);
  }).catch(() => { if (++lost === 3 && !lockEl) $("#offline").hidden = false; }), 4000);
  addEventListener("pagehide", () => navigator.sendBeacon("/api/ai/close", JSON.stringify({ token: TOKEN })));
}

/* ---------- interruptor «Esperar subs ES» (arriba, junto a la IA) ---------- */
function paintWait() { $("#waitSw").classList.toggle("on", PREFS.wait_subs !== false); }
$("#waitSw").onclick = async () => {
  PREFS = (await api("/api/settings", { wait_subs: PREFS.wait_subs === false })).settings;
  paintWait();
  toast(PREFS.wait_subs ? "MPV esperará a los subtítulos en español" : "MPV arrancará sin esperar a los subtítulos", { spin: false });
  hideToast(2500);
  if (location.hash === "#settings") settingsView();
};


/* ---------- iPad: preparar en el PC y abrir en VLC ----------
   VLC no deja añadir subtítulos después, así que el PC los prepara antes (traducción
   incluida) y luego se abre VLC con vídeo y subtítulos. Al volver, se pregunta si lo acabaste. */
const sheet = $("#sheet"), sbox = $("#sbox");
function showSheet(html) { sbox.innerHTML = html; sheet.hidden = false; return sbox; }
function hideSheet() { sheet.hidden = true; sbox.innerHTML = ""; }
let rpoll = null, rid = 0, askOnReturn = null;
async function remotePlay(kitsuId, ep, infohash, fromStart) {
  clearInterval(rpoll);
  const r = await api("/api/rplay", { kitsu_id: kitsuId, ep, infohash, from_start: fromStart }).catch((e) => ({ error: e.message }));
  if (!r.ok) { toast(r.error || "No se pudo preparar", { spin: false, err: true }); hideToast(6000); return; }
  rid = r.id;
  const title = current?.id === kitsuId ? nm(current) : "";
  showSheet(`<h3>${esc(title)}${ep ? ` <small>Episodio ${ep}</small>` : ""}</h3>
    <div class="sstate"><div class="spin"></div><div><b id="sText">Buscando el episodio…</b><span id="sSub"></span>
    <div class="bar" id="sBar" hidden><i></i></div></div></div>
    <div class="sacts"><button class="btn ghost" id="sNow" hidden>Ver ya sin subtítulos</button><button class="btn ghost" id="sCancel">Cancelar</button></div>`);
  $("#sCancel").onclick = () => { clearInterval(rpoll); api("/api/rplay/skip", {}); hideSheet(); };
  $("#sNow").onclick = () => { api("/api/rplay/skip", {}); $("#sNow").hidden = true; };
  rpoll = setInterval(() => remotePoll(kitsuId, title), 1000);
}
async function remotePoll(kitsuId, title) {
  const s = await api("/api/rstatus").catch(() => null);
  if (!s || s.id !== rid || sheet.hidden) return;
  if (s.stage === "error") {
    clearInterval(rpoll);
    showSheet(`<h3>No se pudo preparar</h3><p>${esc(s.text)}</p><div class="sacts"><button class="btn primary" id="sOk">Vale</button></div>`);
    $("#sOk").onclick = hideSheet;
    return;
  }
  if (s.stage !== "ready") {
    $("#sText").textContent = s.text || "Preparando…";
    $("#sSub").textContent = s.release || "";
    $("#sNow").hidden = s.stage !== "subs";
    const bar = $("#sBar");
    bar.hidden = s.progress == null;
    if (s.progress != null) $("i", bar).style.width = s.progress + "%";
    return;
  }
  clearInterval(rpoll);
  if (s.no_subs_why) {
    // Sin subs ES posibles con este torrent: mejor ofrecer otro antes que abrir VLC sin nada.
    const why = s.no_subs_why === "signs_only"
      ? "Este torrent solo trae subtítulos en inglés de carteles y canciones, así que la IA no tiene diálogos que traducir."
      : "Este torrent no trae subtítulos en inglés que se puedan traducir ni hay subtítulos en español para él.";
    showSheet(`<h3>${esc(title || s.title)}${s.ep ? ` <small>Episodio ${s.ep}</small>` : ""}</h3>
      <p>${esc(why)} Lo apunto para no volver a elegirlo.</p>
      <button class="btn primary big" id="sOther">${PLAY_ICON}<span>Probar otro torrent</span></button>
      <div class="sacts"><a class="btn ghost" id="sNoSubs" href="${esc(s.open)}">Ver sin subtítulos</a><button class="btn ghost" id="sClose">Cerrar</button></div>`);
    $("#sOther").onclick = () => remotePlay(kitsuId, s.ep, null, false);
    $("#sNoSubs").onclick = () => { askOnReturn = { kitsu_id: kitsuId, ep: s.ep, title: title || s.title }; };
    $("#sClose").onclick = hideSheet;
    return;
  }
  const subsTxt = s.audio_es ? "Con audio en español: si no sale, elígelo en VLC (icono de los bocadillos)." :
    s.subs === "none" ? "Sin subtítulos en español para este vídeo." : "Con subtítulos en español.";
  const resume = s.resume ? `<p class="resume">Te quedaste en el <b>${clock(s.resume)}</b>: VLC empieza desde el principio, arrastra la barra hasta ahí.</p>` : "";
  showSheet(`<h3>${esc(title || s.title)}${s.ep ? ` <small>Episodio ${s.ep}</small>` : ""}</h3>
    <p>${esc(subsTxt)}</p>${resume}
    <a class="btn primary big" id="sOpen" href="${esc(s.open)}">${PLAY_ICON}<span>Abrir en VLC</span></a>
    <p class="hint">¿No se abre? Instala <a href="${esc(s.vlc_store)}" target="_blank" rel="noopener">VLC</a> (gratis) y vuelve a pulsar.</p>
    <div class="sacts"><button class="btn ghost" id="sClose">Cerrar</button></div>`);
  const opened = () => { askOnReturn = { kitsu_id: kitsuId, ep: s.ep, title: title || s.title }; };
  $("#sOpen").onclick = opened;
  $("#sClose").onclick = hideSheet;
  // Directamente a VLC (Safari puede pedir confirmación); el botón queda por si acaso.
  opened();
  location.href = s.open;
}
document.addEventListener("visibilitychange", () => {
  if (!REMOTE || document.visibilityState !== "visible" || !askOnReturn) return;
  const a = askOnReturn; askOnReturn = null;
  const what = a.ep ? `el episodio ${a.ep}` : "la película";
  showSheet(`<h3>¿Has terminado ${what}?</h3><p>${esc(a.title)}</p>
    <div class="sacts"><button class="btn primary" id="sYes">Sí, marcar como visto</button><button class="btn ghost" id="sNo">No, aún no</button></div>`);
  $("#sYes").onclick = async () => {
    await api("/api/progress", { kitsu_id: a.kitsu_id, action: "watched", ep: a.ep ?? 0 });
    hideSheet(); rail(); refreshProgress();
  };
  $("#sNo").onclick = () => { hideSheet(); rail(); refreshProgress(); };
});

/* ---------- PC: panel para conectar el iPad ---------- */
/* Tu perfil en varios PCs, por tu Google Drive (app/sync.py). */
const ago = (ts) => {
  const m = Math.round((Date.now() / 1000 - ts) / 60);
  return m < 1 ? "ahora mismo" : m < 60 ? `hace ${m} min` : m < 1440 ? `hace ${Math.round(m / 60)} h` : `hace ${Math.round(m / 1440)} días`;
};
async function syncPanel() {
  const p = el('<div class="panel sync"></div>');
  const act = (action) => api("/api/sync", { action }).catch(() => ({ error: "El servidor no responde" }));
  const connect = async () => {
    const x = await act("connect");
    if (!x.url) { toast(x.error, { spin: false, err: true }); hideToast(5000); return; }
    p.innerHTML = "<h3>Tu perfil en varios PCs</h3>";
    const box = el(`<div><p>Se ha abierto Google en tu navegador: elige tu cuenta y dale a permitir.</p>
      <p class="hint">¿No se ha abierto? <a href="${esc(x.url)}" target="_blank" rel="noopener">Ábrelo aquí</a>.</p>
      <div class="actions"><button class="btn ghost small"><span>Cancelar</span></button></div></div>`);
    p.append(box);
    let stop = false;
    $("button", box).onclick = async () => { stop = true; paint(await api("/api/sync")); };
    const t0 = Date.now(), before = (await api("/api/sync")).last;
    while (!stop && p.isConnected && Date.now() - t0 < 600000) {
      await sleep(1500);
      const r = await api("/api/sync").catch(() => ({}));
      if (!stop && r.on && r.last && r.last !== before) { toast("Conectado con Google Drive", { spin: false }); hideToast(2500); paint(r); rail(); return; }
    }
    if (!stop && p.isConnected) paint(await api("/api/sync").catch(() => ({})));
  };
  const paint = (r) => {
    p.innerHTML = "<h3>Tu perfil en varios PCs</h3>";
    if (!r.on) {
      p.append(el(`<p>Lo que ves y tus pendientes, iguales en el PC y en el portátil. Se guarda en <b>tu Google Drive</b>, sin instalar nada,
        y ocupa unos pocos KB. MonfiAnime no puede ver el resto de tus archivos.</p>`));
      if (!r.ready) { p.append(el('<p class="hint">En pruebas: llegará en una próxima actualización.</p>')); return; }
      const row = el('<div class="actions"><button class="btn primary small"><span>Conectar con Google Drive</span></button></div>');
      row.firstChild.onclick = connect;
      p.append(row);
      return;
    }
    p.append(el(r.error ? `<p class="serr">No se puede sincronizar: ${esc(r.error)}. Mientras tanto todo se guarda en este PC.</p>`
      : r.last ? `<p class="sok">Sincronizado ${ago(r.last)}${r.bytes ? ` · ${Math.max(1, Math.round(r.bytes / 1024))} KB` : ""}</p>` : "<p>Sincronizando…</p>"));
    if (r.email) p.append(el(`<p>Cuenta: <b>${esc(r.email)}</b></p>`));
    p.append(el(r.others?.length ? `<p>También en: ${r.others.map((o) => `<b>${esc(o.name)}</b> (${ago(o.ts)})`).join(", ")}</p>`
      : '<p class="hint">Aún no hay otro PC. Conéctalo también en el otro, con la misma cuenta.</p>'));
    p.append(el('<p class="hint">Las claves y las opciones no se copian: son de cada PC.</p>'));
    const row = el('<div class="actions"><button class="btn ghost small"><span>Sincronizar ahora</span></button><button class="btn ghost small"><span>Desconectar</span></button></div>');
    if (/vuelve a conectar/.test(r.error)) {
      const b = el('<button class="btn primary small"><span>Volver a conectar</span></button>');
      b.onclick = connect;
      row.prepend(b);
    }
    const [now, off] = [...row.children].slice(-2);
    now.onclick = async () => { now.disabled = true; const x = await act("now"); paint(x.on === undefined ? r : x); rail(); };
    off.onclick = async () => {
      if (await ask({ title: "¿Desconectar Google Drive?", text: "Tu progreso se queda en este PC. Los otros PCs siguen igual.", ok: "Desconectar" })) paint(await act("disconnect"));
    };
    p.append(row);
  };
  paint(await api("/api/sync").catch(() => ({})));
  return p;
}
async function remotePanel() {
  const r = await api("/api/remote/info").catch(() => ({}));
  const p = el('<div class="panel"><h3>iPad y otros dispositivos</h3></div>');
  const toggle = async (on) => {
    toast(on ? "Activando y reiniciando MonfiAnime…" : "Desactivando y reiniciando MonfiAnime…");
    await api("/api/remote/enable", { on }).catch(() => {});
    for (let i = 0; i < 40; i++) {
      await sleep(1500);
      try { if ((await fetch("/health")).ok) { location.reload(); return; } } catch (err) { /* aún no */ }
    }
  };
  if (!r.enabled) {
    p.append(el(`<p>Usa MonfiAnime desde el iPad (o el móvil) <b>en la misma red que este PC</b>, como una app: este PC busca, prepara los
      subtítulos y traduce con su gráfica, y el iPad lo ve en <b>VLC</b> (gratis). El PC tiene que estar encendido.</p>`));
    const b = el('<button class="btn primary small"><span>Activar</span></button>');
    b.onclick = () => toggle(true);
    p.append(b);
    return p;
  }
  if (!r.url) {
    p.append(el('<p>Activado, pero no encuentro la IP de este PC en tu red. ¿Está conectado por wifi o cable?</p>'));
    return p;
  }
  p.append(el(`<div class="pair">
    ${r.qr ? `<div class="qr">${r.qr}</div>` : ""}
    <div><ol>
      <li>En el iPad, conectado a <b>la misma wifi</b>, ${r.qr ? "escanea el código con la cámara o " : ""}abre Safari y escribe:<br><span class="code big">${esc(r.url.replace(/^http:\/\//, "").replace(/\/$/, ""))}</span></li>
      <li>Pulsa <b>Compartir</b> (□↑) → <b>Añadir a pantalla de inicio</b> y abre MonfiAnime desde ese icono.</li>
      <li>Si te pide un código: <span class="code big">${esc(r.code)}</span> <small class="hint">(dura 10 minutos)</small></li>
      <li>Instala <b>VLC</b> desde la App Store (gratis): ahí se ven los episodios.</li>
    </ol>
    <p class="hint">La primera vez, Windows puede preguntar si dejas a Python usar la red: marca <b>Redes privadas</b> y Permitir.
      Dispositivos conectados: <b>${r.devices}</b>.</p></div></div>`));
  const hot = (r.others || []).find((x) => x.hotspot);
  const short = (u) => u.replace(/^http:\/\//, "").replace(/\/$/, "");
  p.append(el(`<details class="away"><summary>Fuera de casa, con un portátil</summary><div>
    <p>El portátil hace de servidor igual que el PC: actívalo también en su MonfiAnime. En hoteles, residencias o la uni, la wifi no suele dejar
      que dos aparatos se vean, así que lo cómodo es que la red la ponga el portátil:</p>
    <ol><li>En el portátil: <b>Configuración → Red e Internet → Zona con cobertura inalámbrica móvil</b> y actívala.</li>
      <li>Conecta el iPad a esa wifi y abre <span class="code">${esc(hot ? short(hot.url) : "192.168.137.1:" + r.port)}</span>. Con esa red la dirección
        es siempre la misma, así que el icono que añadas te vale en cualquier sitio.</li></ol>
    ${hot ? '<p class="hint">Zona con cobertura activa ahora mismo en este PC ✓</p>' : ""}
    <p class="hint">El portátil tiene que seguir encendido (con la tapa cerrada se suele dormir). Para llevar tu «Seguir viendo» al portátil, activa «Tu perfil en varios PCs».</p></div></details>`));
  if (r.others?.some((x) => !x.hotspot)) p.append(el(`<p class="hint">Si esa dirección no abre, prueba: ${r.others.filter((x) => !x.hotspot).map((x) => esc(short(x.url))).join(" · ")}</p>`));
  if (r.firewall === false) {
    const fw = el(`<div class="field"><label>¿El iPad no conecta?<small>Deja pasar por el firewall de Windows solo este puerto y solo desde la misma red. Windows te pedirá permiso.</small></label><div><button class="btn ghost small"><span>Permitir en el firewall</span></button></div></div>`);
    $("button", fw).onclick = async (e) => {
      e.currentTarget.disabled = true;
      const x = await api("/api/remote/firewall", {}).catch(() => ({}));
      toast(x.ok ? "Listo: el iPad ya puede entrar" : "No se ha puesto la regla", { spin: false, err: !x.ok }); hideToast(4000);
      settingsView();
    };
    p.append(fw);
  }
  const row = el('<div class="actions"></div>');
  const forget = el('<button class="btn ghost small"><span>Desconectar todos los dispositivos</span></button>');
  forget.onclick = async () => { if (await ask({ title: "¿Desconectar todos los dispositivos?", text: "Tendrán que poner el código otra vez.", ok: "Desconectar" })) { await api("/api/remote/forget", {}); settingsView(); } };
  const off = el('<button class="btn ghost small"><span>Desactivar</span></button>');
  off.onclick = () => toggle(false);
  row.append(forget, off);
  p.append(row);
  return p;
}

/* ---------- arranque ---------- */
(async () => {
  // Se va pidiendo todo durante la entrada (splash.js), pero no se pinta hasta que acaba la carrera.
  const prefs = api("/api/settings").catch(() => ({}));
  const setup = REMOTE ? null : api("/api/setup/status").catch(() => ({ configured: true }));
  if (!location.hash) api("/api/discover").then((d) => { if (d.sections?.length) discoverCache = d; }).catch(() => {});
  PREFS = (await prefs).settings || {};
  await splashReady;
  paintWait();
  if (REMOTE) { rail(); route(); return; }
  const s = await setup;
  if (s.install?.active) { rail(); watchInstall(); return; } // se quedó instalando: sigue la pantalla
  if (!s.configured && location.hash !== "#setup") { go("setup"); return; }
  rail();
  route();
  updateNotice();
})();
