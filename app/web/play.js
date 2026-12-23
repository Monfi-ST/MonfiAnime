"use strict";
/* Retos, resumen y «Algo falla». Va antes que app.js: aquí solo hay funciones, que usan lo de
   app.js ($, el, api, view…) cuando se las llama. */

/* ---------- retos ---------- */
const GAMES = {
  opening: ["Opening", "Suena y adivinas el anime", '<path d="M9 17.5a3 3 0 1 1-2-2.8V4l13-2v12.5a3 3 0 1 1-2-2.8V6.6L9 8z"/>'],
  ending: ["Ending", "Lo mismo, con los créditos finales", '<path d="M12 3a9 9 0 1 0 9 9c0-.5 0-.9-.1-1.4A6 6 0 0 1 13.4 3.1 9 9 0 0 0 12 3z"/>'],
  ost: ["Banda sonora", "La música de las escenas", '<path d="M4 9v6h4l5 4.5v-15L8 9zm11.5-1.6v9.2a5 5 0 0 0 0-9.2zm0-4v2.1a7 7 0 0 1 0 13v2.1a9 9 0 0 0 0-17.2z"/>'],
  artista: ["¿Quién canta?", "Pon grupo al opening", '<path d="M12 14a3.5 3.5 0 0 0 3.5-3.5v-5a3.5 3.5 0 1 0-7 0v5A3.5 3.5 0 0 0 12 14zm6-3.5a6 6 0 0 1-5 5.9V20h3v2H8v-2h3v-3.6a6 6 0 0 1-5-5.9h2a4 4 0 0 0 8 0z"/>'],
  mudo: ["Opening mudo", "Sin sonido y borroso", '<path d="M4 5h16v14H4zm2 2v10h12V7zm4 2 5 3-5 3z"/>'],
  escena: ["Escena", "Un fotograma, cuatro opciones", '<path d="M4 4h16v16H4zm2 2v3h2V6zm10 0v3h2V6zM6 11v2h2v-2zm10 0v2h2v-2zM6 15v3h2v-3zm10 0v3h2v-3zM10 6v12h4V6z"/>'],
  portada: ["Carátula borrosa", "Se va aclarando: cuanto antes, mejor", '<path d="M12 5c5 0 9 4.5 10 7-1 2.5-5 7-10 7S3 14.5 2 12c1-2.5 5-7 10-7zm0 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8z"/>'],
  zoom: ["Muy de cerca", "Un trocito que se aleja", '<path d="M10 3a7 7 0 0 1 5.6 11.200l5.1 5.1-1.4 1.4-5.1-5.100A7 7 0 1 1 10 3zm0 2a5 5 0 1 0 0 10 5 5 0 0 0 0-10z"/>'],
  personaje: ["¿Quién es?", "Un personaje borroso", '<path d="M12 12a4.5 4.5 0 1 0 0-9 4.5 4.5 0 0 0 0 9zm0 2c-4.4 0-8 2.2-8 5v2h16v-2c0-2.8-3.6-5-8-5z"/>'],
  voz: ["Misma voz", "Dos personajes, un actor", '<path d="M4 4h16v12H9l-5 4zm3 4v2h10V8zm0 4v2h7v-2z"/>'],
  intruso: ["El intruso", "¿Quién no sale en ese anime?", '<path d="M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM6.3 7.700l10 10A7 7 0 0 1 6.3 7.700zm11.4 8.6-10-10a7 7 0 0 1 10 10z"/>'],
  parejas: ["Parejas", "Une personajes y animes", '<path d="M8 7h3v2H8a3 3 0 0 0 0 6h3v2H8A5 5 0 0 1 8 7zm5 0h3a5 5 0 0 1 0 10h-3v-2h3a3 3 0 0 0 0-6h-3zm-5 4h8v2H8z"/>'],
  pistas: ["Tres pistas", "¿De qué anime hablo?", '<path d="M12 2a7 7 0 0 1 4 12.700V17H8v-2.300A7 7 0 0 1 12 2zM8 19h8v2H8z"/>'],
  antes: ["¿Cuál salió antes?", "Cuatro animes, un año", '<path d="M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zm1 4v4.600l3.2 3.2-1.4 1.400L11 12.400V7z"/>'],
  estudio: ["El estudio", "¿Quién lo animó?", '<path d="M3 17.200V21h3.800L18 9.9 14.1 6zM20.7 7a1 1 0 0 0 0-1.400l-2.3-2.300a1 1 0 0 0-1.4 0l-1.8 1.800L19 8.900z"/>'],
  nota: ["Tu favorito", "¿A cuál le pusiste más nota?", '<path d="m12 2 3 6.5 7 .8-5.2 4.8 1.4 7L12 17.6 5.8 21l1.4-7L2 9.300l7-.8z"/>'],
};
const STAR = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m12 2 3 6.5 7 .8-5.2 4.8 1.4 7L12 17.6 5.8 21l1.4-7L2 9.300l7-.8z"/></svg>';
const stars = (n) => `<span class="stars" role="img" aria-label="${n} de 3 estrellas">${[0, 1, 2].map((i) => `<i class="${i < n ? "on" : ""}">${STAR}</i>`).join("")}</span>`;
const icon = (k) => `<svg viewBox="0 0 24 24" aria-hidden="true">${GAMES[k][2]}</svg>`;
const plural = (n, one, many) => `${n.toLocaleString("es-ES")} ${n === 1 ? one : many}`;

let quiz = null;
function closeQuiz() { quiz?.stop(); quiz = null; }

/* Error de una pantalla entera: qué pasa, y dos salidas. */
function failBox(text, retry) {
  const b = el(`<div class="empty fail"><p>${esc(text)}</p><div class="actions"><button class="btn primary small"><span>Reintentar</span></button>${REMOTE ? "" : '<button class="btn ghost small"><span>Algo falla</span></button>'}</div></div>`);
  $(".btn", b).onclick = retry;
  if (!REMOTE) b.querySelectorAll(".btn")[1].onclick = openReport;
  return b;
}
/* Todavía no hay bastantes vistos. */
const needBox = (r) => el(`<div class="empty"><p>Esto se hace con lo que has visto, y de momento solo tengo ${r.have === 1 ? "un anime" : r.have + " animes"}. Con ${r.need} ya se puede.</p>
  <div class="actions" style="justify-content:center"><button class="btn primary small" data-go="vistos/lista"><span>Pegar mi lista</span></button></div></div>`);

async function retoView() {
  const seq = routeSeq, i = await api("/api/reto");
  if (seq !== routeSeq) return;
  view.innerHTML = "";
  const n = i.answers.length, sum = i.answers.reduce((a, b) => a + b, 0);
  const d = new Date(i.day + "T12:00"), when = d.toLocaleDateString("es-ES", { weekday: "long", day: "numeric", month: "long" });
  const days = i.week.map((w) => {
    const l = new Date(w.day + "T12:00").toLocaleDateString("es-ES", { weekday: "narrow" });
    return `<li class="${w.stars != null ? "on" : ""} ${w.day === i.day ? "now" : ""}" title="${w.stars != null ? plural(w.stars, "estrella", "estrellas") : "Sin jugar"}"><i>${w.stars ?? ""}</i>${l}</li>`;
  }).join("");
  const top = el(`<section class="daily"><div class="dl"><p class="when">${esc(when)}</p><h1>Reto del día</h1>
    <p class="lead">${i.done ? `Hoy has sacado <b>${sum} de ${i.total * 3}</b> estrellas. Mañana, otro nuevo.` : n ? `Vas por la pregunta ${n + 1} de ${i.total}.` : "Diez preguntas con lo que has visto: música, escenas, voces y alguna trampa."}</p>
    <button class="btn primary"><span>${i.done ? "Ver resultado" : n ? "Seguir" : "Empezar"}</span></button></div>
    <div class="dr"><div class="streak"><b>${i.streak}</b><span>${i.streak === 1 ? "día seguido" : "días seguidos"}</span></div><ol class="week">${days}</ol>
      ${i.played ? `<p class="hint">Mejor día: ${plural(i.best_day, "estrella", "estrellas")}</p>` : ""}</div></section>`);
  $(".btn", top).onclick = () => go("reto/hoy");
  const sec = el('<section class="section"><h2>Minijuegos</h2><p class="hint lead">Tres fallos y se acaba. ¿Hasta dónde llegas?</p><div class="games"></div></section>');
  const tile = (k, name, text, ic) => {
    const b = el(`<button class="game ${k === "todo" ? "all" : ""}"><i>${ic}</i><span><b>${name}</b><small>${text}</small></span>${i.best[k] ? `<em title="Tu récord">${i.best[k]}</em>` : ""}</button>`);
    b.onclick = () => go("reto/" + k);
    return b;
  };
  $(".games", sec).append(tile("todo", "Mezcla de todo", "Un poco de cada, sin parar", '<svg viewBox="0 0 24 24"><path d="M16 4h5v5h-2V7.400l-4.6 4.600L19 16.600V15h2v5h-5v-2h1.600L13 13.4 7.4 19H3v-2h3.600l5-5-5-5H3V5h4.400L13 10.6 17.6 6H16z"/></svg>'),
    ...Object.entries(GAMES).map(([k, [name, text]]) => tile(k, name, text, icon(k))));
  view.append(top, sec, webCard());
}

/* Más juegos fuera de la app. «Copiar mi lista» la deja lista para pegarla allí. */
const WEB_URL = "https://higherloweranime.com/es/";
function webCard() {
  const c = el(`<section class="section webcard"><div><h2>Más juegos en la web</h2><p>Anime misterioso, cuatro grupos, batallas y retos iguales para todos. Se puede jugar con tu lista.</p></div>
    <div class="actions"><a class="btn primary small" href="${WEB_URL}" target="_blank" rel="noopener noreferrer"><span>Abrir higherloweranime.com</span></a><button class="btn ghost small"><span>Copiar mi lista</span></button></div></section>`);
  $("button", c).onclick = async () => {
    const { items } = await api("/api/library");
    if (!items.length) { toast("Todavía no tienes vistos", { spin: false }); hideToast(2500); return; }
    copyText(items.map((x) => x.title + (x.score != null ? " - " + x.score : "")).join("\n"), "Lista copiada. En la web: «Añade tu lista» → «Pegar una lista»");
  };
  return c;
}

/* Una partida: la del día (10 preguntas) o suelta (hasta tres fallos). */
async function quizView(kind) {
  const daily = kind === "hoy", seq = routeSeq;
  view.innerHTML = `<div class="empty"><div class="spin" style="margin:0 auto 12px"></div>${daily ? "Preparando el reto de hoy…" : "Barajando…"}</div>`;
  const load = (skip) => api(daily ? "/api/reto/hoy" : `/api/reto/libre?kind=${kind}&skip=${encodeURIComponent(skip)}`);
  const r = await load("");
  if (seq !== routeSeq) return;
  if (!r.items?.length) { view.replaceChildren(r.need ? needBox(r) : failBox(r.error || "No he podido preparar las preguntas", route)); return; }
  const items = r.items, spares = [...(r.spares || [])], got = daily ? [...r.info.answers] : [];
  let at = got.length, lives = 3, score = 0, q = null, ahead = null, info = r.info, loading = null;
  const me = quiz = { stop() { q?.stop(); ahead?.q.stop(); removeEventListener("keydown", keys); } };
  const keys = (e) => {
    if (e.ctrlKey || e.altKey || e.metaKey || ["INPUT", "TEXTAREA"].includes(document.activeElement?.tagName) || !$("#drawer").hidden) return;
    if (/^[1-4]$/.test(e.key)) q?.answer(+e.key - 1);
    else if (e.key.toLowerCase() === "p") q?.hint();
    else if (e.key === "Enter" && document.activeElement?.tagName !== "BUTTON") q?.next?.();
    else return;
    e.preventDefault();
  };
  addEventListener("keydown", keys);
  const box = el(`<div class="quiz"><div class="qtop"><div class="qprog"></div>
    <div class="rsound"><button aria-label="Sonido"></button><input type="range" min="0" max="1" step="0.05" aria-label="Volumen"></div></div><div class="qbody"></div></div>`);
  view.replaceChildren(box);
  // El volumen es el mismo que en «Para ti».
  const sb = $(".rsound button", box), sv = $(".rsound input", box);
  const paintVol = () => { sb.innerHTML = reelMuted ? SOUND.off : SOUND.on; sv.value = reelMuted ? 0 : reelVol; q?.vol(); };
  const mute = (m) => { reelMuted = m; keep("monfi.reels.muted", m ? "1" : "0"); paintVol(); };
  sb.onclick = () => mute(!reelMuted);
  sv.oninput = () => { reelVol = +sv.value || reelVol; keep("monfi.reels.vol", reelVol); mute(+sv.value === 0); };
  const prog = () => {
    $(".qprog", box).innerHTML = daily
      ? items.map((_, i) => `<i class="${i < got.length ? "s" + got[i] : i === at ? "now" : ""}"></i>`).join("")
      : `<b>${score}</b><span class="lives">${[0, 1, 2].map((i) => `<i class="${i < lives ? "on" : ""}"></i>`).join("")}</span>`;
  };
  const end = async () => {
    q = null;
    prog();
    if (daily) return finishDay(box, items, got, info);
    const s = await api("/api/reto", { kind, score }).catch(() => ({ best: score }));
    if (quiz !== me) return;
    const name = kind === "todo" ? "Mezcla de todo" : GAMES[kind][0];
    $(".qbody", box).replaceChildren(el(`<div class="qend"><p class="when">${esc(name)}</p><h1>${plural(score, "acierto", "aciertos")}</h1>
      <p class="lead">${s.record ? "¡Récord nuevo!" : s.best ? `Tu récord es ${s.best}.` : "La próxima, mejor."}</p>
      <div class="actions"><button class="btn primary"><span>Otra vez</span></button><button class="btn ghost" data-go="reto"><span>Elegir otro</span></button></div></div>`));
    $(".btn", box).onclick = () => { closeQuiz(); quizView(kind); };
  };
  const more = () => {
    if (daily || loading || items.length - at > 2) return;
    loading = load(items.slice(-60).map((x) => x.key).join("|")).then((x) => { items.push(...(x.items || [])); }).catch(() => {}).finally(() => { loading = null; });
  };
  const show = async () => {
    if (quiz !== me) return;
    if (daily ? at >= items.length : lives <= 0) return end();
    if (at >= items.length && loading) { $(".qbody", box).innerHTML = '<div class="empty"><div class="spin" style="margin:0 auto"></div></div>'; await loading; if (quiz !== me) return; }
    if (at >= items.length) return end();
    more();
    prog();
    q = ahead?.x === items[at] ? ahead.q : make(at);
    ahead = null;
    $(".qbody", box).replaceChildren(q.node);
    q.start();
    look();
  };
  // La siguiente se va cargando mientras respondes esta.
  const look = () => {
    const x = items[at + 1];
    if (x && !ahead) { preload(x); ahead = { x, q: make(at + 1) }; }
  };
  const make = (i) => makeQuestion(items[i], {
    last: daily && i === items.length - 1,
    broken: () => { // no carga: otra en su lugar, sin penalizar
      const s = spares.shift();
      if (s) items[i] = s; else if (!daily) items.splice(i, 1); else return false;
      if (i === at) show(); else { ahead = null; look(); }
      return true;
    },
    done: async (n) => {
      if (daily) {
        got.push(n);
        const x = await api("/api/reto", { i: at, stars: n }).catch(() => null);
        if (x?.info) info = x.info;
      } else if (n) score++; else lives--;
      prog();
    },
    next: () => { at++; show(); },
  });
  paintVol();
  show();
}
/* El servidor de los openings corta a ratos si se le piden varios seguidos: se reintenta. */
function sturdy(media, src, onFail, tries = 4) {
  let n = 0;
  const fail = () => { clearTimeout(give); if (!media.onerror) return; media.onerror = null; onFail(); };
  const give = media.preload === "none" ? 0 : setTimeout(() => { if (media.readyState < 2) fail(); }, 20000);
  media.onerror = () => {
    if (!media.getAttribute("src")) return clearTimeout(give);
    if (++n >= tries) return fail();
    setTimeout(() => {
      if (!media.onerror) return;
      const playing = media.dataset.play === "1";
      media.src = src;
      if (playing) media.play().catch(() => {});
    }, 1500 * n);
  };
  media.src = src;
}
function preload(x) {
  if (!x) return;
  for (const u of [["image", "blur", "zoom", "face"].includes(x.media.type) && x.media.url, ...(x.options || []).map((o) => o.image)]) if (u) new Image().src = u;
}

/* Una pregunta. `ctx`: done(estrellas), next(), broken(). */
function makeQuestion(x, ctx) {
  const m = x.media, node = el(`<div class="q ${x.kind}"><p class="kind"><i>${icon(x.kind)}</i>${esc(GAMES[x.kind][0])}</p><h1>${esc(x.q)}</h1><div class="qstage"></div><div class="qopts"></div><div class="qfoot"></div></div>`);
  const stage = $(".qstage", node), opts = $(".qopts", node), foot = $(".qfoot", node);
  let worth = 3, over = false, media = null, timer = null;
  const me = { node, stop() { clearInterval(timer); if (media) { media.onerror = null; media.dataset.play = ""; media.pause(); media.removeAttribute("src"); media.load(); } }, vol() { if (media) { media.volume = reelVol; media.muted = m.type === "mute" ? !over || reelMuted : reelMuted; } }, start() {}, hint() {}, answer() {} };
  const broken = () => { if (!over) { me.stop(); if (!ctx.broken()) finish(false, true); } };
  const drop = (n) => { worth = Math.max(1, worth - n); paintWorth(); };
  const paintWorth = () => { const w = $(".worth", foot); if (w) w.innerHTML = stars(worth); };

  /* --- lo que se ve o se oye --- */
  if (["theme", "video", "mute", "audio"].includes(m.type)) {
    const audio = m.type === "audio";
    media = el(audio ? `<audio preload="auto"></audio>` : `<video playsinline preload="auto"></video>`);
    media.loop = true;
    media.oncanplay = () => node.classList.add("ready");
    media.onplaying = () => $(".tap", stage)?.remove();
    sturdy(media, m.url, broken);
    stage.classList.add("wide", m.type === "theme" || audio ? "listen" : "look");
    if (m.type === "mute") stage.classList.add("fog");
    stage.append(media, el(`<div class="wave" aria-hidden="true">${"<i></i>".repeat(24)}</div>`));
    if (m.from) stage.append(el(`<span class="from">Muestra de ${esc(m.from)}</span>`));
    me.start = () => { me.vol(); media.dataset.play = "1"; media.play().catch((e) => { if (e.name !== "NotAllowedError") return; const b = el(`<button class="btn primary tap">${PLAY_ICON}<span>Dale para que suene</span></button>`); b.onclick = () => { b.remove(); media.play().catch(broken); }; stage.append(b); }); };
  } else if (["blur", "zoom", "image", "face"].includes(m.type)) {
    const img = el('<img alt="">');
    img.onerror = broken;
    let shown = false;
    const run = () => {
      if (!shown || !img.complete || !img.naturalWidth || timer || (m.type !== "blur" && m.type !== "zoom")) return;
      // Se aclara en 24 s; al principio vale 3 estrellas y luego va bajando.
      let t = 0;
      timer = setInterval(() => {
        t += 1;
        img.style.setProperty("--t", Math.min(1, t / 24));
        if (t === 9 || t === 17) drop(1);
        if (t >= 24) clearInterval(timer);
      }, 1000);
    };
    me.start = () => { shown = true; run(); };
    img.onload = run;
    img.src = m.url;
    stage.classList.add(m.type, m.type === "image" && !m.tall ? "wide" : "tall");
    if (m.type === "zoom") img.style.transformOrigin = `${m.x}% ${m.y}%`;
    stage.append(img);
    if (m.text) stage.append(el(`<span class="from">${esc(m.text)}</span>`));
  } else if (m.type === "clues") {
    stage.classList.add("clues");
    stage.append(el(`<ol>${m.clues.map((c, i) => `<li class="${i ? "off" : ""}">${esc(c)}</li>`).join("")}</ol>`));
  } else stage.remove();

  /* --- pistas --- */
  const hints = [];
  if (m.type === "clues") m.clues.slice(1).forEach((_, i) => hints.push(["Otra pista", () => stage.querySelectorAll("li")[i + 1].classList.remove("off")]));
  else if (m.type === "theme") hints.push(["Verlo borroso", () => stage.classList.replace("listen", "fog")]);
  if (m.type !== "clues" && x.right >= 0) hints.push(["Quitar dos", () => {
    const wrong = x.options.map((_, i) => i).filter((i) => i !== x.right && !btns[i].disabled).sort(() => Math.random() - 0.5).slice(0, 2);
    wrong.forEach((i) => { btns[i].disabled = true; btns[i].classList.add("out"); });
  }]);
  const paintFoot = () => {
    foot.innerHTML = `<span class="worth">${stars(worth)}</span>`;
    if (hints.length) {
      const b = el(`<button class="btn ghost small" title="Baja una estrella (tecla P)"><span>${hints[0][0]}</span></button>`);
      b.onclick = me.hint;
      foot.append(b);
    }
  };
  me.hint = () => { if (over || !hints.length) return; hints.shift()[1](); drop(1); paintFoot(); };

  /* --- respuesta --- */
  const finish = (ok, skipped = false) => {
    over = true;
    clearInterval(timer);
    const n = ok ? worth : 0;
    if (ctx.done(n)?.catch) { /* se guarda por detrás */ }
    node.classList.add("over");
    stage.classList.remove("fog", "blur", "zoom", "listen");
    stage.querySelectorAll("li").forEach((l) => l.classList.remove("off"));
    me.vol();
    const a = x.anime;
    foot.replaceChildren(el(`<div class="qres"><div><p class="verdict ${ok ? "ok" : "bad"}">${skipped ? "Esta no ha cargado" : ok ? ["", "¡Por los pelos!", "¡Bien!", "¡Perfecto!"][n] : "Esta vez no"} ${ok ? stars(n) : ""}</p>
      ${x.note ? `<p>${esc(x.note)}</p>` : ""}<button class="link">${esc(a.title)} · ver ficha</button></div></div>`));
    $(".link", foot).onclick = () => (a.id ? go("anime/" + a.id) : openFromAniList(a));
    const b = el(`<button class="btn primary"><span>${ctx.last ? "Ver resultado" : "Siguiente"}</span></button>`);
    me.next = () => { me.next = null; me.stop(); ctx.next(); };
    b.onclick = () => me.next?.();
    foot.append(b);
    b.focus({ preventScroll: true });
    if (b.getBoundingClientRect().bottom > innerHeight) b.scrollIntoView({ block: "end", behavior: "smooth" });
  };

  /* --- opciones --- */
  let btns = [];
  const face = (o, i, cls = "") => el(`<button class="${o.image ? "pic" : ""} ${cls}">${o.image ? `<img src="${esc(o.image)}" alt="">` : `<kbd>${i + 1}</kbd>`}<span><b>${esc(o.text)}</b>${o.sub ? `<small>${esc(o.sub)}</small>` : ""}</span></button>`);
  if (m.type === "pairs") {
    opts.classList.add("pairs");
    const L = x.left.map((o, i) => face(o, i, "l")), R = x.options.map((o, i) => face(o, i, "r"));
    let sel = null, left = 4, miss = 0;
    const choose = (b) => {
      if (over || b.disabled) return;
      if (!sel || sel.classList.contains("l") === b.classList.contains("l")) { sel?.classList.remove("sel"); sel = sel === b ? null : b; sel?.classList.add("sel"); return; }
      const [l, rr] = sel.classList.contains("l") ? [sel, b] : [b, sel];
      sel.classList.remove("sel"); sel = null;
      if (x.pairs[L.indexOf(l)] === R.indexOf(rr)) {
        [l, rr].forEach((z) => { z.disabled = true; z.classList.add("ok"); z.dataset.n = 5 - left; });
        if (!--left) finish(worth > 0);
        return;
      }
      [l, rr].forEach((z) => { z.classList.add("shake"); setTimeout(() => z.classList.remove("shake"), 400); });
      miss++;
      worth = Math.max(0, 3 - miss);
      paintWorth();
      if (miss >= 3) { // se enseñan todas
        L.forEach((z, i) => { [z, R[x.pairs[i]]].forEach((y) => { y.disabled = true; y.dataset.n = i + 1; }); });
        finish(false);
      }
    };
    [...L, ...R].forEach((b) => { b.onclick = () => choose(b); });
    const a = el('<div class="side"></div>'), b = el('<div class="side"></div>');
    a.append(...L); b.append(...R); opts.append(a, b);
  } else {
    if (x.options[0].image) opts.classList.add("pics");
    btns = x.options.map((o, i) => face(o, i));
    me.answer = (i) => {
      if (over || !btns[i] || btns[i].disabled) return;
      btns.forEach((b, j) => {
        b.disabled = true;
        if (j === x.right) b.classList.add("ok"); else if (j === i) b.classList.add("bad");
        if (x.options[j].after) $("span", b).append(el(`<small class="after">${esc(x.options[j].after)}</small>`));
      });
      finish(i === x.right);
    };
    btns.forEach((b, i) => { b.onclick = () => me.answer(i); });
    opts.append(...btns);
  }
  paintFoot();
  return me;
}

function finishDay(box, items, got, info) {
  const sum = got.reduce((a, b) => a + b, 0), max = items.length * 3, pct = sum / max;
  const line = pct === 1 ? "Perfecto. No hay más que decir." : pct >= 0.8 ? "Nivel experto: poco se te escapa." : pct >= 0.55 ? "Muy bien. Se nota que prestas atención." : pct >= 0.3 ? "No está mal. Mañana, más." : "Hoy no era tu día. Mañana, revancha.";
  const d = el(`<div class="qend"><p class="when">Reto del día</p><h1>${sum}<small> de ${max}</small></h1><p class="lead">${line}</p>
    <ul class="qlist">${items.map((x, i) => `<li><button title="${esc(x.anime.title)}"><img src="${esc(x.anime.poster)}" alt=""></button><span>${esc(GAMES[x.kind][0])}</span>${stars(got[i] ?? 0)}</li>`).join("")}</ul>
    <p class="lead">${info.streak > 1 ? `Llevas <b>${info.streak} días seguidos</b>.` : "Vuelve mañana y empieza una racha."}</p>
    <div class="actions"><button class="btn primary"><span>Copiar resultado</span></button><button class="btn ghost" data-go="reto"><span>Más minijuegos</span></button></div></div>`);
  d.querySelectorAll(".qlist button").forEach((b, i) => { b.onclick = () => { const a = items[i].anime; a.id ? go("anime/" + a.id) : openFromAniList(a); }; });
  $(".btn", d).onclick = () => {
    const sq = got.map((n) => ["⬛", "🟧", "🟨", "🟩"][n]).join("");
    copyText(`MonfiAnime · Reto del ${new Date(info.day + "T12:00").toLocaleDateString("es-ES", { day: "numeric", month: "long" })}\n${sq}\n${sum}/${max} ⭐${info.streak > 1 ? ` · racha de ${info.streak}` : ""}`, "Resultado copiado: pégalo donde quieras");
  };
  $(".qbody", box).replaceChildren(d);
}
async function copyText(text, ok) {
  try { await navigator.clipboard.writeText(text); } catch (e) { // sin permiso (iPad por http): a la antigua
    const t = el('<textarea style="position:fixed;opacity:0"></textarea>');
    t.value = text; document.body.append(t); t.select();
    const done = document.execCommand("copy"); t.remove();
    if (!done) { toast("No me deja copiar aquí", { spin: false, err: true }); hideToast(3000); return false; }
  }
  toast(ok, { spin: false }); hideToast(2500);
  return true;
}

/* ---------- resumen ---------- */
async function resumenView() {
  const seq = routeSeq;
  view.innerHTML = '<div class="empty"><div class="spin" style="margin:0 auto 12px"></div>Echando cuentas…</div>';
  const r = await api("/api/resumen");
  if (seq !== routeSeq) return;
  if (r.need) { view.replaceChildren(needBox(r)); return; }
  if (r.error) { view.replaceChildren(failBox(r.error, route)); return; }
  const N = (n) => n.toLocaleString("es-ES"), days = Math.round(r.minutes / 1440);
  const w = el('<div class="sum"></div>');
  const card = (cls, html) => { const c = el(`<section class="sc ${cls}">${html}</section>`); w.append(c); return c; };
  const open = (c, list) => c.querySelectorAll("[data-i]").forEach((b) => { b.onclick = () => go("anime/" + list[+b.dataset.i].id); });

  card("hero2", `<p class="when">Tu vida anime</p><h1><span data-n="${r.hours}">${N(r.hours)}</span> horas</h1>
    <p class="lead">${days >= 2 ? `Son <b>${N(days)} días</b> enteros viendo anime. Cero arrepentimientos.` : "Y esto no ha hecho más que empezar."}</p>
    <ul class="facts3"><li><b data-n="${r.animes}">${N(r.animes)}</b>${r.animes === 1 ? "anime" : "animes"}</li><li><b data-n="${r.episodes}">${N(r.episodes)}</b>episodios</li>${r.films ? `<li><b data-n="${r.films}">${N(r.films)}</b>${r.films === 1 ? "película" : "películas"}</li>` : ""}</ul>`);
  if (r.top.length) open(card("podium", `<p class="t">Lo mejor que has visto</p><div class="pod">${r.top.map((a, i) => `<button data-i="${i}"><img src="${esc(a.poster)}" alt="" loading="lazy"><b>${note(a.score)}</b><span>${esc(a.title)}</span></button>`).join("")}</div>`), r.top);
  if (r.soul) card("soul", `<p class="t">Eres…</p><h2>${esc(r.soul.name)}</h2><p>${esc(r.soul.text)}</p><p class="hint">Ves mucho más ${esc(r.soul.genre)} de lo normal.</p>`);
  if (r.genres.length) card("bars", `<p class="t">Lo que más ves</p>${r.genres.map((g) => `<div class="gb"><span>${esc(g.name)}</span><i><u style="--w:${Math.round(100 * g.n / r.genres[0].n)}%"></u></i><b>${g.pct} %</b></div>`).join("")}`);
  if (r.mean != null && r.rated >= 5) {
    const top = Math.max(...r.spread), gap = r.world_gap;
    card("marks2", `<p class="t">Tus notas</p><h2>${note(r.mean.toFixed(1))} <small>de media</small></h2>
      <div class="hist" role="img" aria-label="Cuántos animes tienen cada nota">${r.spread.map((n, i) => `<div title="${plural(n, "anime", "animes")} con un ${i === 9 ? "9 o 10" : i}"><i style="--h:${top ? Math.round(100 * n / top) : 0}%"></i>${i}</div>`).join("")}</div>
      <p>${gap == null || Math.abs(gap) < 0.2 ? "Puntúas casi igual que el resto del mundo." : gap < 0 ? `Pones <b>${note(Math.abs(gap).toFixed(1))} menos</b> que el resto del mundo. Contigo hay que ganárselo.` : `Pones <b>${note(gap.toFixed(1))} más</b> que el resto del mundo. Qué buen corazón.`}</p>`);
  }
  const duel = [r.love && ["Tu tesoro escondido", r.love, "A ti te encantó; el resto le da un"], r.hate && [r.hate.world >= 7.5 ? "No entiendes el hype" : "No te convenció", r.hate, r.hate.world >= 7.5 ? "Todos lo adoran: la media es un" : "El resto le da un"]].filter(Boolean);
  for (const [t, a, txt] of duel) open(card("duel", `<p class="t">${t}</p><button data-i="0"><img src="${esc(a.poster)}" alt="" loading="lazy"></button><div><h3>${esc(a.title)}</h3><p>Le pusiste un <b>${note(a.score)}</b>. ${txt} ${note(a.world.toFixed(1))}.</p></div>`), [a]);
  if (r.voices.length) {
    const c = card("voices2", `<p class="t">Las voces que más has oído</p>${r.voices.map((v, i) => `<button data-v="${i}">${v.image ? `<img src="${esc(v.image)}" alt="" loading="lazy">` : ""}<div><b>${esc(v.name)}</b><span>En ${v.n} historias</span><small>${esc(v.roles.join(", "))}</small></div></button>`).join("")}`);
    c.querySelectorAll("[data-v]").forEach((b) => { b.onclick = () => openActor(r.voices[+b.dataset.v]); });
  }
  if (r.studios.length) card("studios2", `<p class="t">Tus estudios</p>${r.studios.map((s) => `<div><div class="fan">${s.posters.slice(0, 3).map((p) => `<img src="${esc(p)}" alt="" loading="lazy">`).join("")}</div><b>${esc(s.name)}</b><span>${plural(s.n, "anime", "animes")}</span></div>`).join("")}`);
  if (r.years.length > 2) {
    const top = Math.max(...r.years.map((y) => y.n)), best = r.years.find((y) => y.n === top);
    open(card("years", `<p class="t">De qué época son</p><div class="yb" role="img" aria-label="Animes por año de estreno">${r.years.map((y) => `<i title="${y.y}: ${y.n}" style="--h:${Math.round(100 * y.n / top)}%" class="${y === best ? "peak" : ""}"></i>`).join("")}</div>
      <div class="yl"><span>${r.years[0].y}</span><span>${r.years.at(-1).y}</span></div><p>Tu mejor cosecha es la de <b>${best.y}</b>, con ${plural(best.n, "anime", "animes")}.${r.oldest ? ` El más antiguo, <button class="link" data-i="0">${esc(r.oldest.title)}</button> (${r.oldest.year}).` : ""}</p>`), [r.oldest]);
  }
  if (r.longest && r.longest.n >= 50) open(card("duel", `<p class="t">Tu maratón</p><button data-i="0"><img src="${esc(r.longest.poster)}" alt="" loading="lazy"></button><div><h3>${esc(r.longest.title)}</h3><p><b>${N(r.longest.n)} episodios</b> de una misma serie. Respeto.</p></div>`), [r.longest]);
  const end = el(`<div class="actions sumacts"><button class="btn primary"><span>Guardar como imagen</span></button><button class="btn ghost" data-go="reto"><span>Ponte a prueba</span></button></div>`);
  $(".btn", end).onclick = async (e) => {
    const b = e.currentTarget; b.disabled = true;
    try { await saveSummary(r); } catch (err) { toast("No he podido crear la imagen", { spin: false, err: true }); hideToast(4000); }
    b.disabled = false;
  };
  view.replaceChildren(w, end);
  // Las cifras suben y las barras crecen al aparecer.
  const io = new IntersectionObserver((es) => es.forEach((x) => { if (x.isIntersecting) { x.target.classList.add("in"); io.unobserve(x.target); } }), { threshold: 0.25 });
  w.querySelectorAll(".sc").forEach((c) => io.observe(c));
  if (!matchMedia("(prefers-reduced-motion:reduce)").matches) {
    const t0 = performance.now(), nums = [...w.querySelectorAll("[data-n]")];
    const tick = (t) => {
      const k = Math.min(1, (t - t0) / 1100), e = 1 - (1 - k) ** 3;
      nums.forEach((x) => { x.textContent = N(Math.round(+x.dataset.n * e)); });
      if (k < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }
}
/* Imagen vertical para compartir (1080×1350). */
async function saveSummary(r) {
  const W = 1080, H = 1350, c = document.createElement("canvas"), g = c.getContext("2d");
  c.width = W; c.height = H;
  const img = (u) => new Promise((ok) => { const i = new Image(); i.onload = () => ok(i); i.onerror = () => ok(null); i.src = u; });
  const top = r.top.slice(0, 5);
  const [logo, ...pics] = await Promise.all([img("/app/icon-512.png"), ...top.map((a) => img("/api/img?u=" + encodeURIComponent(a.poster)))]);
  await Promise.all([document.fonts.load("80px Anton"), document.fonts.load('600 32px "Barlow Semi Condensed"')]).catch(() => {});
  const bg = g.createLinearGradient(0, 0, W, H);
  bg.addColorStop(0, "#241638"); bg.addColorStop(0.55, "#130d1e"); bg.addColorStop(1, "#0f0b16");
  g.fillStyle = bg; g.fillRect(0, 0, W, H);
  const T = (s, x, y, font, col, al = "left", max = 0) => { g.font = font; g.fillStyle = col; g.textAlign = al; let t = String(s); if (max) while (g.measureText(t).width > max && t.length > 2) t = t.slice(0, -2).trimEnd() + "…"; g.fillText(t, x, y); };
  const H1 = (n) => `${n}px Anton, Impact, sans-serif`, P = (n, w = 600) => `${w} ${n}px "Barlow Semi Condensed", sans-serif`;
  const box = (x, y, w, h, rad) => { g.beginPath(); g.roundRect(x, y, w, h, rad); };
  if (logo) g.drawImage(logo, 80, 74, 84, 84);
  T("MONFIANIME", 186, 132, H1(42), "#f5f1fa");
  T(r.hours.toLocaleString("es-ES"), 74, 372, H1(196), "#f5f1fa");
  const wn = g.measureText(r.hours.toLocaleString("es-ES")).width;
  T("horas de anime", 96 + wn, 372, H1(54), "#d6c6fa");
  T([plural(r.animes, "anime", "animes"), plural(r.episodes, "episodio", "episodios"), r.mean != null ? `nota media ${note(r.mean.toFixed(1))}` : ""].filter(Boolean).join("   ·   "), 80, 436, P(34), "#a59ab8");
  let y = 500;
  if (r.soul) {
    g.fillStyle = "rgba(155,114,232,.16)"; box(80, y, W - 160, 136, 28); g.fill();
    T(r.soul.name, 116, y + 64, H1(46), "#fff"); T(r.soul.text, 116, y + 106, P(29, 500), "#d6c6fa", "left", W - 232);
    y += 190;
  }
  if (top.length) {
    T("Lo mejor que he visto", 80, y + 10, P(32, 700), "#a59ab8");
    const gap = 20, w = (W - 160 - gap * 4) / 5, h = w * 1.45;
    top.forEach((a, i) => {
      const x = 80 + i * (w + gap), t = y + 40;
      g.save(); box(x, t, w, h, 16); g.clip();
      g.fillStyle = "#2e2540"; g.fillRect(x, t, w, h);
      if (pics[i]) { const s = Math.max(w / pics[i].width, h / pics[i].height); g.drawImage(pics[i], x + (w - pics[i].width * s) / 2, t + (h - pics[i].height * s) / 2, pics[i].width * s, pics[i].height * s); }
      g.restore();
      T(a.score == null ? "" : note(a.score), x, t + h + 42, H1(34), "#fff");
      T(a.title, x, t + h + 74, P(23), "#a59ab8", "left", w);
    });
    y += 40 + h + 130;
  }
  r.genres.slice(0, 4).forEach((x, i) => {
    const yy = y + i * 50;
    T(x.name[0].toUpperCase() + x.name.slice(1), 80, yy, P(30), "#f5f1fa", "left", 290);
    g.fillStyle = "#2a2138"; box(390, yy - 20, 520, 16, 8); g.fill();
    g.fillStyle = "#9b72e8"; box(390, yy - 20, Math.max(16, 520 * x.n / r.genres[0].n), 16, 8); g.fill();
    T(x.pct + " %", W - 80, yy, P(30), "#d6c6fa", "right");
  });
  const blob = await new Promise((ok) => c.toBlob(ok, "image/png"));
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = "MonfiAnime - mi resumen.png";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 20000);
  toast("Imagen guardada en Descargas", { spin: false }); hideToast(3000);
}

/* ---------- «Algo falla» ---------- */
async function openReport() {
  if (REMOTE) return;
  closeDrawer();
  hideToast(0);
  showSheet('<h3>Algo falla</h3><div class="sstate"><div class="spin"></div><div><b>Mirando qué pasa…</b><span>Tu cuenta, internet, el reproductor y los buscadores</span></div></div>');
  let r;
  try { r = await api("/api/report", {}); if (!r.checks) throw 0; } catch (e) {
    showSheet(`<h3>MonfiAnime no contesta</h3><p>Reinícialo desde el menú Inicio con «Reiniciar MonfiAnime». Si sigue igual, reinicia el PC.</p><div class="sacts"><button class="btn primary" id="sRetry"><span>Volver a mirar</span></button><button class="btn ghost" id="sClose"><span>Cerrar</span></button></div>`);
    $("#sRetry").onclick = openReport; $("#sClose").onclick = hideSheet;
    return;
  }
  if (sheet.hidden) return;
  const bad = r.checks.filter((x) => x.ok === false), meh = r.checks.filter((x) => x.ok == null), fine = r.checks.filter((x) => x.ok);
  const line = (x) => `<li class="${x.ok === false ? "bad" : x.ok ? "ok" : "meh"}"><i></i><div><b>${esc(x.name)}</b><span>${esc(x.text)}</span></div>${x.fix === "setup" ? '<button class="btn ghost small" data-fix><span>Arreglar</span></button>' : ""}</li>`;
  showSheet(`<h3>${bad.length ? "Ya sé qué pasa" : meh.length ? "Casi todo va bien" : "Todo parece estar bien"}</h3>
    <ul class="checks">${[...bad, ...meh].map(line).join("")}${fine.length ? `<li class="ok"><i></i><div><span>${fine.length === r.checks.length ? "Todo en orden" : "Bien"}: ${esc(fine.map((x) => x.name.replace(/ \(.*/, "")).join(", "))}</span></div></li>` : ""}</ul>
    <p>${bad.length ? "Si aun así no lo arreglas, copia" : "Si algo sigue sin ir, copia"} el informe y pégaselo por WhatsApp o Discord a quien te ayude. No lleva claves ni nada tuyo.</p>
    <div class="sacts"><button class="btn primary" id="sCopy"><span>Copiar informe</span></button><button class="btn ghost" id="sRestart"><span>Reiniciar MonfiAnime</span></button><button class="btn ghost" id="sClose"><span>Cerrar</span></button></div>
    <details class="hint"><summary>Ver el informe</summary><pre></pre></details>`);
  $("#sbox pre").textContent = r.report;
  $("#sCopy").onclick = async () => { if (await copyText(r.report, "Informe copiado. Pégalo en el chat")) $("#sCopy span").textContent = "Copiado ✓"; };
  $("#sRestart").onclick = () => { hideSheet(); restartApp(); };
  $("#sClose").onclick = hideSheet;
  $("#sbox").querySelectorAll("[data-fix]").forEach((b) => { b.onclick = () => { hideSheet(); go("setup"); }; });
}
/* Los fallos de la propia ventana van al registro, para que salgan en el informe. */
const told = new Set();
function tell(where, e) {
  const error = String(e?.stack || e?.message || e).slice(0, 400);
  if (e?.net || told.has(error) || told.size > 20) return;
  told.add(error);
  api("/api/report/client", { where, error }).catch(() => {});
}
addEventListener("error", (e) => { if (e.error) tell(location.hash, e.error); });
addEventListener("unhandledrejection", (e) => { tell(location.hash, e.reason); });
