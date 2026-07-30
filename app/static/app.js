// Accepts "12,50" and "12.50" — people type whichever their keyboard offers.
function parseMoney(s) {
  if (typeof s === 'number') return s;
  const n = parseFloat(String(s || '').replace(/\s/g, '').replace(',', '.'));
  return Number.isFinite(n) ? n : 0;
}

function money(n, currency) {
  return (currency || '€') + ' ' + Number(n || 0).toFixed(2);
}

async function api(url, options = {}) {
  const opts = { ...options };
  if (opts.body && typeof opts.body !== 'string') {
    opts.headers = { 'Content-Type': 'application/json', ...(opts.headers || {}) };
    opts.body = JSON.stringify(opts.body);
  }
  const r = await fetch(url, opts);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || 'Something went wrong');
  return data;
}

function el(tag, attrs = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined) continue;
    if (k === 'class') n.className = v;
    else if (k === 'text') n.textContent = v;
    else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v);
  }
  for (const kid of kids) if (kid) n.append(kid);
  return n;
}

function chipStyle(color) { return `background:${color}`; }

// A short buzz on claim so you can tap without watching the screen.
function tick() { if (navigator.vibrate) navigator.vibrate(8); }

// Native share sheet where it exists, clipboard everywhere else.
async function shareLink(url, title, btn) {
  const label = btn ? btn.textContent : '';
  try {
    if (navigator.share) { await navigator.share({ title, url }); return; }
    await navigator.clipboard.writeText(url);
    if (btn) { btn.textContent = 'Copied'; setTimeout(() => (btn.textContent = label), 1500); }
  } catch (e) {
    if (e && e.name === 'AbortError') return;
    if (btn) { btn.textContent = 'Select it manually'; setTimeout(() => (btn.textContent = label), 2000); }
  }
}
