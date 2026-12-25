/* La entrada: aparece el logo, la figura entra corriendo desde fuera de la pantalla, salta y se
 * sienta en la M. Un solo movimiento continuo, calculado fotograma a fotograma.
 * `splashReady` se cumple cuando ya está sentada: app.js espera a eso para pintar la portada, que
 * si no da tirones justo durante la carrera. */
const splashReady = (() => {
  "use strict";
  const box = document.getElementById("splash");
  const calm = matchMedia("(prefers-reduced-motion:reduce)").matches;
  if (!box || calm || document.documentElement.classList.contains("nosplash")) { box?.remove(); return Promise.resolve(); }

  // Segundos.
  const RUN = 0.35, JUMP = 1.3, LAND = 1.78, NAME = 1.7, SIT = 2.2, OUT = 2.6;
  const q = (s) => [...box.querySelectorAll(s)];
  const [mark, tile, em, who, root, head, sc1, sc2] = [".mark", ".tile", ".em", ".who1", ".b-root", ".b-head", ".sc1", ".sc2"].map((s) => q(s)[0]);
  const bodies = q(".b-body");
  // Giro de cada pieza en los cuatro tiempos de una zancada, y recogida en el aire.
  // Sentada, todos los giros son 0: es el logo exacto.
  const LIMBS = [
    [".b-nt", [163, 123, 83, 128], 46], [".b-ns", [-96, -70, -106, -128], -62],
    [".b-ft", [36, 81, 116, 76], 52], [".b-fs", [-51, -76, -41, -14], -50],
    [".b-nu", [-8, 32, 72, 32], 78], [".b-nf", [7, 7, 7, 7], -24],
    [".b-fu", [17, -23, -63, -23], -58], [".b-ff", [-57, -57, -57, -57], -38],
  ].map(([s, run, air]) => ({ el: q(s)[0], run, air }));

  const clamp = (v) => Math.min(1, Math.max(0, v));
  const smooth = (v) => { v = clamp(v); return v * v * (3 - 2 * v); };
  const out = (v) => 1 - (1 - clamp(v)) ** 3;
  const mix = (a, b, k) => a + (b - a) * k;
  // Curva suave que pasa por los cuatro tiempos y vuelve al primero.
  function stride(p, f) {
    const i = Math.floor(f), u = f - i, at = (n) => p[(((i + n) % 4) + 4) % 4];
    const [a, b, c, d] = [at(-1), at(0), at(1), at(2)];
    return b + 0.5 * u * (c - a + u * (2 * a - 5 * b + 4 * c - d + u * (3 * (b - c) + d - a)));
  }
  // Rebote que se apaga después de aterrizar.
  const settle = (t) => (t < LAND ? 0 : Math.exp(-(t - LAND) * 9) * Math.sin((t - LAND) * 17));

  // Lo que hay desde su sitio en la M hasta el borde izquierdo, en unidades del dibujo.
  let far = 0;
  function measure() {
    const r = mark.getBoundingClientRect();
    far = (r.left + r.width) / ((r.width / 320) * 0.46) + 80;
  }

  function pose(t) {
    const a = out(t / 0.5);
    tile.style.opacity = a;
    tile.style.transform = `scale(${mix(0.86, 1, a)})`;
    em.style.transform = `translateY(${mix(190, 0, out((t - 0.12) / 0.55))}px)`;

    // Velocidad constante corriendo; en el salto va frenando hasta pararse en su sitio.
    const air = JUMP - RUN, fly = LAND - JUMP;
    const v = far / (air + fly / 2);
    const s = clamp((t - JUMP) / fly);
    const x = t < JUMP ? -far + v * (t - RUN) : (-v * fly * (1 - s) ** 2) / 2;
    const steps = Math.max(0, t - RUN) * 12.6; // cuatro por zancada
    const bob = 5 * Math.cos(steps * Math.PI);
    const y = mix(-99 + bob, 0, s) - 640 * s * (1 - s) * (1 - 0.3 * s);
    const sway = settle(t);
    who.style.opacity = t < RUN ? 0 : 1;
    root.style.transform = `translate(${x.toFixed(2)}px,${(y + 5 * sway).toFixed(2)}px) scaleY(${(1 - 0.06 * sway).toFixed(4)})`;
    mark.style.transform = `translateY(${(5 * sway).toFixed(2)}px)`;

    // Corriendo → recogida en el aire → sentada.
    const up = smooth(s / 0.5), sit = smooth((s - 0.42) / 0.58);
    const turn = (el, run, mid, extra) => { el.style.transform = `rotate(${(mix(mix(run, mid, up), 0, sit) + extra).toFixed(2)}deg)`; };
    const f = Math.min(steps, (JUMP - RUN) * 12.6 + s * 1.2); // en el aire casi se para la zancada
    for (const l of LIMBS) turn(l.el, stride(l.run, f), l.air, 2.5 * sway);
    for (const b of bodies) turn(b, 14, 10, 4 * sway);
    turn(head, -8, -6, -3 * sway);
    // La bufanda ondea con la carrera y se va calmando.
    const wind = 1 - smooth((t - LAND) / 0.8);
    sc1.style.transform = `rotate(${(5 * wind * Math.sin(t * 15)).toFixed(2)}deg)`;
    sc2.style.transform = `rotate(${(6 * wind * Math.sin(t * 18 + 1)).toFixed(2)}deg)`;
    // Clara sobre el fondo oscuro; al llegar al logo, del color del logo.
    const k = smooth((s - 0.5) / 0.4);
    who.style.fill = `rgb(${mix(233, 18, k)},${mix(222, 11, k)},${mix(255, 31, k)})`;
    box.classList.toggle("named", t >= NAME);
  }

  return new Promise((ready) => {
    let t = 0, last = 0, done = false;
    const leave = () => {
      if (done) return;
      done = true;
      ready();
      box.classList.add("out");
      setTimeout(() => box.remove(), 600);
    };
    box.onclick = leave; // un clic la salta
    const tick = (now) => {
      if (done) return;
      // Si el PC se atasca, va un pelín más lenta en vez de dar un salto.
      t += Math.min(0.034, (now - last) / 1000);
      last = now;
      pose(t);
      if (t >= SIT) ready();
      if (t >= OUT) { leave(); return; }
      requestAnimationFrame(tick);
    };
    const start = () => { measure(); requestAnimationFrame((now) => { last = now; tick(now); }); };
    // Con la letra ya cargada y la ventana abierta del todo.
    const font = document.fonts.load('600 16px "Barlow Semi Condensed"').catch(() => {});
    Promise.race([font, new Promise((r) => setTimeout(r, 400))]).then(() => setTimeout(start, 120));
    addEventListener("resize", measure);
    setTimeout(leave, 6000); // la ventana estaba tapada o algo falló: que no se quede ahí
    box.pose = (x) => { done = true; measure(); pose(x); }; // para las pruebas
  });
})();
