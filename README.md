# MonfiAnime

Buscas un anime, pulsas **Ver** y se abre en MPV con **subtítulos en español**: los que ya trae el
vídeo, unos de OpenSubtitles sincronizados automáticamente o, si no existen, una traducción del
inglés hecha por una **IA en tu propio PC**. También funciona como addon de Stremio.

- Busca en **Nyaa** y **nekoBT** a la vez, filtra el episodio exacto y ordena por subs en español,
  resolución y disponibilidad inmediata.
- Reproduce al momento a través de tu cuenta de **TorBox** o **Real-Debrid** (nada se descarga a tu disco).
- Prepara el **siguiente episodio** (enlace y subtítulos) mientras ves el actual.
- Opción de **audio en español** primero, castellano o latino.
- "Seguir viendo", novedades de la temporada, tendencias y géneros (AniList).
- Se actualiza sola desde la app sin tocar tus cuentas ni tu historial.

Uso personal. Cada persona usa **su propia cuenta** de debrid: no compartas la tuya
(Real-Debrid banea cuentas usadas desde varias IPs).

MonfiAnime no aloja ni distribuye contenido: solo busca en índices públicos y reproduce a través
de tu servicio debrid. Tú eres responsable de lo que ves y de cumplir las leyes de tu país.

## Requisitos

- **Windows 10 u 11** y conexión a internet (cuanto más rápida, antes salen los subs traducidos).
- Una cuenta de pago de **TorBox** (recomendado) o **Real-Debrid**; puedes poner las dos.
- Opcional: una gráfica **NVIDIA** para traducir con IA (ver abajo), y una cuenta gratuita de
  [OpenSubtitles](https://www.opensubtitles.com) para subtítulos hechos por personas.

### ¿TorBox o Real-Debrid?

Desde 2026 Real-Debrid bloquea por el nombre del fichero casi todos los releases de anime
"WEB-DL", que son la mayoría. TorBox no: en las pruebas, un episodio con 31 torrents tenía 1
reproducible con Real-Debrid y 30 con TorBox. Si solo vas a pagar uno, que sea **TorBox**
(plan **Essential** o superior: los planes más baratos no incluyen el acceso que usa la app).
Con los dos, MonfiAnime usa Real-Debrid primero y TorBox para lo que Real-Debrid no puede servir.

### La IA de traducción

Cuando un episodio no tiene subtítulos en español, MonfiAnime saca los subtítulos en inglés del
propio vídeo y los traduce con **Gemma 4** (modelo abierto de Google) usando
[Ollama](https://ollama.com), todo en tu PC: gratis, sin cuentas y sin enviar nada fuera. El
asistente elige el modelo según la memoria (VRAM) de tu gráfica:

| Gráfica NVIDIA | Modelo | Qué esperar |
|---|---|---|
| 14 GB o más (RTX 4070 Ti Super, 4080, 5060 Ti 16 GB, 5070 Ti, 5080, 3090, 4090…) | `gemma4:12b` (~8 GB) | La mejor calidad; traduce varios trozos a la vez |
| 6 a 12 GB (RTX 3060, 4060, 5060, 3070, 4070, 4060 portátil…) | `gemma4:e4b` | Buena calidad, algo más lento (un trozo cada vez) |
| Menos de 6 GB, AMD, Intel o sin gráfica | — | Sin IA local: usa DeepL (abajo) |

**Cuánto tarda.** Para traducir, primero hay que leer el vídeo entero (los subtítulos van repartidos
por todo el fichero), así que el tiempo depende sobre todo de **tu conexión y del tamaño del
episodio**: con fibra, un episodio 1080p tarda en torno a **1-2 minutos** en tener los subtítulos
listos, y la IA solo se lleva una parte de ese tiempo. Mientras, MPV espera en pausa con el progreso
en pantalla (o pulsa espacio para empezar ya en inglés: los subtítulos en español entran solos al
terminar). El **siguiente episodio** se prepara mientras ves el actual, así que normalmente ya
está listo cuando llegas. Lo que ya se ha traducido se guarda y no se repite.

Las traducciones son buenas pero no perfectas: nombres propios, juegos de palabras y canciones
pueden salir raros. Si un episodio tiene subtítulos en español hechos por personas, siempre se usan
esos primero.

**Sin gráfica NVIDIA**: con una clave gratuita de [DeepL](https://www.deepl.com/pro-api) (1 millón de
caracteres en total, unos 75 episodios) se traduce en la nube. Puedes poner las dos: si la IA local
falla, usa DeepL.

## Instalación

1. En GitHub, botón verde **Code → Download ZIP**. Descomprímelo donde quieras.
2. Doble clic en **`Instalar MonfiAnime.bat`**. Instala lo que falte (Python, ffmpeg…), copia el
   programa a `C:\Users\<tú>\MonfiAnime` y crea el acceso directo **MonfiAnime** en el escritorio.
3. Se abre la app con el **asistente**: comprueba tu PC, te pide tu clave de TorBox
   ([torbox.app/settings](https://torbox.app/settings)) o tu token de Real-Debrid
   ([real-debrid.com/apitoken](https://real-debrid.com/apitoken)), instala MPV si no lo tienes y
   descarga la IA que cabe en tu gráfica. Al terminar, ya puedes ver anime.

Ya puedes borrar el ZIP y la carpeta descomprimida.

**¿Ya tienes MPV con tu configuración?** No se toca: MonfiAnime abre MPV con su propio perfil
(basado en MPV Anime Build) solo cuando lo lanzas desde la app.

## Uso

Abre el acceso directo **MonfiAnime**, busca un anime y pulsa **Ver episodio N**: elige solo el
mejor torrent y lo abre. Si quieres elegir tú, pulsa el episodio para ver la lista completa
(**★ automático** marca el que elegiría la app):

- **ES** subtítulos en español según el nombre, **ES ✓** comprobados dentro del vídeo,
  **MULTI-SUBS** varios idiomas, **AUDIO ES** doblado al español.
- El punto de color dice si está listo al momento en tu debrid (pasa el ratón por encima); los
  que no se pueden reproducir salen apagados al final.

En ⚙ **Opciones**: resolución máxima (hasta 4K) y mínima, prioridad (español primero o máxima
calidad), castellano o latino, audio en español primero, traductor, esperar a los subtítulos,
packs y tamaño máximo.

**Atajos de subtítulos en MPV** (lo que ajustes se recuerda para los siguientes episodios):

| Tecla | Qué hace |
|---|---|
| `Alt+↑` / `Alt+↓` | Tamaño de los subtítulos |
| `Ctrl+↑` / `Ctrl+↓` | Subir o bajar los subtítulos |
| `[` / `]` | Adelantar o retrasar los subtítulos 0,1 s |
| `Alt+F` | Forzar tu estilo en subtítulos con estilo propio (.ass) |
| `Alt+0` | Volver a los valores por defecto |

La app y la IA solo están encendidas mientras la ventana está abierta. Lo único que arranca con
Windows es un servidor ligero (lo necesita Stremio); para quitarlo: `scripts\uninstall-autostart.ps1`.

**Stremio** (PC): Addons → pega `http://127.0.0.1:7000/manifest.json` → Instalar. Usa el addon
*Anime Kitsu* para el catálogo.

## Actualizaciones

Al abrir la app, MonfiAnime mira si hay una versión nueva y te avisa con las novedades; también en
**Opciones → Actualizaciones**. Actualizar no toca tus cuentas, opciones ni tu "Seguir viendo".

## Llevarlo a otro PC tuyo (con todo igual)

1. En el PC donde ya lo tienes, ejecuta **`Preparar para otro PC.bat`**. Crea en el escritorio la carpeta
   *MonfiAnime para otro PC* con el programa, tu MPV con toda su configuración, tus opciones y tu
   historial (y tus claves, solo si lo confirmas).
2. Cópiala al otro PC y ejecuta **`Instalar MonfiAnime.bat`** desde ella.

No uses los dos PCs a la vez con la misma cuenta de debrid desde redes distintas.

## Vistos y «Para ti»

- **Vistos** (el ✓ de arriba): lo que has terminado, con tu nota del 0 al 10. Con **Pegar mi lista** apuntas de golpe lo que ya habías visto: un anime por línea y, si quieres, la nota detrás de un guion. Si tienes la lista en ChatGPT, Claude u otra IA, hay un botón con las instrucciones para que te la pase en ese formato.
- **Para ti** (el botón morado): un feed sin fin hecho con lo que has visto. Openings y endings, adivina el opening, actores de voz que repiten, recomendaciones según tus notas, secuelas que te faltan y novedades de tu estilo. Se mueve con la rueda o las flechas, M silencia y 1-4 responden. Hacen falta al menos 5 animes vistos. Los openings son de [AnimeThemes](https://animethemes.moe) y los datos de [AniList](https://anilist.co).

## Tu perfil en varios PCs (opcional, en pruebas)

De momento solo está abierto para quien lo prueba; llegará a todos en una próxima actualización.

En **Opciones → Tu perfil en varios PCs** pulsa «Conectar con Google Drive» y elige tu cuenta. Hazlo en cada PC con la misma cuenta y tu «Seguir viendo» y tus pendientes serán los mismos en todos. No hay que instalar nada y ocupa unos pocos KB. MonfiAnime solo ve su propia carpeta oculta, no el resto de tu Drive ([privacidad](PRIVACIDAD.md)). Las claves y las opciones no se copian.

## Problemas frecuentes

- **No sale ningún torrent reproducible**: con solo Real-Debrid es normal en series recientes
  (bloqueos por nombre); TorBox lo soluciona casi siempre.
- **"IA cargando" mucho rato**: la primera vez descarga el modelo (varios GB). Si sigue, reinicia
  desde **Opciones → Reiniciar MonfiAnime**.
- **Los subtítulos van desfasados**: `[` y `]` en MPV; si pasa siempre con un release, prueba otro
  de la lista.
- Los registros están en la carpeta `logs` de la instalación.

## Licencia

MIT (ver `LICENSE`). El perfil de MPV de `mpv/` viene de
[MPV Anime Build](https://github.com/Chinna95P/mpv-anime-build) (MIT). MonfiAnime no está afiliado
a Real-Debrid, TorBox, Nyaa, nekoBT, Kitsu, AniList, OpenSubtitles, DeepL, Google ni Ollama.
