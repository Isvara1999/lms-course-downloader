# LMS Course Downloader

[![tests](https://github.com/Isvara1999/lms-course-downloader/actions/workflows/tests.yml/badge.svg)](https://github.com/Isvara1999/lms-course-downloader/actions/workflows/tests.yml)
[![Licencia: MIT](https://img.shields.io/badge/licencia-MIT-green.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/)

**Español** | [English](README.en.md)

Herramienta local para descargar de forma ordenada el material de un curso de **Canvas LMS** (PDFs, archivos de
módulos, lecturas enlazadas) y guardar como PDF los artículos web que el curso enlaza, con una interfaz que muestra
el progreso en vivo y explica **por qué** falla cada archivo que no se pudo bajar.

> **Aviso.** Proyecto personal e independiente: no tiene ninguna afiliación con Instructure (Canvas) ni con ninguna
> institución educativa. Está pensado para uso **personal y educativo, con tu propia cuenta**. Eres responsable de
> cumplir los términos de uso de tu institución y de los sitios que visites, y de respetar los derechos de autor del
> material: no lo redistribuyas. El software se ofrece "tal cual", sin garantía (ver licencia).

## Contexto

Lo hice para tener todo el material de mis cursos **ordenado y listo para trabajar con IA**. Con los archivos en
carpetas claras puedo subirlos a herramientas como NotebookLM y hacerles consultas, crear mapas conceptuales,
podcasts y audios, o pedir resúmenes y ejemplos. La idea es que el material deje de ser solo texto para leer: que se
adapte a mis necesidades y a cómo aprendo yo, y que sea más dinámico y accesible, sobre todo al estudiar y al hacer
trabajos prácticos.

También lo pensé para mis compañeros: para poder llevar el contenido a casos reales y probar cómo lo aplicarían en la
práctica, asistidos por IA, y no solo estudiar textos para aprobar un examen.

**Mi rol:** definí el problema y los requisitos, tomé las decisiones de diseño (qué va en el núcleo y qué en
adaptadores, qué no incluir por privacidad y términos de uso) y revisé y probé el resultado con mis propios cursos.

**Uso de IA:** lo construí con asistencia de Claude (IA), que redactó gran parte del código y de las pruebas bajo mi
dirección. Los commits lo reflejan con la línea `Co-Authored-By`.

> Antes de subir material de un curso a una herramienta de IA, comprueba que tu institución y los derechos de autor lo
> permiten.

## Vista previa

<p align="center">
  <img src="docs/demo.gif" alt="Recorrido de la demo: conectar, elegir un curso, ver el progreso, los enlaces clasificados y los errores explicados" width="640">
</p>
<p align="center">
  <img src="docs/captura-materias.png" alt="Lista de materias tras conectar" width="620">
</p>
<p align="center">
  <img src="docs/captura-descarga.png" alt="Progreso de la descarga, enlaces clasificados y errores explicados" width="520">
</p>

*Capturas y GIF de la [demo](#probar-la-demo-sin-cuenta) con un Canvas simulado y datos inventados.* Al final de cada
descarga la app muestra qué se bajó, cómo clasificó cada enlace (video, artículo guardado como PDF, recuperado de una
copia archivada, bloqueado…) y, para cada archivo que falló, **de dónde salió y por qué falló**.

## Qué hace

- **Descubre el contenido en paralelo**: módulos, páginas (con paginación), archivos y enlaces, con reintentos
  automáticos y respeto del límite de velocidad de Canvas.
- **Descarga segura**: escribe a un archivo temporal y valida antes de guardar (rechaza páginas de error disfrazadas
  de PDF, archivos vacíos y descargas cortadas). Un corte de red nunca deja un archivo a medias.
- **Memoria entre corridas** (SQLite): no repite descargas, repara archivos dañados y avisa
  *"este archivo antes se descargaba bien y ahora falla"* (probablemente lo dieron de baja).
- **Lecturas web y videos**: los artículos se guardan como PDF (con Chrome/Edge ya instalado), los videos y
  carpetas de Drive quedan como enlaces, y todo se resume en un `Enlaces de lecturas.md`.
- **Rescate de lo que falló**: como último recurso recupera una copia de la **Wayback Machine** cuando el sitio
  original ya no tiene el archivo (la [demo](#probar-la-demo-sin-cuenta) incluye un ejemplo que puedes reproducir).
- **Sin token**: autenticación con tu sesión del navegador mediante una extensión propia que envía las cookies
  **solo a `localhost`** (también acepta un token de API opcional).

## Arquitectura

```mermaid
flowchart LR
    Ext["Extensión de Chrome"] -- "cookies de sesión (solo localhost)" --> API
    UI["Frontend (HTML/JS)"] <-- "REST + SSE" --> API["FastAPI · 127.0.0.1:8000"]
    API --> S["CanvasScraper (núcleo genérico)"]
    S --> C["Cliente async de Canvas\npaginación · reintentos · rate limit"]
    S --> N["Sitios externos\nrequests con TLS verificado"]
    S --> P["Chrome headless → PDF"]
    S --> W["Wayback Machine"]
    S --> D[("SQLite\nmanifiesto")]
    S -. "opcional" .-> A["Adaptadores locales"]
```

| Módulo | Responsabilidad |
|---|---|
| `backend/canvas_api.py` | Cliente async de Canvas: paginación por `Link`, backoff con *jitter*, concurrencia limitada |
| `backend/scraper.py` | Orquestación: descubrimiento, descargas atómicas, enlaces web, rescate |
| `backend/adaptadores.py` | Mecanismo de adaptadores opcionales (lógica específica de un sitio, fuera del núcleo) |
| `backend/manifiesto.py` | Estado persistente por curso/URL (qué se bajó, cuándo, y si dejó de funcionar) |
| `backend/main.py` | API local + servidor del frontend, con validación de `Host` y `Origin` |
| `backend/config.py` | Configuración por variables de entorno o `config.local.json` |
| `extension/` | Extensión MV3 que entrega la sesión de Canvas al backend local |
| `demo/` | Canvas simulado con datos inventados y lanzador de la demo |
| `docs/` | Capturas, GIF de la demo y [caso de estudio](docs/caso-de-estudio.md) |
| `tests/` | 47 pruebas, todas sin red (Canvas simulado) |

## Decisiones de diseño

- **Núcleo genérico, lo específico en adaptadores.** Algunos cursos enlazan visores propios de una institución.
  Esa lógica no vive en el núcleo: se escribe como adaptador (un `.py` en `backend/adaptadores_locales/`, carpeta que
  no se versiona) y se activa desde la configuración. Ver *Adaptadores*.
- **Leer, no adivinar.** Cuando un visor publica un índice de sus archivos, se usa la URL exacta en vez de generar
  nombres por patrón.
- **Sin elusión de protecciones.** Las peticiones salen con una sesión HTTP normal y TLS verificado. Si un sitio
  bloquea (403, desafío anti-bots), no se intenta imitar a un navegador ni saltar el bloqueo: se detecta, no se
  guarda la página de error como si fuera el archivo, y queda marcado como *"abrir a mano"*.
- **TLS siempre verificado.** Python 3.13+ activa por defecto una verificación X.509 estricta que rompe el
  *handshake* con sitios válidos; se desactiva *solo ese modo*, nunca la verificación de cadena ni de nombre.
- **Servidor local endurecido.** Escucha en `127.0.0.1`, rechaza `Host` ajenos (anti DNS-rebinding) y `Origin`
  ajenos (anti CSRF), no usa CORS abierto y sirve el frontend desde el mismo origen.
- **El estado sensible no vive en el proyecto.** La sesión está solo en memoria; el manifiesto va a
  `%LOCALAPPDATA%`; la configuración personal está fuera de git.

## Caso de estudio

[Un error que las capturas revelaron](docs/caso-de-estudio.md): cómo se detectó, por qué ocurría y qué prueba evita
que vuelva. ([English](docs/case-study.md))

## Probar la demo (sin cuenta)

Ejecuta la app completa contra un Canvas **simulado** con datos inventados: no necesita cuenta, Internet ni
configuración, y no toca tus carpetas.

```bash
pip install -r backend/requirements.txt
python demo/demo.py
```

Se abre `http://localhost:8765`: pulsa **Conectar**, elige un curso y mira el progreso. El curso de ejemplo incluye a
propósito un archivo retirado, un "PDF" que en realidad es una página de login y varios tipos de enlaces. Solo se
simulan las tres operaciones que saldrían a Internet (guardar páginas con Chrome, abrir sitios externos y la Wayback
Machine); el resto es el código real.

## Puesta en marcha (Windows)

Requisitos: Python 3.12+ y, para guardar artículos como PDF, Chrome o Edge instalado.

```bash
git clone https://github.com/Isvara1999/lms-course-downloader.git
cd lms-course-downloader
copy backend\config.example.json backend\config.local.json   # edita canvas_url y directorio_base
iniciar.bat                                                   # instala dependencias y abre http://localhost:8000
```

1. En `chrome://extensions` activa **Modo desarrollador** → **Cargar descomprimida** → carpeta `extension/`.
2. Inicia sesión en tu Canvas y pulsa el icono de la extensión → **Conectar con la app**.
3. En `http://localhost:8000` pulsa **Conectar**, elige una materia y mira el progreso.

La extensión pide permiso para `*.instructure.com`. Si tu Canvas usa otro dominio, agrégalo a
`host_permissions` en `extension/manifest.json`.

### Configuración

`backend/config.local.json` (no se versiona) o variables de entorno `CANVAS_API_URL` y `CANVAS_DIR_BASE`:

```json
{
  "canvas_url": "https://tu-institucion.instructure.com",
  "directorio_base": "C:\\Users\\TU_USUARIO\\Documents\\Canvas Descargas",
  "titulos_ignorados": ["conoce", "recorrido", "comunidad", "foro", "cierre"],
  "adaptadores": {}
}
```

### Adaptadores

Un adaptador es un archivo `backend/adaptadores_locales/<nombre>.py` que define `ADAPTADOR`, una subclase de
`adaptadores.Adaptador`. Puede reconocer URLs de un sitio concreto, proponer variantes del nombre de un archivo,
limpiar nombres y deducir descargas a partir de una URL o del HTML de una página. Se activa con
`"adaptadores": { "<nombre>": { ... } }` en la configuración. Sin adaptadores, el núcleo funciona igual con
cualquier Canvas. El contrato completo está documentado en `backend/adaptadores.py` y se prueba en
`tests/test_adaptadores.py` con un adaptador de ejemplo.

## Pruebas

```bash
pip install -r requirements-dev.txt
python -m pytest
```

Las pruebas levantan un Canvas simulado y cubren: paginación y reintentos, escritura atómica y validación,
reparación de archivos dañados, memoria entre corridas, el mecanismo de adaptadores y las reglas de seguridad del
servidor. No tocan Internet ni tus carpetas reales. Una de ellas arranca la demo completa y comprueba su API de
punta a punta. Además se ejecutan automáticamente en **GitHub Actions** (Linux y Windows, Python 3.12 a 3.14) en
cada `push`.

## Limitaciones

- Los **videos no se descargan** (YouTube, Vimeo, Panopto…): se guardan como enlace.
- Los sitios que bloquean descargas automáticas quedan marcados como *"abrir a mano"*.
- Las pruebas automáticas corren en Linux y Windows (GitHub Actions). La aplicación completa, incluidos
  `iniciar.bat` y el guardado de PDFs con Chrome o Edge, solo se ha probado en Windows.

## Licencia

MIT. Consulta el archivo `LICENSE`.
