// El frontend lo sirve el propio backend (http://localhost:8000). Si se abre como archivo (file://), el
// navegador envía "Origin: null" y el backend lo rechaza por seguridad: se redirige a la dirección correcta.
if (location.protocol === "file:") {
    location.replace("http://localhost:8000/");
}
const API_BASE = "/api";

// El token de Canvas es opcional y viaja en una cabecera (no en la URL, para que no quede en logs).
const authHeaders = (key) => (key ? { "X-Canvas-Token": key } : {});

const elements = {
    apiKey: document.getElementById('api-key'),
    btnLoad: document.getElementById('btn-load-courses'),
    courseSelector: document.getElementById('course-selector'),
    coursesGrid: document.getElementById('courses-grid'),
    configSection: document.getElementById('config-section'),
    helpBox: document.getElementById('help-box'),
    progressSection: document.getElementById('progress-section'),
    logSection: document.getElementById('log-section'),
    errorsSection: document.getElementById('errors-section'),
    statusText: document.getElementById('status-text'),
    progressBarFill: document.getElementById('progress-bar-fill'),
    statOk: document.getElementById('stat-ok'),
    statSkip: document.getElementById('stat-skip'),
    statError: document.getElementById('stat-error'),
    logs: document.getElementById('logs'),
    errorsGrid: document.getElementById('errors-grid'),
    btnBack: document.getElementById('btn-back')
};

let stats = { ok: 0, skip: 0, error: 0, total: 0, processed: 0 };
let currentEvtSource = null;
let linkStats = { total: 0 };

elements.btnLoad.addEventListener('click', async () => {
    // Token opcional: si queda vacío se usa la sesión enviada por la extensión.
    const key = elements.apiKey.value.trim();

    const prevText = elements.btnLoad.textContent;
    elements.btnLoad.textContent = "Conectando...";
    try {
        const res = await fetch(`${API_BASE}/courses`, { headers: authHeaders(key) });
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || "Error al conectar con Canvas");
        }
        const data = await res.json();
        
        elements.coursesGrid.innerHTML = "";
        data.courses.forEach(c => {
            const card = document.createElement('div');
            card.className = 'course-card';
            card.innerHTML = `
                <div class="course-icon">📚</div>
                <div class="course-info">
                    <div class="course-name">${c.name.split(' - ')[0] || c.name}</div>
                    <div class="course-id">ID: ${c.id}</div>
                </div>
                <div class="course-action">➜</div>
            `;
            card.addEventListener('click', () => startScraping(c.id, key));
            elements.coursesGrid.appendChild(card);
        });
        
        elements.helpBox.classList.add('hidden');
        elements.courseSelector.classList.remove('hidden');
        elements.btnLoad.textContent = "✓ Conectado";
        elements.btnLoad.disabled = true;
        elements.apiKey.disabled = true;
    } catch (err) {
        const msg = err.message.includes('Failed to fetch') || err.message.includes('ERR_CONNECTION_REFUSED')
            ? 'No se puede conectar al servidor.\n\nAsegurate de haber ejecutado "iniciar.bat" para arrancar el backend.'
            : err.message;
        alert(msg);
        elements.btnLoad.textContent = prevText;
    }
});

elements.btnBack.addEventListener('click', () => {
    // Resetear UI
    elements.progressSection.classList.add('hidden');
    elements.logSection.classList.add('hidden');
    elements.errorsSection.classList.add('hidden');
    elements.btnBack.classList.add('hidden');
    
    // Mostrar selector
    elements.configSection.classList.remove('hidden');
    
    // Limpiar datos
    stats = { ok: 0, skip: 0, error: 0, total: 0, processed: 0 };
    updateProgress();
    elements.logs.innerHTML = "";
    elements.errorsGrid.innerHTML = "";
    document.getElementById('links-grid').innerHTML = "";
    document.getElementById('links-section').classList.add('hidden');
    linkStats = { total: 0 };
    document.querySelector('.pulse').style.display = 'block';
    elements.statusText.textContent = "Conectando...";
    
    if (currentEvtSource) {
        currentEvtSource.close();
    }
});

async function startScraping(courseId, key) {
    elements.configSection.classList.add('hidden');
    elements.progressSection.classList.remove('hidden');
    elements.logSection.classList.remove('hidden');

    try {
        const res = await fetch(`${API_BASE}/start?course_id=${courseId}`, { method: 'POST', headers: authHeaders(key) });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "No se pudo iniciar");
        listenToStream(data.job_id);
    } catch (err) {
        appendLog(`Error crítico: ${err.message}`, 'error');
        elements.btnBack.classList.remove('hidden');
    }
}

function listenToStream(jobId) {
    currentEvtSource = new EventSource(`${API_BASE}/stream/${jobId}`);
    
    currentEvtSource.onmessage = (e) => {
        const data = JSON.parse(e.data);
        handleEvent(data);
        if (data.type === "done" || data.type === "error") {
            currentEvtSource.close();
            const pulse = document.querySelector('.pulse');
            if(pulse) pulse.style.display = 'none';
            elements.btnBack.classList.remove('hidden'); // Mostrar volver atrás
        }
    };
    
    currentEvtSource.onerror = (e) => {
        currentEvtSource.close();
        appendLog("Fin de transmisión de eventos.", "scan");
        const pulse = document.querySelector('.pulse');
        if(pulse) pulse.style.display = 'none';
        elements.btnBack.classList.remove('hidden'); // Mostrar volver atrás
    };
}

function handleEvent(evt) {
    const { type, message, data } = evt;

    if (type === "info" || type === "scan") {
        elements.statusText.textContent = message;
        appendLog(message, "scan");
    } else if (type === "download_start") {
        stats.total = data.total;
        elements.statusText.textContent = `Descargando ${stats.total} archivos simultáneamente...`;
        appendLog(`> Inicializando sistema asíncrono. Cola: ${stats.total}`, "scan");
    } else if (type === "file_ok") {
        stats.ok++;
        stats.processed++;
        updateProgress();
        appendLog(`✓ ${data.name}${(message || "").includes("Wayback") ? " (copia archivada)" : ""}`, "ok");
    } else if (type === "file_skip") {
        stats.skip++;
        stats.processed++;
        updateProgress();
        appendLog(`- Existente: ${data.name}`, "skip");
    } else if (type === "file_error") {
        stats.error++;
        stats.processed++;
        updateProgress();
        appendLog(`✕ Fallo: ${data.name} (${message})`, "error");
        addErrorCard(data.name, message, data);
    } else if (type === "links_start") {
        appendLog(`> ${data.total} enlaces web/videos por revisar (se guardan como PDF cuando es posible)`, "scan");
    } else if (type === "link") {
        addLinkRow(data, message);
    } else if (type === "skip") {
        appendLog(`- Omitiendo: ${message.replace('Saltando: ', '')}`, "skip");
    } else if (type === "done") {
        elements.statusText.textContent = "Proceso finalizado con éxito.";
        appendLog("> Todos los hilos cerrados.", "ok");
    } else if (type === "error") {
        elements.statusText.textContent = "Error del Sistema";
        appendLog(`!!! ERROR CRÍTICO: ${message}`, "error");
        if(data && data.traceback) {
            console.error("Traceback del servidor:\n", data.traceback);
            appendLog("Revisa la consola del navegador (F12) para ver el error técnico completo.", "error");
        }
    }
}

function updateProgress() {
    elements.statOk.textContent = stats.ok;
    elements.statSkip.textContent = stats.skip;
    elements.statError.textContent = stats.error;
    
    if (stats.total > 0) {
        const pct = (stats.processed / stats.total) * 100;
        elements.progressBarFill.style.width = `${pct}%`;
    } else {
        elements.progressBarFill.style.width = '0%';
    }
}

function appendLog(text, className) {
    const el = document.createElement('div');
    el.className = `log-entry log-${className}`;
    el.textContent = text;
    elements.logs.appendChild(el);
    elements.logs.scrollTop = elements.logs.scrollHeight;
}

function mk(tag, cls, text) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined) el.textContent = text;
    return el;
}

function addErrorCard(fileName, reason, data) {
    elements.errorsSection.classList.remove('hidden');
    data = data || {};
    const origen = data.origen || {};
    const intentos = data.intentos || [];

    const card = mk('div', 'error-card');

    const header = mk('div', 'err-header');
    header.append(mk('span', 'err-badge', (data.error_type || 'error').toUpperCase()), mk('span', 'err-title', fileName));
    const body = mk('div', 'err-body', reason);
    card.append(header, body);

    // Detalle: dónde se encontró y qué se intentó (todo con textContent, sin HTML)
    const det = mk('div', 'err-detail');
    const fila = (k, v) => { if (v) { const r = mk('div', 'err-row'); r.append(mk('strong', '', k + ': '), document.createTextNode(v)); det.appendChild(r); } };
    fila('Diagnóstico', diagnostico(reason, data.error_type, origen, data.antes_ok));
    fila('Página / módulo', origen.pagina);
    fila('Cómo se encontró', origen.como);
    fila('URL de origen', origen.url_origen);
    fila('URL que falló', data.url);
    fila('Se guardaría en', data.ruta);
    fila('Intentos', intentos.join('  |  '));
    card.appendChild(det);

    const footer = mk('div', 'err-footer');
    if (data.url && /^https?:\/\//i.test(data.url)) {
        const a = mk('a', 'test-link', 'Probar manualmente ↗');
        a.href = data.url; a.target = '_blank'; a.rel = 'noopener';
        footer.appendChild(a);
    }
    if (origen.pagina_url && /^https?:\/\//i.test(origen.pagina_url)) {
        const a2 = mk('a', 'test-link', 'Abrir página de origen ↗');
        a2.href = origen.pagina_url; a2.target = '_blank'; a2.rel = 'noopener';
        footer.appendChild(a2);
    }
    const copy = mk('button', 'test-link', 'Copiar reporte');
    copy.addEventListener('click', () => {
        const txt = [
            `ARCHIVO: ${fileName}`, `ERROR: ${reason} (${data.error_type || ''})`,
            `PÁGINA/MÓDULO: ${origen.pagina || '-'}`, `PÁGINA URL: ${origen.pagina_url || '-'}`,
            `CÓMO SE ENCONTRÓ: ${origen.como || '-'}`, `URL ORIGEN: ${origen.url_origen || '-'}`,
            `URL QUE FALLÓ: ${data.url || '-'}`, `RUTA: ${data.ruta || '-'}`,
            `INTENTOS: ${intentos.join(' | ') || '-'}`,
        ].join('\n');
        navigator.clipboard.writeText(txt).then(() => { copy.textContent = 'Copiado ✓'; });
    });
    footer.appendChild(copy);
    card.appendChild(footer);

    elements.errorsGrid.appendChild(card);
}

function diagnostico(reason, tipo, origen, antesOk) {
    const t = (tipo || '').toLowerCase();
    const r = (reason || '').toLowerCase();
    const partes = [];
    if (antesOk) partes.push(`Este archivo SÍ se descargó bien el ${antesOk}: ahora falla, probablemente lo retiraron o lo cambiaron de lugar.`);

    // La causa se decide primero por el TIPO de error (no por palabras sueltas del mensaje) y los textos se acumulan
    let causa = '';
    if (t === 'invalido') causa = 'El servidor respondió, pero el contenido no es el archivo esperado (página de error, de login o descarga cortada): puede que tu sesión haya vencido o que el sitio lo bloquee.';
    else if (t === 'bloqueo') causa = 'El sitio devolvió una página de bloqueo anti-bots: ábrelo a mano en el navegador.';
    else if (t === '404' || r.includes('404') || r.includes('410')) causa = 'El archivo ya no existe en el servidor: enlace roto o dado de baja.';
    else if (t === 'auth' || r.includes('403') || r.includes('401')) causa = 'El servidor rechazó el acceso (sin permiso, o el nombre del archivo no coincide con el real).';
    else if (t === 'timeout' || r.includes('timeout')) causa = 'El sitio tardó demasiado en responder: reintentar más tarde.';
    else if (t === 'ssl' || r.includes('ssl')) causa = 'Problema con el certificado de seguridad del sitio.';
    else if (/nameresolution|getaddrinfo|max retries/.test(r)) causa = 'No se pudo conectar con el sitio (dominio caído, servidor apagado o sin conexión).';
    else if (t === 'server' || /\b5\d\d\b/.test(r)) causa = 'Error del servidor del sitio: reintentar más tarde.';
    if (causa) partes.push(causa);

    if (((origen && origen.como) || '').startsWith('GENERADO')) {
        partes.push('Ojo: esta ruta se dedujo por patrón y no aparece como enlace en la página; puede que esa lectura sea un video, una web o no exista como PDF.');
    }
    return partes.join(' ');
}

const ESTADOS_LINK = {
    pdf_guardado: ['PDF guardado', 'ok'],
    pdf_archivado: ['PDF de copia archivada', 'ok'],
    solo_enlace: ['Solo enlace', 'skip'],
    video: ['Video', 'skip'],
    roto: ['Roto / dado de baja', 'error'],
    bloqueado: ['Bloqueado: abrir a mano', 'error'],
    error_red: ['Error', 'error'],
};

function addLinkRow(data, detalle) {
    document.getElementById('links-section').classList.remove('hidden');
    linkStats.total++;
    document.getElementById('links-count').textContent = `(${linkStats.total})`;
    const [etq, cls] = ESTADOS_LINK[data.estado] || [data.estado, 'skip'];

    const row = mk('div', 'link-row');
    const badge = mk('span', `link-badge log-${cls}`, etq);
    const titulo = mk('a', 'link-title', data.titulo || data.url);
    if (/^https?:\/\//i.test(data.url)) { titulo.href = data.url; titulo.target = '_blank'; titulo.rel = 'noopener'; }
    const meta = mk('div', 'link-meta', `${data.pagina || ''}${detalle ? ' · ' + detalle : ''}`);
    row.append(badge, titulo, meta);
    document.getElementById('links-grid').appendChild(row);
}
