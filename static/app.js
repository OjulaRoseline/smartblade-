/* =========================================================
   SmartBlade Sleeve — Shared JavaScript Utilities
   All original functions preserved. Bootstrap 5 nav added.
   ========================================================= */

const KEY = 'sb_key';
const el  = id => document.getElementById(id);

/** HTML-escape a value safely */
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
}[c]));

/* ----- API helper ----- */
async function api(path, opts = {}) {
  opts.headers = { 'Content-Type': 'application/json', ...(opts.headers || {}) };
  const k = sessionStorage.getItem(KEY);
  if (k) opts.headers['X-Instructor-Key'] = k;
  const r = await fetch(path, opts);
  if (r.status === 401) {
    sessionStorage.removeItem(KEY);
    const n = prompt('Instructor key');
    if (!n) throw new Error('Instructor key needed');
    sessionStorage.setItem(KEY, n);
    return api(path, opts);
  }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}

/* ----- CSV Export ----- */
async function exportCsv() {
  const k = sessionStorage.getItem(KEY) || prompt('Instructor key (blank if none)') || '';
  if (k) sessionStorage.setItem(KEY, k);
  const r = await fetch('/api/export.csv', { headers: { 'X-Instructor-Key': k } });
  if (!r.ok) { showToast('Export failed', 'error'); return; }
  const a = document.createElement('a');
  a.href = URL.createObjectURL(await r.blob());
  a.download = 'attempts.csv';
  a.click();
}

/* ----- Bootstrap 5 Navbar ----- */
function nav() {
  const currentPath = location.pathname + location.search;
  const isHome    = location.pathname === '/' || location.pathname === '/static/index.html';
  const isLive    = location.pathname.includes('live');
  const isConfig  = location.pathname.includes('config');

  document.body.insertAdjacentHTML('afterbegin', `
    <nav class="navbar sb-navbar navbar-expand-md">
      <div class="container-fluid">
        <a class="navbar-brand d-flex align-items-center" href="/">
          <span class="brand-icon">⚕</span>
          <span>Smart Blade Sleeve</span>
          <span class="d-none d-sm-inline-block ms-2 px-2 py-1 rounded-pill" style="background:rgba(255,255,255,0.12);font-size:.68rem;font-weight:600;letter-spacing:.04em;text-transform:uppercase;color:#93c5fd">
            Neonatal Airway Trainer
          </span>
        </a>
        <button class="navbar-toggler" type="button"
                data-bs-toggle="collapse" data-bs-target="#sbNav"
                aria-controls="sbNav" aria-expanded="false" aria-label="Toggle navigation">
          <span class="navbar-toggler-icon"></span>
        </button>
        <div class="collapse navbar-collapse" id="sbNav">
          <ul class="navbar-nav ms-auto align-items-md-center gap-1">
            <li class="nav-item">
              <a class="nav-link ${isHome ? 'active' : ''}" href="/">Dashboard</a>
            </li>
            <li class="nav-item">
              <a class="nav-link ${isLive ? 'active' : ''}" href="/static/live.html">Live view</a>
            </li>
            <li class="nav-item">
              <a class="nav-link ${isConfig ? 'active' : ''}" href="/static/config.html">Config</a>
            </li>
            <li class="nav-item ms-md-2">
              <button class="btn-export" onclick="exportCsv()">
                ↓ Export CSV
              </button>
            </li>
          </ul>
        </div>
      </div>
    </nav>
  `);
}

/* ----- Score colour helper ----- */
function scoreClass(score) {
  if (score >= 80) return 'excellent';
  if (score >= 60) return 'good';
  if (score >= 40) return 'caution';
  return 'poor';
}

/** Returns a colour-coded score pill HTML string */
function scorePill(score) {
  const cls = scoreClass(score);
  const styles = {
    excellent: 'background:#dcfce7;color:#15803d',
    good:      'background:#dbeafe;color:#1d4ed8',
    caution:   'background:#fef9c3;color:#854d0e',
    poor:      'background:#fee2e2;color:#b91c1c'
  };
  return `<span class="score-pill" style="${styles[cls]}">${score}%</span>`;
}

/** Returns a coloured badge for mode */
function modeBadge(mode) {
  const cls = mode === 'feedback' ? 'badge-mode-feedback' : 'badge-mode-assessment';
  return `<span class="sb-badge ${cls}">${esc(mode)}</span>`;
}

/** Returns a coloured badge for outcome */
function outcomeBadge(outcome) {
  const map = {
    'success':      'badge-outcome-success',
    'fail':         'badge-outcome-fail',
    'not recorded': 'badge-outcome-notrecorded'
  };
  const icon = { 'success': '✓', 'fail': '✗', 'not recorded': '—' };
  const cls  = map[outcome] || 'badge-outcome-notrecorded';
  return `<span class="sb-badge ${cls}">${icon[outcome] || ''} ${esc(outcome)}</span>`;
}

/* ----- Toast notification ----- */
let _toastTimer;
function showToast(msg, type = 'success') {
  let t = document.getElementById('sb-toast');
  if (!t) {
    t = document.createElement('div');
    t.id = 'sb-toast';
    t.className = 'sb-toast';
    document.body.appendChild(t);
  }
  t.textContent = msg;
  t.className = `sb-toast ${type} show`;
  clearTimeout(_toastTimer);
  _toastTimer = setTimeout(() => t.classList.remove('show'), 3000);
}

/* ----- Canvas Chart (original preserved, enhanced colours) ----- */
function chart(cv, xs, series, hl = []) {
  const c = cv.getContext('2d'), W = cv.width, H = cv.height, p = 44;
  c.clearRect(0, 0, W, H);
  const all = series.flatMap(s => s.data).concat(hl.map(h => h.y));
  const mn = Math.min(0, ...all), mx = Math.max(1, ...all);
  const x0 = xs[0] ?? 0, x1 = xs[xs.length - 1] ?? 1;
  const X = v => p + (v - x0) / ((x1 - x0) || 1) * (W - p - 12);
  const Y = v => H - p - (v - mn) / ((mx - mn) || 1) * (H - p - 20);

  /* Grid lines */
  c.strokeStyle = '#e3e6ea'; c.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const yv = mn + (mx - mn) * i / 4;
    c.beginPath(); c.moveTo(p, Y(yv)); c.lineTo(W - 12, Y(yv)); c.stroke();
  }

  /* Axes */
  c.strokeStyle = '#c0c8d4'; c.lineWidth = 1.5;
  c.fillStyle = '#6b7380'; c.font = '11px system-ui,sans-serif';
  c.beginPath(); c.moveTo(p, 10); c.lineTo(p, H - p); c.lineTo(W - 8, H - p); c.stroke();
  c.fillText(mx.toFixed(1), 2, 16);
  c.fillText(mn.toFixed(1), 2, H - p);
  c.fillText(x0, p, H - p + 16);
  c.fillText(x1, W - 48, H - p + 16);

  /* Threshold lines */
  hl.forEach(h => {
    c.strokeStyle = h.color; c.lineWidth = 1.5;
    c.setLineDash([6, 4]);
    c.beginPath(); c.moveTo(p, Y(h.y)); c.lineTo(W - 8, Y(h.y)); c.stroke();
    c.setLineDash([]);
  });

  /* Series */
  series.forEach((s, i) => {
    c.strokeStyle = s.color; c.lineWidth = 2.5;
    c.beginPath();
    s.data.forEach((v, j) => j ? c.lineTo(X(xs[j]), Y(v)) : c.moveTo(X(xs[j]), Y(v)));
    c.stroke();
    /* Legend dot */
    const lx = p + 10 + i * 120, ly = H - 5;
    c.fillStyle = s.color;
    c.beginPath(); c.arc(lx - 10, ly - 4, 4, 0, Math.PI * 2); c.fill();
    c.fillText(s.label, lx - 3, ly);
  });
}
