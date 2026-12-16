# MonfiAnime

Buscas un anime, pulsas **Ver** y se abre en MPV con subtítulos en español: los que trae el
vídeo, unos de OpenSubtitles sincronizados o una traducción hecha por una IA en tu propio PC.
También funciona como addon de Stremio.

Uso personal. Cada persona usa **su propia cuenta** de Real-Debrid o TorBox: no compartas la tuya
(Real-Debrid banea cuentas usadas desde varias IPs).

MonfiAnime no aloja ni distribuye contenido: solo busca en índices públicos y reproduce a través
de tu servicio debrid. Tú eres responsable de lo que ves y de cumplir las leyes de tu país.

## Requisitos

- Windows 10 u 11 y conexión a internet.
- Una cuenta **premium** de [Real-Debrid](https://real-debrid.com) o [TorBox](https://torbox.app).
- Para traducir con IA en tu PC: una gráfica **NVIDIA con 6 GB de VRAM o más** (con 14 GB o más,
  el modelo grande, de más calidad). Sin ella se puede traducir con DeepL (gratis hasta 1 millón
  de caracteres, ~75 episodios).
- Opcional: cuenta gratuita de [OpenSubtitles](https://www.opensubtitles.com) (subtítulos hechos por personas).

## Instalación

1. En GitHub, botón verde **Code → Download ZIP**. Descomprímelo donde quieras.
2. Doble clic en **`Instalar MonfiAnime.bat`**. Instala lo que falte (Python, ffmpeg…), copia el
   programa a `C:\Users\<tú>\MonfiAnime` y crea el acceso directo **MonfiAnime** en el escritorio.
3. Se abre la app con el **asistente**: comprueba tu PC, te pide el token de Real-Debrid
   ([real-debrid.com/apitoken](https://real-debrid.com/apitoken)), instala MPV si no tienes y
   descarga la IA que cabe en tu gráfica. Al terminar, ya puedes ver anime.

Ya puedes borrar el ZIP y la carpeta descomprimida.

## Llevarlo a otro PC tuyo (con todo igual)

1. En el PC donde ya lo tienes, ejecuta **`Preparar para otro PC.bat`**. Crea en el escritorio la carpeta
   *MonfiAnime para otro PC* con el programa, tu MPV con toda su configuración, tus opciones y tu
   historial (y tus claves, solo si lo confirmas).
2. Cópiala al otro PC y ejecuta **`Instalar MonfiAnime.bat`** desde ella.

No uses las dos a la vez con la misma cuenta de Real-Debrid desde redes distintas.

## Actualizaciones

Al abrir la app, MonfiAnime mira si hay una versión nueva y te avisa con las novedades; también en
**Opciones → Actualizaciones**. Actualizar no toca tus cuentas, opciones ni tu "Seguir viendo".

## Uso

- **App**: acceso directo *MonfiAnime*. La app y la IA solo están encendidas mientras la ventana
  está abierta. En ⚙ **Opciones**: resolución máxima (hasta 4K), prioridad (español primero o máxima
  calidad), castellano/latino, traductor, packs y tamaño máximo.
- **Stremio** (PC): Addons → pega `http://127.0.0.1:7000/manifest.json` → Instalar. Usa el addon
  *Anime Kitsu* para el catálogo.

Lo único que arranca con Windows es un servidor ligero (lo necesita Stremio). Para quitarlo:
`scripts\uninstall-autostart.ps1`.

## Licencia

MIT (ver `LICENSE`). El perfil de MPV de `mpv/` viene de
[MPV Anime Build](https://github.com/Chinna95P/mpv-anime-build) (MIT). MonfiAnime no está afiliado
a Real-Debrid, TorBox, Nyaa, nekoBT, Kitsu, AniList, OpenSubtitles ni DeepL.
