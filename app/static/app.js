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
  // FormData goes out untouched: JSON.stringify(formData) is "{}", which is
  // how every photo upload silently arrived at the server with no photo on it.
  // The browser also has to set Content-Type itself, so it can put the
  // multipart boundary in.
  if (opts.body && typeof opts.body !== 'string' && !(opts.body instanceof FormData)) {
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

// The trip lives in the database; this device only remembers which one it is
// on, and the token that lets it edit. Anyone you send the trip link to gets
// the same people and settings without being able to change them.
const TRIP_KEY = 'zeche.trip';

function getTripRef() {
  try { return JSON.parse(localStorage.getItem(TRIP_KEY)) || null; } catch { return null; }
}
function saveTripRef(ref) { localStorage.setItem(TRIP_KEY, JSON.stringify(ref)); }
function endTrip() { localStorage.removeItem(TRIP_KEY); }

// Returns {trip, members, token} or null. A trip that no longer exists on the
// server is forgotten rather than left to fail on every page.
async function loadTrip() {
  const ref = getTripRef();
  if (!ref || !ref.id) return null;
  try {
    const data = await api(`/api/trips/${ref.id}`);
    return { ...data, token: ref.token || '' };
  } catch {
    endTrip();
    return null;
  }
}

// Which of the people on a trip you are. Remembered by name, because each bill
// gets its own copy of the person rows.
function myTripName(tripId) {
  return tripId ? localStorage.getItem('zeche.me.' + tripId) || '' : '';
}
function setMyTripName(tripId, name) {
  if (tripId) localStorage.setItem('zeche.me.' + tripId, name);
}

// Only languages this server actually has packs for, so the picker can't ask
// tesseract for something that isn't installed.
// Every language tesseract has data for is offered. The ones not on the server
// yet are fetched the moment a trip picks them, so the only thing the label has
// to say is that the first receipt might be a few seconds slower.
function fillLangSelect(sel, cfg, chosen) {
  sel.append(el('option', { value: '', text: `Server default — ${cfg.ocr_lang_label}` }));
  for (const l of cfg.ocr_langs || []) {
    sel.append(el('option', {
      value: l.code, text: l.installed ? l.label : `${l.label} — downloads on first use`,
    }));
  }
  if ([...sel.options].some(o => o.value === (chosen || ''))) sel.value = chosen || '';
}

// Currency picker. A <datalist> is the browser's own searchable combobox — you
// still get a free-text field, so an odd currency nobody listed can be typed in.
// Value is what gets printed on the bill, so it stays short.
const CURRENCIES = [
  ['€', 'Euro'], ['$', 'US dollar'], ['£', 'Pound sterling'], ['CHF', 'Swiss franc'],
  ['RON', 'Romanian leu'], ['PLN', 'Polish złoty'], ['CZK', 'Czech koruna'],
  ['HUF', 'Hungarian forint'], ['BGN', 'Bulgarian lev'], ['RSD', 'Serbian dinar'],
  ['MDL', 'Moldovan leu'], ['ALL', 'Albanian lek'], ['MKD', 'Macedonian denar'],
  ['BAM', 'Bosnian mark'], ['₺', 'Turkish lira'], ['SEK', 'Swedish krona'],
  ['NOK', 'Norwegian krone'], ['DKK', 'Danish krone'], ['ISK', 'Icelandic króna'],
  ['₴', 'Ukrainian hryvnia'], ['₽', 'Russian rouble'], ['₾', 'Georgian lari'],
  ['CAD', 'Canadian dollar'], ['AUD', 'Australian dollar'], ['NZD', 'New Zealand dollar'],
  ['¥', 'Japanese yen'], ['CNY', 'Chinese yuan'], ['₩', 'Korean won'],
  ['₹', 'Indian rupee'], ['฿', 'Thai baht'], ['₫', 'Vietnamese dong'],
  ['IDR', 'Indonesian rupiah'], ['MYR', 'Malaysian ringgit'], ['SGD', 'Singapore dollar'],
  ['HKD', 'Hong Kong dollar'], ['₱', 'Philippine peso'], ['TWD', 'Taiwan dollar'],
  ['₪', 'Israeli shekel'], ['AED', 'UAE dirham'], ['SAR', 'Saudi riyal'],
  ['EGP', 'Egyptian pound'], ['MAD', 'Moroccan dirham'], ['TND', 'Tunisian dinar'],
  ['ZAR', 'South African rand'], ['MXN', 'Mexican peso'], ['R$', 'Brazilian real'],
  ['ARS', 'Argentine peso'], ['CLP', 'Chilean peso'], ['COP', 'Colombian peso'],
  ['PEN', 'Peruvian sol'],
];

(function currencyList() {
  const list = el('datalist', { id: 'currencies' });
  for (const [value, name] of CURRENCIES) {
    list.append(el('option', { value, label: `${value} — ${name}`, text: name }));
  }
  document.body.append(list);
})();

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
