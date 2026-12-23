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
  const r = await fetch(path, opt);
  if (REMOTE && r.status === 401) { location.reload(); return {}; } // emparejamiento caducado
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

/* ---------- pendientes ---------- */
const MARK_ICON = '<svg viewBox="0 0 24 24"><path d="M6 3h12v18l-6-4.5L6 21z"/></svg>';
let WL = [];
const pendingOf = (a) => WL.find((x) => (a.id && x.id === a.id) || (a.anilist && x.anilist === a.anilist));
async function loadPending() {
  WL = (await api("/api/watchlist").catch(() => ({}))).items || [];
  paintPending();
}
async function togglePending(a) {
  const had = pendingOf(a);
  let id = had?.id || a.id;
  if (!id) {
    const k = await api(`/api/kitsu_for/${a.anilist}?title=` + encodeURIComponent(a.title)).catch(() => ({}));
    if (!k.kitsu_id) { toast(k.error || "No se ha podido apuntar", { spin: false, err: true }); hideToast(4000); return; }
    id = k.kitsu_id;
  }
  const r = await api("/api/watchlist", { kitsu_id: id, on: !had, title: a.title, poster: a.poster, anilist: a.anilist,
    year: a.year, format: a.format || KIND[a.subtype] || a.subtype }).catch(() => ({ error: "El servidor no responde" }));
  if (r.error) { toast(r.error, { spin: false, err: true }); hideToast(4000); return; }
  WL = r.items;
  toast(had ? "Quitado de pendientes" : "Apuntado en pendientes", { spin: false }); hideToast(1800);
  paintPending();
}
/* Todo lo que depende de la lista: marcadores de las tarjetas, columna, contador y ficha. */
function paintMarker(mk) {
  const on = !!pendingOf(mk.anime);
  mk.classList.toggle("on", on); mk.title = on ? "Quitar de pendientes" : "Apuntar en pendientes";
}
function paintPending() {
  document.querySelectorAll(".mk").forEach(paintMarker);
  const n = $("#wlCount");
  n.hidden = !WL.length; n.textContent = WL.length;
  const box = $("#railWl");
  box.innerHTML = `<h2>Pendientes${WL.length ? "<button>Ver todos</button>" : ""}</h2>`;
  if (!WL.length) box.append(el('<p class="hint">Apunta lo que quieras ver con el marcador de cada carátula.</p>'));
  else {
    $("button", box).onclick = () => go("pendientes");
    const g = el('<div class="wlgrid"></div>');
    for (const x of WL.slice(0, 12)) {
      const b = el(`<button title="${esc(x.title + "\n" + pendingLine(x))}" aria-label="${esc(x.title)}"><img src="${esc(x.poster)}" alt="" loading="lazy"></button>`);
      b.onclick = () => go("anime/" + x.id);
      g.append(b);
    }
    box.append(g);
  }
  paintMarkBtn();
}
async function pendingView() {
  await loadPending();
  view.innerHTML = "";
  const sec = el(`<section class="section"><h2>Pendientes de ver</h2><div class="grid"></div></section>`);
  for (const x of WL) $(".grid", sec).append(card(x, pendingLine(x)));
  if (!WL.length) $(".grid", sec).replaceWith(el('<div class="empty">Aún no has apuntado nada. Pasa el ratón por una carátula y pulsa el marcador, o usa el botón «Pendiente» de la ficha.</div>'));
  view.append(sec);
}

/* ---------- tarjetas ---------- */
const KIND = { TV: "TV", movie: "Película", OVA: "OVA", ONA: "ONA", special: "Especial", music: "Música" };
function card(a, sub, onClick) {
  const c = $("#tplCard").content.firstElementChild.cloneNode(true);
  const img = $("img", c);
  if (a.poster) img.src = a.poster; else img.replaceWith(el('<div class="skel"></div>'));
  if (a.score) $(".poster", c).append(el(`<span class="score">★ ${(a.score / 10).toFixed(1)}</span>`));
  const mk = el(`<span class="mk">${MARK_ICON}</span>`);
  mk.anime = a;
  mk.onclick = (e) => { e.stopPropagation(); togglePending(a); };
  paintMarker(mk);
  $(".poster", c).append(mk);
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
  const seq = ++routeSeq;
  const h = location.hash.slice(1);
  const fresh = freshNav; freshNav = false;
  $("#backBtn").hidden = !h;
  rendering = true;
  // Entrando directo a una ficha también hace falta el collage del fondo.
  if (h && !$("#mosaic").childElementCount) api("/api/discover").then((d) => mosaic((d.sections || []).flatMap((s) => s.items.map((a) => a.poster)))).catch(() => {});
  let m;
  try {
    if (h === "settings") await settingsView();
    else if (h === "setup") await setupView();
    else if (h === "pendientes") await pendingView();
    else if ((m = h.match(/^anime\/(\d+)/))) await openAnime(m[1]);
    else if (h === "search" || h.startsWith("search?")) await searchView(new URLSearchParams(h.split("?")[1] || ""));
    else { $("#q").value = ""; await home(); }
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
  loadPending(); // al empezar un anime sale solo de pendientes
  railMix((h.items || []).map((x) => x.poster));
  box.innerHTML = "<h2>Seguir viendo</h2>";
  if (!h.items?.length) { box.append(el('<p class="hint">Lo que veas aparecerá aquí con el episodio y el minuto por el que vas.</p>')); return; }
  for (const it of h.items) {
    const movie = it.ep == null && it.eps?.["0"];
    const pct = it.resume?.dur ? Math.round(100 * it.resume.pos / it.resume.dur) : it.total ? Math.round(100 * it.watched / it.total) : 0;
    const row = el(`<div class="cw ${it.complete ? "complete" : ""} ${isNew(it) ? "new" : ""}" role="button" tabindex="0">
      ${it.poster ? `<img src="${esc(it.poster)}" alt="" loading="lazy">` : '<div class="ph"></div>'}
      <div><b>${esc(it.title)}</b><span>${esc(progressLine(it, movie))}</span>
        <div class="mini ${it.resume ? "partial" : ""}"><i style="width:${pct}%"></i></div></div>
      <button class="x" title="Quitar de la lista (borra el progreso)" aria-label="Quitar ${esc(it.title)} de seguir viendo">✕</button></div>`);
    row.onclick = () => go("anime/" + it.id);
    row.onkeydown = (e) => { if (e.key === "Enter") go("anime/" + it.id); };
    $(".x", row).onclick = async (e) => {
      e.stopPropagation();
      if (!await ask({ title: "¿Quitar de Seguir viendo?", name: it.title, poster: it.poster, ok: "Quitar",
        text: it.watched ? `Se borra tu progreso (${it.watched} ${it.watched === 1 ? "episodio visto" : "episodios vistos"}).` : "Se borra por dónde ibas." })) return;
      row.style.opacity = ".3";
      await api("/api/history/remove", { kitsu_id: it.id });
      rail();
      if (current?.id === it.id && location.hash.startsWith("#anime/")) refreshProgress();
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
  view.append(seasonTip(true));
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
  const t = await api("/api/search?q=");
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
let searchTimer, searchSeq = 0;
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
  const r = await api("/api/search?" + qs.toString()).catch(() => ({ results: [], error: "El servidor no responde" }));
  if (seq !== searchSeq) return;
  const g = $(".grid", sec);
  g.innerHTML = "";
  if (!r.results?.length) { g.replaceWith(el(`<div class="empty">${esc(r.error || "Nada por aquí. Prueba con el título en romaji o en inglés, o quita algún filtro.")}</div>`)); return; }
  for (const a of r.results) g.append(card(a, [a.year, a.subtype, a.episodes ? a.episodes + " eps" : ""].filter(Boolean).join(" · ")));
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
  view.innerHTML = '<div class="empty">Cargando…</div>';
  const a = await api("/api/anime/" + id);
  if (a.error) { view.innerHTML = `<div class="empty">${esc(a.error)}</div>`; return; }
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
        <h1>${esc(a.title)}</h1>
        ${a.title_en && a.title_en !== a.title ? `<div class="hint" style="margin:-4px 0 12px;font-size:16px">${esc(a.title_en)}</div>` : ""}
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
        <div><b>${esc(x.title)}</b><span>${esc([x.format || KIND[x.subtype], x.year, x.episodes ? x.episodes + " eps" : ""].filter(Boolean).join(" · "))}</span>
        ${st ? `<span class="${st}"> · ${esc(x.status_txt)}</span>` : ""}</div></button>`);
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
        <div><b>${esc(r.title)}</b><span>${esc([r.character, r.role, r.year].filter(Boolean).join(" · "))}</span>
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
  const b = $("#markBtn");
  if (!b || !current) return;
  const on = !!pendingOf(current);
  b.classList.toggle("on", on);
  $("span", b).textContent = on ? "En pendientes" : "Pendiente";
  b.title = on ? "Quitar de pendientes" : "Apuntar para verlo más adelante";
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
  if (!movie) {
    $('[data-a="upto"]', box).onclick = () => {
      const n = +$("input", box).value;
      if (!(n >= 0)) return;
      n === 0 ? mark("reset") : mark("upto", n);
    };
    $("input", box).onkeydown = (e) => { if (e.key === "Enter") $('[data-a="upto"]', box).click(); };
    const reset = $('[data-a="reset"]', box);
    if (reset) reset.onclick = async () => {
      if (await ask({ title: "¿Empezar de cero?", name: a.title, poster: a.poster, text: "Se borra todo lo que tienes marcado como visto.", ok: "Reiniciar" })) mark("reset");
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
  mb.onclick = () => togglePending(a);
  act.append(mb);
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
const ES = { verified: ["ES ✓", "es"], title: ["ES", "es"], multi: ["MULTI-SUBS", ""], no: ["SIN ES", ""], "": ["", ""] };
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
  d.innerHTML = `<div class="dh"><h3>${label}<small>${esc(a.title)}</small></h3><button class="close" aria-label="Cerrar">✕</button></div>
    <div class="epstate ${st}"><b>${stTxt}</b><span class="marks"></span></div>
    <div class="actions" style="margin-top:14px" id="dActs"></div>
    <p class="hint">Automático elige el mejor torrent según tus opciones. Si prefieres otro, elígelo abajo.</p>
    <h2 style="margin-top:22px">Torrents</h2><div class="list"><div class="empty"><div class="spin" style="margin:0 auto 10px"></div>Buscando en Nyaa, nekoBT y Torrentio y comprobando el debrid…</div></div>`;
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
    const c = el(`<button class="btn primary">${PLAY_ICON}<span>Ver ${ep ? "ep " + ep : ""} (automático)</span></button>`);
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

function renderTorrents(d, a, ep, r, st) {
  const list = $(".list", d);
  list.innerHTML = "";
  let hidden = 0, checking = 0;
  const streams = r.streams || [];
  if (r.probing) {
    const left = streams.filter((s) => s.status === "unknown" || s.status === "checking").length;
    list.append(el(`<div class="probing"><div class="spin"></div><div><b>Comprobando cuáles funcionan en tu debrid…</b>
      <span>Real-Debrid no lo dice de antemano: se prueban de uno en uno (quedan ${left}). La lista se actualiza sola.</span></div></div>`));
  }
  for (const s of streams) {
    const off = OFF.includes(s.status);
    if (off && PREFS.show_unplayable === false) { hidden++; continue; }
    if (s.status === "checking") checking++;
    const es = ES[s.es] || ES[""];
    const auto = s.infohash === r.auto;
    const stTxt = (ST[s.status] || s.status) + (s.status === "cached" && s.provider === "tb" ? " · TorBox" : "");
    const it = el(`<div class="item ${auto ? "auto" : ""} ${off ? "off" : ""}">
      <span class="dot ${s.status}" title="${esc(stTxt)}"></span>
      <div><div class="iname">${esc(s.name)}</div><div class="imeta">
        <span class="st ${s.status}">${esc(stTxt)}</span>
        ${s.res ? `<span class="chip ${s.res >= 2160 ? "k4" : "res"}">${s.res >= 2160 ? "4K" : s.res + "p"}</span>` : ""}${es[0] ? `<span class="chip ${es[1]}">${es[0]}</span>` : ""}${s.audio_es ? '<span class="chip es">AUDIO ES</span>' : ""}
        <span>${esc(s.group)}</span>${s.source === "nekobt" ? '<span title="Encontrado en nekoBT">nekoBT</span>' : s.source === "torrentio" ? '<span title="Encontrado con Torrentio">Torrentio</span>' : ""}<span>${size(s.size)}</span><span>▲ ${s.seeders}</span>${s.pack ? "<span>Pack</span>" : ""}
        ${auto ? '<span class="tag-auto">★ automático</span>' : ""}</div></div>
      <button class="btn ghost small" ${off ? "disabled" : ""}>Ver</button></div>`);
    $("button", it).onclick = () => { closeDrawer(); play(a.id, ep, s.infohash, st === "done"); };
    list.append(it);
  }
  if (!streams.length || list.childElementCount === (r.probing ? 1 : 0)) list.append(el(`<div class="empty">${esc(r.error || "No hay torrents para este episodio.")}</div>`));
  $(".legend", d).innerHTML = `
    <span><i class="dot cached"></i>Listo al instante</span><span><i class="dot unknown"></i>Sin comprobar</span>
    <span><i class="dot not_cached"></i>No en caché</span><span><i class="dot blocked"></i>Bloqueado</span>
    ${hidden ? `<span>${hidden} ocultos (Opciones)</span>` : ""}`;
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

async function play(kitsuId, ep, infohash, fromStart = false) {
  if (REMOTE) return remotePlay(kitsuId, ep, infohash, fromStart);
  clearTimeout(hideTimer);
  toast("Buscando el mejor torrent en Nyaa, nekoBT y Torrentio…");
  clearInterval(polling);
  polling = setInterval(poll, 1200);
  const r = await api("/api/play", { kitsu_id: kitsuId, ep, infohash, from_start: fromStart });
  if (!r.ok) { clearInterval(polling); toast(r.error || "No se pudo reproducir", { spin: false, err: true }); hideToast(7000); return; }
  resumedAt = r.start || null;
  rail();
  refreshProgress();
}
let resumedAt = null;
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
  const s = await api("/api/status");
  setAI(s.ai);
  if (s.stage === "error") { clearInterval(polling); toast(s.text, { spin: false, err: true }); hideToast(7000); return; }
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
  if (!REMOTE) sw("auto_next", "Siguiente episodio automático", "Al acabar, MPV pasa solo al siguiente en la misma ventana. En los últimos segundos sale una tarjeta: Enter para verlo ya, Esc para quedarte. Mayús+N lo pone en cualquier momento.");
  sw("audio_es", "Audio en español primero", "Pone delante los torrents con doblaje en español (lo saben los de nekoBT) y MPV usa ese audio. Con doblaje no espera a los subtítulos.");
  sw("packs", "Permitir packs", "Temporadas completas (batch) en la elección automática.");
  sw("show_unplayable", "Ver también lo no disponible", "En «Elegir torrent», enseñar lo bloqueado o que no está en caché.");
  const size = el(`<div class="field"><label>Tamaño máximo por episodio<small>En GB. 0 = sin límite (los packs no cuentan).</small></label><div><input type="number" min="0" max="500" step="0.5" value="${PREFS.max_size_gb}"></div></div>`);
  $("input", size).onchange = (e) => save({ max_size_gb: +e.target.value || 0 });
  p.append(size);
  view.append(p);
  if (REMOTE) return;
  view.append(await remotePanel());
  view.append(await syncPanel());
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
    p.append(el(`<div><h3>Real-Debrid o TorBox</h3><p>Tu token de Real-Debrid está en <a href="https://real-debrid.com/apitoken" target="_blank">real-debrid.com/apitoken</a>. Si ya la tienes guardada sale con ✓ y puntitos: déjalo así o escribe otra para cambiarla.</p></div>`));
    p.append(keyField("rd_token", "Token de Real-Debrid", "rd", s.keys.rd_token));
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
  // Guardada: se ve como "••••" con un ✓ verde; déjalo así para mantenerla o escribe otra para cambiarla.
  const f = el(`<div class="field"><label>${label}${saved ? '<span class="saved">✓ Guardada</span>' : ""}</label>
    <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap"><input type="${type}" autocomplete="off"
      placeholder="${saved ? (type === "password" ? "••••••••••••••••" : "(guardado)") : ""}"
      value="${esc(pending[name] || "")}"></div></div>`);
  const inp = $("input", f);
  if (saved) inp.classList.add("is-saved");
  inp.oninput = () => { if (inp.value.trim()) pending[name] = inp.value.trim(); else delete pending[name]; };
  if (service) {
    const b = el('<button class="btn ghost small"><span>Comprobar</span></button>');
    const msg = el('<span class="msg"></span>');
    b.onclick = async () => {
      const typed = inp.value.trim();
      if (!typed && !saved) return;
      msg.textContent = "…"; msg.className = "msg";
      const r = await api("/api/setup/test", typed ? { service, key: typed } : { service, saved: true });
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
if (!REMOTE) {
  api("/api/ai/open", {}).then(setAI);
  setInterval(() => api("/api/ai/ping", {}).then(setAI), 4000);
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
  const r = await api("/api/rplay", { kitsu_id: kitsuId, ep, infohash, from_start: fromStart });
  if (!r.ok) { toast(r.error || "No se pudo preparar", { spin: false, err: true }); hideToast(6000); return; }
  rid = r.id;
  const title = current?.id === kitsuId ? current.title : "";
  showSheet(`<h3>${esc(title)}${ep ? ` <small>Episodio ${ep}</small>` : ""}</h3>
    <div class="sstate"><div class="spin"></div><div><b id="sText">Buscando en Nyaa, nekoBT y Torrentio…</b><span id="sSub"></span>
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
    await api("/api/progress", { kitsu_id: a.kitsu_id, action: "watched", ep: a.ep ?? 0, title: a.title });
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
  try { PREFS = (await api("/api/settings")).settings || {}; } catch (e) { /* sin opciones */ }
  paintWait();
  if (REMOTE) { rail(); route(); return; }
  const s = await api("/api/setup/status").catch(() => ({ configured: true }));
  if (!s.configured && location.hash !== "#setup") { go("setup"); return; }
  rail();
  route();
  updateNotice();
})();
