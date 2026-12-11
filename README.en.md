# LMS Course Downloader

[![tests](https://github.com/Isvara1999/lms-course-downloader/actions/workflows/tests.yml/badge.svg)](https://github.com/Isvara1999/lms-course-downloader/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/)

[Español](README.md) | **English**

A local tool that downloads the material of a **Canvas LMS** course in an orderly way (PDFs, module files, linked
readings) and saves the web articles the course links to as PDF. It has a live-progress interface that explains
**why** each file that could not be downloaded failed.

> **Notice.** Independent personal project: it has no affiliation with Instructure (Canvas) or with any educational
> institution. It is meant for **personal and educational use, with your own account**. You are responsible for
> following the terms of use of your institution and of the sites you visit, and for respecting the copyright of the
> material: do not redistribute it. The software is provided "as is", without warranty (see license).
>
> *The application's interface and messages are in Spanish.*

## Context

I built this to keep all my course material **organized and ready to work with AI**. With the files in clear folders
I can upload them to tools such as NotebookLM and ask questions about them, create concept maps, podcasts and audio,
or request summaries and examples. The goal is for the material to stop being text I only read: I want it to adapt to
my needs and to how I learn, and to be more dynamic and accessible, especially when studying and working on practical
assignments.

I also built it with my classmates in mind: so we can take the content to real cases and try how we would apply it in
practice, assisted by AI, instead of only studying texts to pass an exam.

**My role:** I defined the problem and the requirements, made the design decisions (what belongs in the core and what
in adapters, what to leave out for privacy and terms-of-use reasons) and reviewed and tested the result on my own
courses.

**Use of AI:** I built it with the assistance of Claude (AI), which wrote much of the code and tests under my
direction. The commits reflect this with the `Co-Authored-By` trailer.

> Before uploading course material to an AI tool, check that your institution and copyright rules allow it.

## Preview

<p align="center">
  <img src="docs/demo.gif" alt="Demo walkthrough: connect, pick a course, watch the progress, the classified links and the explained errors" width="640">
</p>
<p align="center">
  <img src="docs/captura-materias.png" alt="Course list after connecting" width="620">
</p>
<p align="center">
  <img src="docs/captura-descarga.png" alt="Download progress, classified links and explained errors" width="520">
</p>

*Screenshots and GIF from the [demo](#try-the-demo-no-account-needed), which uses a simulated Canvas and invented
data.* At the end of each download the app shows what was downloaded, how it classified each link (video, article
saved as PDF, recovered from an archived copy, blocked...) and, for every file that failed, **where it came from and
why it failed**.

## What it does

- **Discovers content in parallel**: modules, pages (with pagination), files and links, with automatic retries that
  respect Canvas rate limits.
- **Safe downloads**: writes to a temporary file and validates before saving (rejects error pages disguised as PDFs,
  empty files and truncated downloads). A network cut never leaves a half-written file.
- **Memory between runs** (SQLite): does not repeat downloads, repairs damaged files and warns
  *"this file used to download fine and now fails"* (it was probably taken down).
- **Web readings and videos**: articles are saved as PDF (using the Chrome/Edge you already have), videos and Drive
  folders are kept as links, and everything is summarized in an `Enlaces de lecturas.md` file.
- **Rescue of what failed**: as a last resort it recovers a copy from the **Wayback Machine** when the original site no
  longer has the file (the [demo](#try-the-demo-no-account-needed) includes an example you can reproduce).
- **No token needed**: authentication uses your browser session through a purpose-built extension that sends the
  cookies **to `localhost` only** (an optional API token is also accepted).

## Architecture

```mermaid
flowchart LR
    Ext["Chrome extension"] -- "session cookies (localhost only)" --> API
    UI["Frontend (HTML/JS)"] <-- "REST + SSE" --> API["FastAPI · 127.0.0.1:8000"]
    API --> S["CanvasScraper (generic core)"]
    S --> C["Async Canvas client\npagination · retries · rate limit"]
    S --> N["External sites\nrequests with verified TLS"]
    S --> P["Headless Chrome → PDF"]
    S --> W["Wayback Machine"]
    S --> D[("SQLite\nmanifest")]
    S -. "optional" .-> A["Local adapters"]
```

| Module | Responsibility |
|---|---|
| `backend/canvas_api.py` | Async Canvas client: `Link` pagination, backoff with jitter, limited concurrency |
| `backend/scraper.py` | Orchestration: discovery, atomic downloads, web links, rescue |
| `backend/adaptadores.py` | Optional adapter mechanism (site-specific logic, kept out of the core) |
| `backend/manifiesto.py` | Persistent state per course/URL (what was downloaded, when, and whether it stopped working) |
| `backend/main.py` | Local API + frontend server, with `Host` and `Origin` validation |
| `backend/config.py` | Configuration through environment variables or `config.local.json` |
| `extension/` | MV3 extension that hands the Canvas session to the local backend |
| `demo/` | Simulated Canvas with invented data and the demo launcher |
| `docs/` | Screenshots, demo GIF and [case study](docs/case-study.md) |
| `tests/` | 47 tests, all offline (simulated Canvas) |

## Design decisions

- **Generic core, specifics in adapters.** Some courses link to viewers that belong to one institution. That logic
  does not live in the core: it is written as an adapter (a `.py` in `backend/adaptadores_locales/`, a folder that is
  not versioned) and enabled from the configuration. See *Adapters*.
- **Read, do not guess.** When a viewer publishes an index of its files, the exact URL is used instead of generating
  file names from a pattern.
- **No circumvention of protections.** Requests go out with a normal HTTP session and verified TLS. If a site blocks
  (403, anti-bot challenge), the tool does not try to imitate a browser or get around the block: it detects it, does
  not save the error page as if it were the file, and marks it as *"open by hand"*.
- **TLS is always verified.** Python 3.13+ enables a strict X.509 check by default that breaks the handshake with
  valid sites; *only that mode* is turned off, never chain or hostname verification.
- **Hardened local server.** It listens on `127.0.0.1`, rejects foreign `Host` headers (anti DNS rebinding) and foreign
  `Origin` headers (anti CSRF), uses no open CORS and serves the frontend from the same origin.
- **Sensitive state does not live in the project.** The session is kept in memory only; the manifest goes to
  `%LOCALAPPDATA%`; personal configuration stays out of git.

## Case study

[A bug the screenshots revealed](docs/case-study.md): how it was found, why it happened and which test keeps it from
coming back. ([Español](docs/caso-de-estudio.md))

## Try the demo (no account needed)

It runs the full app against a **simulated** Canvas with invented data: no account, no Internet and no configuration
needed, and it does not touch your folders.

```bash
pip install -r backend/requirements.txt
python demo/demo.py
```

It opens `http://localhost:8765`: press **Conectar**, pick a course and watch the progress. The sample course
deliberately includes a withdrawn file, a "PDF" that is really a login page and several kinds of links. Only the
three operations that would reach the Internet are simulated (saving pages with Chrome, opening external sites and the
Wayback Machine); everything else is the real code.

## Getting started (Windows)

Requirements: Python 3.12+ and, to save articles as PDF, Chrome or Edge installed.

```bash
git clone https://github.com/Isvara1999/lms-course-downloader.git
cd lms-course-downloader
copy backend\config.example.json backend\config.local.json   # edit canvas_url and directorio_base
iniciar.bat                                                   # installs dependencies and opens http://localhost:8000
```

1. In `chrome://extensions` enable **Developer mode** → **Load unpacked** → the `extension/` folder.
2. Sign in to your Canvas and click the extension icon → **Conectar con la app**.
3. At `http://localhost:8000` press **Conectar**, pick a course and watch the progress.

The extension asks for permission for `*.instructure.com`. If your Canvas uses another domain, add it to
`host_permissions` in `extension/manifest.json`.

### Configuration

`backend/config.local.json` (not versioned) or the environment variables `CANVAS_API_URL` and `CANVAS_DIR_BASE`.
The key names are in Spanish because that is what the code reads:

```json
{
  "canvas_url": "https://your-institution.instructure.com",
  "directorio_base": "C:\\Users\\YOUR_USER\\Documents\\Canvas Downloads",
  "titulos_ignorados": ["conoce", "recorrido", "comunidad", "foro", "cierre"],
  "adaptadores": {}
}
```

`directorio_base` is the folder where downloads are saved, and `titulos_ignorados` lists words: pages whose title
contains one of them are skipped.

### Adapters

An adapter is a file `backend/adaptadores_locales/<name>.py` that defines `ADAPTADOR`, a subclass of
`adaptadores.Adaptador`. It can recognize URLs of a specific site, propose variants of a file name, clean names and
work out downloads from a URL or from a page's HTML. It is enabled with `"adaptadores": { "<name>": { ... } }` in the
configuration. Without adapters the core works the same with any Canvas. The full contract is documented in
`backend/adaptadores.py` and tested in `tests/test_adaptadores.py` with an example adapter.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

The tests start a simulated Canvas and cover: pagination and retries, atomic writes and validation, repair of damaged
files, memory between runs, the adapter mechanism and the server's security rules. They do not touch the Internet or
your real folders. One of them starts the whole demo and checks its API end to end. They also run automatically on
**GitHub Actions** (Linux and Windows, Python 3.12 to 3.14) on every `push`.

## Limitations

- **Videos are not downloaded** (YouTube, Vimeo, Panopto...): they are kept as links.
- Sites that block automated downloads are marked as *"open by hand"*.
- Automated tests run on Linux and Windows (GitHub Actions). The complete application, including `iniciar.bat` and
  saving PDFs with Chrome or Edge, has only been tried on Windows.
- The interface and its messages are in Spanish.

## License

MIT. See the `LICENSE` file.
