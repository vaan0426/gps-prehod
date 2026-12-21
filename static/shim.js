// Свързва приложението със собствения сървър: заменя базата, снимките, изтеглянето и четенето на снимки,
// които иначе идват от Claude. Приложението ги иска с window.claude.use(име).
(() => {
  const H = { 'X-GPS': '1' };
  async function api(method, url, body, mime) {
    const o = { method, headers: { ...H }, credentials: 'same-origin', cache: 'no-store' };
    if (mime) { o.headers['Content-Type'] = mime; o.body = body; }
    else if (body !== undefined) { o.headers['Content-Type'] = 'application/json'; o.body = JSON.stringify(body); }
    let r;
    try { r = await fetch(url, o); } catch (e) { throw { code: 'unavailable', message: 'Няма връзка' }; }
    if (r.status === 401) { location.href = '/login?next=' + encodeURIComponent(location.pathname); throw { code: 'revoked' }; }
    let j = null; try { j = await r.json(); } catch (e) {}
    if (!r.ok) throw { code: (j && j.code) || (r.status >= 500 || r.status === 429 ? 'unavailable' : 'invalid_argument'), message: (j && j.detail) || r.statusText, status: r.status };
    return j;
  }

  /* ---------- база: опреснява се на всеки 3 секунди ---------- */
  const store = {}; // колекция -> Map(id -> данни)
  const subs = [];
  let since = 0, loaded = false, busy = false, again = false, timer = 0;
  const mk = (id, d) => ({ id, exists: d != null, data: () => d });
  const col = c => store[c] || (store[c] = new Map());
  function primeOne(s) {
    if (s.primed) return; s.primed = true;
    if (s.id == null) { const all = [...col(s.coll)].map(([id, d]) => ({ type: 'added', doc: mk(id, d) })); s.cb({ docChanges: () => all, metadata: { fromCache: false } }); }
    else { const d = col(s.coll).get(s.id); s.cb({ ...mk(s.id, d), metadata: { fromCache: false } }); }
  }
  function apply(docs) {
    const ch = {};
    for (const x of docs) {
      const m = col(x.c), had = m.has(x.id);
      if (x.x) { if (had) { m.delete(x.id); (ch[x.c] = ch[x.c] || []).push({ type: 'removed', doc: mk(x.id, null) }); } }
      else { m.set(x.id, x.d); (ch[x.c] = ch[x.c] || []).push({ type: had ? 'modified' : 'added', doc: mk(x.id, x.d) }); }
    }
    return ch;
  }
  async function poll() {
    if (busy) { again = true; return; }
    busy = true; clearTimeout(timer);
    try {
      const r = await api('GET', '/api/sync?since=' + since);
      const ch = apply(r.docs || []);
      since = r.seq || since;
      if (!loaded) { loaded = true; subs.forEach(primeOne); }
      else for (const s of subs) {
        const list = ch[s.coll]; if (!list) continue;
        if (s.id == null) s.cb({ docChanges: () => list, metadata: { fromCache: false } });
        else if (list.some(x => x.doc.id === s.id)) { const d = col(s.coll).get(s.id); s.cb({ ...mk(s.id, d), metadata: { fromCache: false } }); }
      }
    } catch (e) { /* опитва пак след малко */ }
    finally {
      busy = false;
      if (again) { again = false; poll(); }
      else timer = setTimeout(poll, document.hidden ? 20000 : loaded ? 3000 : 2000);
    }
  }
  const soon = () => { clearTimeout(timer); timer = setTimeout(poll, 150); };
  document.addEventListener('visibilitychange', () => { if (!document.hidden) soon(); });
  const split = p => { const i = p.indexOf('/'); return [p.slice(0, i), p.slice(i + 1)]; };
  const enc = encodeURIComponent;
  const sub = (coll, id, cb, err) => { const s = { coll, id, cb, err, primed: false }; subs.push(s); if (loaded) setTimeout(() => primeOne(s), 0); return () => { const i = subs.indexOf(s); if (i >= 0) subs.splice(i, 1); }; };
  const db = {
    collection: name => ({ onSnapshot: (cb, err) => sub(name, null, cb, err) }),
    doc: path => {
      const [c, id] = split(path);
      return {
        onSnapshot: (cb, err) => sub(c, id, cb, err),
        set: async data => { const r = await api('PUT', `/api/doc/${enc(c)}/${enc(id)}`, data); soon(); return r; },
        delete: async () => { const r = await api('DELETE', `/api/doc/${enc(c)}/${enc(id)}`); soon(); return r; },
      };
    },
  };
  let started = false;
  const startDb = () => { if (!started) { started = true; poll(); } return db; };

  /* ---------- снимки ---------- */
  const assets = {
    upload: async (blob, o) => {
      const t = (o && o.type) || blob.type || 'image/jpeg';
      const r = await api('POST', '/api/blob', blob, t);
      return { id: r.id };
    },
  };

  /* ---------- изтегляне ---------- */
  const MIME = { csv: 'text/csv;charset=utf-8', html: 'text/html;charset=utf-8', jpg: 'image/jpeg', jpeg: 'image/jpeg', png: 'image/png', txt: 'text/plain;charset=utf-8', json: 'application/json' };
  const downloads = {
    save: async ({ filename, data }) => {
      const ext = String(filename || '').split('.').pop().toLowerCase();
      const blob = data instanceof Blob ? data : new Blob([data], { type: MIME[ext] || 'application/octet-stream' });
      const u = URL.createObjectURL(blob), a = document.createElement('a');
      a.href = u; a.download = filename || 'file'; document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(u), 30000);
      return { ok: true };
    },
  };

  /* ---------- четене на снимка (само ако на сървъра има ключ) ---------- */
  const b64 = blob => new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(String(r.result).split(',')[1] || ''); r.onerror = no; r.readAsDataURL(blob); });
  const sample = {
    limits: async () => ({ images: true }),
    json: async (prompt, o) => {
      const img = o && o.images && o.images[0];
      if (!img) throw { code: 'images_unavailable' };
      return api('POST', '/api/vision', { prompt, image: await b64(img), mime: img.type || 'image/jpeg' });
    },
  };
  const cfg = api('GET', '/api/config').catch(() => ({ vision: false }));

  window.claude = {
    use: async name => {
      if (name === 'db') return startDb();
      if (name === 'assets') return assets;
      if (name === 'downloads') return downloads;
      if (name === 'sample') return (await cfg).vision ? sample : null;
      return null;
    },
  };

  document.addEventListener('click', e => {
    const t = e.target && e.target.closest && e.target.closest('[data-logout]');
    if (t) { e.preventDefault(); location.href = '/logout'; }
  });
})();
