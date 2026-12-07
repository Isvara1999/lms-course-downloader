const LOCAL = 'http://localhost:8000';
const out = document.getElementById('o');

function msg(texto, clase) {
  out.className = clase;
  out.textContent = texto;
}

document.getElementById('b').onclick = async () => {
  const btn = document.getElementById('b');
  btn.disabled = true;
  msg('', '');
  try {
    // La URL de Canvas viene de la configuración del backend (backend/config.local.json)
    let cfg;
    try {
      cfg = await (await fetch(`${LOCAL}/api/config`)).json();
    } catch {
      return msg('No se pudo conectar. ¿Ejecutaste iniciar.bat?', 'err');
    }
    if (!cfg.configurado) return msg('Falta configurar canvas_url en backend/config.local.json.', 'err');
    let cookies;
    try {
      cookies = await chrome.cookies.getAll({ url: cfg.canvas_url });
    } catch {
      return msg(`La extensión no tiene permiso para ${cfg.canvas_url}. Agrega ese dominio a host_permissions en manifest.json y recarga la extensión.`, 'err');
    }
    if (!cookies.some((c) => c.name === 'canvas_session')) {
      return msg('Primero inicia sesión en Canvas y vuelve a tocar el botón.', 'err');
    }
    const header = cookies.map((c) => `${c.name}=${c.value}`).join('; ');
    let res;
    try {
      res = await fetch(`${LOCAL}/api/session`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ cookies: header }),
      });
    } catch {
      return msg('No se pudo conectar. ¿Ejecutaste iniciar.bat?', 'err');
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) return msg(data.detail || 'Error al conectar.', 'err');
    msg(`Conectado como ${data.name}. Vuelve a la app y toca "Conectar".`, 'ok');
  } finally {
    btn.disabled = false;
  }
};
