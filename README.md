# LMS Course Downloader

Herramienta local para descargar de forma ordenada el material de un curso de **Canvas LMS** (PDFs, archivos de
módulos, lecturas enlazadas) y guardar como PDF los artículos web que el curso enlaza, con una interfaz que muestra
el progreso en vivo y explica **por qué** falla cada archivo que no se pudo bajar.

> **Aviso.** Proyecto personal e independiente: no tiene ninguna afiliación con Instructure (Canvas) ni con ninguna
> institución educativa. Está pensado para uso **personal y educativo, con tu propia cuenta**. Eres responsable de
> cumplir los términos de uso de tu institución y de los sitios que visites, y de respetar los derechos de autor del
> material: no lo redistribuyas. El software se ofrece "tal cual", sin garantía (ver licencia).

## Qué hace

- **Descubre el contenido en paralelo**: módulos, páginas (con paginación), archivos y enlaces, con reintentos
  automáticos y respeto del límite de velocidad de Canvas.
- **Descarga segura**: escribe a un archivo temporal y valida antes de guardar (rechaza páginas de error disfrazadas
  de PDF, archivos vacíos y descargas cortadas). Un corte de red nunca deja un archivo a medias.
- **Memoria entre corridas** (SQLite): no repite descargas, repara archivos dañados y avisa
  *"este archivo antes se descargaba bien y ahora falla"* (probablemente lo dieron de baja).
- **Lecturas web y videos**: los artículos se guardan como PDF (con Chrome/Edge ya instalado), los videos y
  carpetas de Drive quedan como enlaces, y todo se resume en un `Enlaces de lecturas.md`.
- **Rescate de lo que falló**: como último recurso recupera una copia de la **Wayback Machine** (en una prueba real
  recuperó 7 de 13 descargas que habían fallado).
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
| `tests/` | 41 pruebas, todas sin red (Canvas simulado) |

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

## Puesta en marcha (Windows)

Requisitos: Python 3.11+ y, para guardar artículos como PDF, Chrome o Edge instalado.

```bash
git clone <este-repositorio>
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
servidor. No tocan Internet ni tus carpetas reales.

## Limitaciones

- Los **videos no se descargan** (YouTube, Vimeo, Panopto…): se guardan como enlace.
- Los sitios que bloquean descargas automáticas quedan marcados como *"abrir a mano"*.
- Windows es el único sistema probado.

## Licencia

MIT. Consulta el archivo `LICENSE`.
