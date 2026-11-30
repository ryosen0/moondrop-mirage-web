/* Mirage Control — static UI. All device I/O goes through the local bridge. */
const $ = (id) => document.getElementById(id);
const DEFAULT_BRIDGE = 'http://127.0.0.1:8765';
const STORE = { bridge: 'mirage.bridge', slots: 'mirage.eq.slots' };

const state = {
  data: null,
  bridge: localStorage.getItem(STORE.bridge) || DEFAULT_BRIDGE,
  online: false,
  volumeDirty: false,
  eqDirty: false,
  slots: JSON.parse(localStorage.getItem(STORE.slots) || '[]'),
};

let stream = null;
let retryTimer = null;
let volumeTimer = null;

/* ---------------------------------------------------------------- transport */
function url(path) {
  return state.bridge.replace(/\/+$/, '') + path;
}

async function api(path, body) {
  const res = await fetch(url(path), {
    method: body === undefined ? 'GET' : 'POST',
    headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || res.statusText);
  apply(data);
  return data;
}

function connectStream() {
  if (stream) stream.close();
  clearTimeout(retryTimer);
  stream = new EventSource(url('/api/stream'));
  stream.onopen = () => setOnline(true);
  stream.onmessage = (ev) => {
    try { apply(JSON.parse(ev.data)); } catch (_) {}
  };
  stream.onerror = () => {
    setOnline(false);
    stream.close();
    retryTimer = setTimeout(connectStream, 4000);
  };
}

function setOnline(online) {
  state.online = online;
  $('bridgeState').textContent = online ? 'online' : 'offline';
  if (!online) {
    $('dot').className = 'dot off';
    $('railStatus').textContent = 'Bridge offline';
    $('railNote').textContent = state.bridge;
  }
}

/* ---------------------------------------------------------------- rendering */
function toast(text) {
  const el = $('toast');
  el.textContent = text;
  el.hidden = false;
  clearTimeout(toast.t);
  toast.t = setTimeout(() => { el.hidden = true; }, 4000);
}

function fmt(value, suffix = '') {
  return value === null || value === undefined ? '—' : `${value}${suffix}`;
}

function apply(data) {
  state.data = data;
  setOnline(true);
  renderStatus(data);
  renderVolume(data);
  renderEq(data);
  renderLog(data);
}

function renderStatus(s) {
  const connected = !!s.connected;
  $('dot').className = `dot ${connected ? 'on' : 'off'}`;
  $('railStatus').textContent = connected ? 'Connected' : 'Disconnected';
  $('railDevice').textContent = s.mac || 'no link';
  $('railNote').textContent = connected ? (s.firmware ? `fw ${s.firmware}` : '') : (s.error || '');
  $('connectBtn').textContent = connected ? 'Reconnect' : 'Connect';
  $('barSub').textContent = connected ? 'Hatsune Miku edition' : 'Hatsune Miku edition · no link';

  battery('L', s.battery.left);
  battery('R', s.battery.right);
  const hasCase = s.battery.case !== null && s.battery.case !== undefined;
  $('caseCell').hidden = !hasCase;
  $('battery').classList.toggle('two', !hasCase);
  if (hasCase) battery('C', s.battery.case);
  $('batteryMeta').textContent = s.battery.left === null ? 'not read' : 'live';

  if (s.anc_modes) buildAnc(s.anc_modes);
  for (const btn of document.querySelectorAll('#ancModes button')) {
    btn.setAttribute('aria-checked', String(Number(btn.dataset.mode) === s.anc));
  }
  $('ancMeta').textContent = s.anc_label || '—';

  $('fw').textContent = fmt(s.firmware);
  $('snl').textContent = fmt(s.sn_left);
  $('snr').textContent = fmt(s.sn_right);
  $('peers').textContent = (s.peers || []).map((p) => p.name || p.mac).join(', ') || '—';

  const mp = s.multipoint;
  $('mpToggle').checked = mp === true;
  $('mpToggle').disabled = mp === null || mp === undefined;
  $('mpToggle').closest('.toggle-row').title = mp ? 'Multipoint on' : 'Multipoint off';
}

function battery(side, value) {
  const readout = $(`batt${side}`);
  const bar = $(`batt${side}Bar`);
  if (value === null || value === undefined) {
    readout.innerHTML = '—';
    bar.style.width = '0%';
    return;
  }
  readout.innerHTML = `${value}<small>%</small>`;
  bar.style.width = `${value}%`;
  bar.classList.toggle('low', value <= 20);
}

function buildAnc(modes) {
  const box = $('ancModes');
  const signature = modes.map((m) => m.value).join(',');
  if (box.dataset.signature === signature) return;
  box.dataset.signature = signature;
  box.innerHTML = '';
  for (const mode of modes) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.dataset.mode = mode.value;
    btn.setAttribute('role', 'radio');
    btn.textContent = mode.label;
    btn.onclick = () => setAnc(mode.value);
    box.appendChild(btn);
  }
}

async function setAnc(mode) {
  if (!state.data || state.data.anc === mode) return;
  optimisticAnc(mode);
  try {
    await api('/api/anc', { mode });
  } catch (e) {
    toast(`Mode not applied: ${e.message}`);
  }
}

function optimisticAnc(mode) {
  for (const btn of document.querySelectorAll('#ancModes button')) {
    btn.setAttribute('aria-checked', String(Number(btn.dataset.mode) === mode));
  }
  const label = state.data?.anc_modes?.find((m) => m.value === mode)?.label;
  $('ancMeta').textContent = label || '—';
  if (state.data) state.data.anc = mode;
}

function renderVolume(s) {
  const vol = s.volume || {};
  if (state.volumeDirty) return;
  if (vol.level === null || vol.level === undefined) {
    $('volumeValue').textContent = '—';
    $('volumeRange').disabled = true;
    return;
  }
  $('volumeRange').disabled = false;
  const percent = Math.round(vol.level * 100);
  $('volumeRange').value = percent;
  $('volumeValue').textContent = `${percent}%`;
  $('muteBtn').setAttribute('aria-pressed', String(!!vol.muted));
  $('muteWaves').style.opacity = vol.muted ? '0.2' : '1';
}

function pushVolume(payload) {
  state.volumeDirty = true;
  clearTimeout(volumeTimer);
  volumeTimer = setTimeout(async () => {
    try {
      await api('/api/volume', payload);
    } catch (e) {
      toast(`Volume failed: ${e.message}`);
    } finally {
      state.volumeDirty = false;
    }
  }, 140);
}

/* ---------------------------------------------------------------- logging */
function renderLog(s) {
  const list = $('log');
  const entries = (s.log || []).slice().reverse();
  list.innerHTML = entries
    .map((e) => `<li><time>${e.t}</time><span>${escapeHtml(e.text)}</span></li>`)
    .join('') || '<li><span>No events yet</span></li>';
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

/* ---------------------------------------------------------------- equalizer */
const TYPES = { 0: 'Peak', 1: 'Low shelf', 2: 'High shelf' };
const DEFAULT_FREQS = [20, 60, 150, 400, 1000, 2400, 6000, 12000, 16000, 20000];

function buildBands(count) {
  const box = $('bands');
  if (box.childElementCount === count) return;
  box.innerHTML = '';
  for (let i = 0; i < count; i += 1) {
    const row = document.createElement('div');
    row.className = 'band';
    row.innerHTML = `
      <span class="idx">${i + 1}</span>
      <input class="freq" type="number" min="20" max="20000" step="1" aria-label="Band ${i + 1} frequency">
      <select class="type" aria-label="Band ${i + 1} type">
        ${Object.entries(TYPES).map(([v, n]) => `<option value="${v}">${n}</option>`).join('')}
      </select>
      <span class="gain-cell">
        <input class="gain" type="range" min="-12" max="12" step="0.1" aria-label="Band ${i + 1} gain">
        <output>0.0 dB</output>
      </span>
      <input class="q" type="number" min="0.1" max="10" step="0.01" aria-label="Band ${i + 1} Q">`;
    const onEdit = () => {
      state.eqDirty = true;
      row.querySelector('output').textContent = `${Number(row.querySelector('.gain').value).toFixed(1)} dB`;
      drawCurve();
    };
    row.querySelectorAll('input, select').forEach((el) => el.addEventListener('input', onEdit));
    box.appendChild(row);
  }
}

function readBands() {
  return [...$('bands').children].map((row) => ({
    freq: Number(row.querySelector('.freq').value) || 1000,
    type: Number(row.querySelector('.type').value),
    gain: Number(row.querySelector('.gain').value),
    q: Number(row.querySelector('.q').value) || 0.7,
  }));
}

function writeBands(bands) {
  buildBands(bands.length || 10);
  [...$('bands').children].forEach((row, i) => {
    const b = bands[i];
    if (!b) return;
    row.querySelector('.freq').value = Math.round(b.freq);
    row.querySelector('.type').value = b.type;
    row.querySelector('.gain').value = b.gain;
    
    row.querySelector('output').textContent = `${Number(b.gain).toFixed(1)} dB`;
    row.querySelector('.q').value = b.q;
  });
  drawCurve();
}

function autoPregain(bands) {
  const peak = Math.max(0, ...bands.map((b) => b.gain));
  return -(peak + 0.2);
}

function bandDb(b, f, fs = 48000) {
  const A = Math.pow(10, b.gain / 40);
  const w0 = (2 * Math.PI * b.freq) / fs;
  const cosw = Math.cos(w0);
  const sinw = Math.sin(w0);
  let b0, b1, b2, a0, a1, a2;
  if (b.type === 1 || b.type === 2) {
    const alpha = (sinw / 2) * Math.sqrt((A + 1 / A) * (1 / 1 - 1) + 2);
    const ap = 2 * Math.sqrt(A) * alpha;
    if (b.type === 1) {
      b0 = A * ((A + 1) - (A - 1) * cosw + ap);
      b1 = 2 * A * ((A - 1) - (A + 1) * cosw);
      b2 = A * ((A + 1) - (A - 1) * cosw - ap);
      a0 = (A + 1) + (A - 1) * cosw + ap;
      a1 = -2 * ((A - 1) + (A + 1) * cosw);
      a2 = (A + 1) + (A - 1) * cosw - ap;
    } else {
      b0 = A * ((A + 1) + (A - 1) * cosw + ap);
      b1 = -2 * A * ((A - 1) + (A + 1) * cosw);
      b2 = A * ((A + 1) + (A - 1) * cosw - ap);
      a0 = (A + 1) - (A - 1) * cosw + ap;
      a1 = 2 * ((A - 1) - (A + 1) * cosw);
      a2 = (A + 1) - (A - 1) * cosw - ap;
    }
  } else {
    const alpha = sinw / (2 * b.q);
    b0 = 1 + alpha * A;
    b1 = -2 * cosw;
    b2 = 1 - alpha * A;
    a0 = 1 + alpha / A;
    a1 = -2 * cosw;
    a2 = 1 - alpha / A;
  }
  const w = (2 * Math.PI * f) / fs;
  const cw = Math.cos(w), sw = Math.sin(w), c2 = Math.cos(2 * w), s2 = Math.sin(2 * w);
  const nr = b0 + b1 * cw + b2 * c2, ni = -(b1 * sw + b2 * s2);
  const dr = a0 + a1 * cw + a2 * c2, di = -(a1 * sw + a2 * s2);
  const mag = Math.hypot(nr, ni) / Math.hypot(dr, di);
  return 20 * Math.log10(mag || 1e-9);
}

function drawCurve() {
  const svg = $('eqChart');
  const W = 900, H = 300;
  const left = 44, right = W - 12, top = 12, bottom = H - 28;
  const fMin = 20, fMax = 20000, dbMax = 12;
  const x = (f) => left + (Math.log10(f / fMin) / Math.log10(fMax / fMin)) * (right - left);
  const y = (db) => top + ((dbMax - db) / (2 * dbMax)) * (bottom - top);
  const bands = readBands();
  const pregain = bands.length ? autoPregain(bands) : 0;

  const parts = [];
  for (let db = -12; db <= 12; db += 6) {
    parts.push(`<line x1="${left}" x2="${right}" y1="${y(db)}" y2="${y(db)}" stroke="rgba(255,255,255,${db === 0 ? 0.16 : 0.06})" stroke-width="1"/>`);
    parts.push(`<text x="${left - 8}" y="${y(db) + 4}" text-anchor="end" font-size="10" font-family="Consolas, monospace" fill="#6d767b">${db > 0 ? '+' : ''}${db}</text>`);
  }
  for (const f of [20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000]) {
    parts.push(`<line x1="${x(f)}" x2="${x(f)}" y1="${top}" y2="${bottom}" stroke="rgba(255,255,255,0.05)" stroke-width="1"/>`);
    const label = f >= 1000 ? `${f / 1000}k` : String(f);
    parts.push(`<text x="${x(f)}" y="${bottom + 16}" text-anchor="middle" font-size="10" font-family="Consolas, monospace" fill="#6d767b">${label}</text>`);
  }

  const pts = [];
  for (let i = 0; i <= 200; i += 1) {
    const f = fMin * Math.pow(fMax / fMin, i / 200);
    let db = pregain;
    for (const b of bands) db += bandDb(b, f);
    pts.push([x(f), y(Math.max(-dbMax, Math.min(dbMax, db)))]);
  }
  const line = pts.map(([px, py], i) => `${i ? 'L' : 'M'}${px.toFixed(1)},${py.toFixed(1)}`).join(' ');
  const area = `${line} L${right},${y(0)} L${left},${y(0)} Z`;

  parts.push(`<path d="${area}" fill="rgba(70,200,190,0.08)"/>`);
  parts.push(`<path d="${line}" fill="none" stroke="#46c8be" stroke-width="1.75" stroke-linejoin="round" stroke-linecap="round"/>`);
  for (const b of bands) {
    parts.push(`<circle cx="${x(b.freq).toFixed(1)}" cy="${y(Math.max(-dbMax, Math.min(dbMax, b.gain + pregain))).toFixed(1)}" r="2.5" fill="#e8eaeb"/>`);
  }
  svg.innerHTML = parts.join('');
  $('eqPregain').textContent = `pregain ${pregain.toFixed(1)} dB`;
}

function renderEq(s) {
  const eq = s.eq;
  if (!eq) return;
  const ids = eq.presets && eq.presets.length ? eq.presets : [0, 0x3f];
  const box = $('eqPresets');
  if (box.dataset.ids !== ids.join(',')) {
    box.dataset.ids = ids.join(',');
    box.innerHTML = '';
    for (const id of ids) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.dataset.id = id;
      btn.setAttribute('aria-pressed', 'false');
      btn.textContent = id === 0 ? 'Reference' : id === 0x3f ? 'Custom' : `Preset ${id}`;
      btn.onclick = () => setPreset(id);
      box.appendChild(btn);
    }
  }
  for (const btn of box.children) btn.setAttribute('aria-pressed', String(Number(btn.dataset.id) === eq.active));
  $('eqActive').textContent = eq.active === 0x3f ? 'custom curve active' : eq.active === 0 ? 'reference tuning' : `preset ${eq.active}`;

  if (!state.eqDirty && eq.bands && eq.bands.length) writeBands(eq.bands);
  if (!state.eqDirty && eq.pregain !== undefined) $('eqPregain').textContent = `pregain ${Number(eq.pregain).toFixed(1)} dB`;
}

async function setPreset(id) {
  state.eqDirty = false;
  try {
    await api('/api/eq/preset', { id });
  } catch (e) {
    toast(`Preset switch failed: ${e.message}`);
  }
}

/* ---------------------------------------------------------------- slots */
function saveSlots() {
  localStorage.setItem(STORE.slots, JSON.stringify(state.slots));
  renderSlots();
}

function renderSlots() {
  const box = $('slots');
  if (!state.slots.length) {
    box.innerHTML = '<span class="meta">No saved curves</span>';
    return;
  }
  box.innerHTML = '';
  state.slots.forEach((slot, index) => {
    const el = document.createElement('span');
    el.className = 'slot';
    el.innerHTML = `<button type="button" class="load">${escapeHtml(slot.name)}</button><button type="button" class="remove" aria-label="Delete ${escapeHtml(slot.name)}">×</button>`;
    el.querySelector('.load').onclick = () => {
      writeBands(slot.bands);
      state.eqDirty = true;
    };
    el.querySelector('.remove').onclick = () => {
      state.slots.splice(index, 1);
      saveSlots();
    };
    box.appendChild(el);
  });
}

/* ---------------------------------------------------------------- routing */
function route() {
  const name = (location.hash || '#status').slice(1);
  const view = ['status', 'equalizer', 'advanced', 'bridge'].includes(name) ? name : 'status';
  for (const section of document.querySelectorAll('.view')) section.hidden = section.dataset.view !== view;
  for (const link of document.querySelectorAll('.rail-nav a')) {
    if (link.dataset.view === view) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
}

/* ---------------------------------------------------------------- events */
$('connectBtn').onclick = async () => {
  try {
    await api('/api/connect', {});
  } catch (e) {
    toast(`Connection failed: ${e.message}`);
  }
};

$('refreshAll').onclick = async () => {
  try {
    await api('/api/refresh', {});
  } catch (e) {
    toast(e.message);
  }
};

$('volumeRange').oninput = (ev) => {
  const percent = Number(ev.target.value);
  $('volumeValue').textContent = `${percent}%`;
  pushVolume({ level: percent / 100 });
};

$('muteBtn').onclick = () => {
  const muted = $('muteBtn').getAttribute('aria-pressed') !== 'true';
  $('muteBtn').setAttribute('aria-pressed', String(muted));
  pushVolume({ muted });
};

$('mpToggle').onchange = async (ev) => {
  try {
    await api('/api/multipoint', { enabled: ev.target.checked });
  } catch (e) {
    ev.target.checked = !ev.target.checked;
    toast(`Multipoint not changed: ${e.message}`);
  }
};



$('eqApply').onclick = async () => {
  const bands = readBands();
  $('eqStatus').textContent = 'writing';
  try {
    await api('/api/eq/bands', { bands, pregain: autoPregain(bands) });
    state.eqDirty = false;
    $('eqStatus').textContent = 'applied';
    setTimeout(() => { $('eqStatus').textContent = ''; }, 2500);
  } catch (e) {
    $('eqStatus').textContent = 'failed';
    toast(`EQ write failed: ${e.message}`);
  }
};

$('eqRead').onclick = async () => {
  state.eqDirty = false;
  try {
    await api('/api/refresh', {});
  } catch (e) {
    toast(e.message);
  }
};

$('eqFlat').onclick = () => {
  for (const row of $('bands').children) {
    row.querySelector('.gain').value = 0;
    row.querySelector('output').textContent = '0.0 dB';
    row.querySelector('.type').value = 0;
  }
  state.eqDirty = true;
  drawCurve();
};

$('slotSave').onclick = () => {
  const name = ($('slotName').value || '').trim() || `Curve ${state.slots.length + 1}`;
  const bands = readBands();
  state.slots.push({ name, bands, pregain: autoPregain(bands) });
  $('slotName').value = '';
  saveSlots();
};

$('eqExport').onclick = () => {
  const bands = readBands();
  const blob = new Blob([JSON.stringify({ pregain: autoPregain(bands), bands }, null, 2)], { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'mirage-eq.json';
  a.click();
  URL.revokeObjectURL(a.href);
};

$('eqImport').onclick = () => {
  const input = document.createElement('input');
  input.type = 'file';
  input.accept = 'application/json';
  input.onchange = async () => {
    try {
      const parsed = JSON.parse(await input.files[0].text());
      if (!Array.isArray(parsed.bands) || parsed.bands.length !== 10) throw new Error('expected 10 bands');
      writeBands(parsed.bands);
      state.eqDirty = true;
    } catch (e) {
      toast(`Import failed: ${e.message}`);
    }
  };
  input.click();
};

$('rawForm').onsubmit = async (ev) => {
  ev.preventDefault();
  const out = $('rawOut');
  out.hidden = false;
  out.textContent = 'sending';
  try {
    const res = await api('/api/raw', {
      feature: Number($('rawFeat').value),
      cmd: Number($('rawCmd').value),
      payload: $('rawPayload').value,
    });
    out.textContent = `type ${res.type} (0 cmd, 2 resp, 3 err)\npayload ${res.payload || 'empty'}`;
  } catch (e) {
    out.textContent = `error ${e.message}`;
  }
};

$('powerBtn').onclick = async () => {
  if (!confirm('Send power-off to the earbuds?')) return;
  try {
    await api('/api/power_off', {});
    toast('Power-off sent');
  } catch (e) {
    toast(e.message);
  }
};

$('clearLog').onclick = () => {
  $('log').innerHTML = '<li><span>Cleared</span></li>';
};

$('bridgeSave').onclick = () => {
  const value = ($('bridgeUrl').value || '').trim().replace(/\/+$/, '');
  if (!/^https?:\/\//.test(value)) { toast('URL must start with http://'); return; }
  state.bridge = value;
  localStorage.setItem(STORE.bridge, value);
  setOnline(false);
  connectStream();
  api('/api/state').catch(() => setOnline(false));
};

/* keyboard: 1 2 3 modes, arrows volume, M mute, R refresh */
document.addEventListener('keydown', (ev) => {
  const typing = /^(INPUT|SELECT|TEXTAREA)$/.test(ev.target.tagName);
  if (typing || ev.metaKey || ev.ctrlKey || ev.altKey) return;
  const modes = state.data?.anc_modes || [];
  if (['1', '2', '3'].includes(ev.key) && modes[Number(ev.key) - 1]) {
    setAnc(modes[Number(ev.key) - 1].value);
  } else if (ev.key === 'm' || ev.key === 'M') {
    $('muteBtn').click();
  } else if (ev.key === 'r' || ev.key === 'R') {
    $('refreshAll').click();
  } else if (ev.key === 'ArrowUp' || ev.key === 'ArrowDown') {
    const current = Number($('volumeRange').value) || 0;
    const next = Math.max(0, Math.min(100, current + (ev.key === 'ArrowUp' ? 2 : -2)));
    $('volumeRange').value = next;
    $('volumeValue').textContent = `${next}%`;
    pushVolume({ level: next / 100 });
    ev.preventDefault();
  }
});

window.addEventListener('hashchange', route);

/* ---------------------------------------------------------------- boot */
route();
renderSlots();
$('bridgeUrl').value = state.bridge;
buildBands(10);
writeBands(DEFAULT_FREQS.map((freq) => ({ freq, q: 0.7, type: 0, gain: 0 })));
api('/api/state').catch(() => setOnline(false));
connectStream();

if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('sw.js').catch(() => {});
}



