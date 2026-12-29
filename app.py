# Сървър за приложението „Трансфер към LocTracker“.
# Пази данните в Postgres (DATABASE_URL) или, ако няма такъв, в локален SQLite файл (само за проба).
# Настройки (променливи на средата):
#   DATABASE_URL   postgresql://...   (Neon)
#   SECRET_KEY     дълъг случаен низ за подписване на входа
#   USERS          име:salt:hash;име2:salt:hash   (hash = pbkdf2_hmac sha256, 200000 пъти, hex)
#   ANTHROPIC_API_KEY   по желание: включва четенето на талон/номер от снимка
#   LT_USER, LT_PASS    по желание: потребител и парола за LocTracker API (автоматична проверка дали колата работи)
import os, re, json, time, hmac, base64, hashlib, secrets, threading, datetime, html
from urllib.parse import parse_qs, quote
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, Response, FileResponse, PlainTextResponse

import spravka

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, 'static')
DB_URL = os.environ.get('DATABASE_URL', '').strip()
SECRET = (os.environ.get('SECRET_KEY') or '').encode() or secrets.token_bytes(32)
VISION_KEY = os.environ.get('ANTHROPIC_API_KEY', '').strip()
ITER = 200000
COLLS = {'cars', 'jobs', 'tanks', 'meta'}
ID_RE = re.compile(r'^[A-Za-z0-9_.\-]{1,80}$')
BLOB_RE = re.compile(r'^[A-Za-z0-9_\-]{10,64}$')
MAX_DOC = 256 * 1024
MAX_BLOB = 8 * 1024 * 1024
COOKIE = 'gps_s'


def parse_users(s):
    out = {}
    for part in (s or '').split(';'):
        bits = part.strip().split(':')
        if len(bits) == 3 and bits[0]:
            out[bits[0].strip().lower()] = (bits[1].strip(), bits[2].strip().lower())
    return out


USERS = parse_users(os.environ.get('USERS', ''))


def pw_hash(pw, salt):
    return hashlib.pbkdf2_hmac('sha256', pw.encode(), salt.encode(), ITER).hex()


# ---------------- база ----------------
class DB:
    def __init__(self, url):
        self.url = url
        self.pg = url.startswith('postgres')
        self.lock = threading.Lock()
        self.conn = None
        self.seq = None
        with self.lock:
            self._connect()
            self._init()

    def _connect(self):
        if not self.url and os.environ.get('RENDER'):
            raise RuntimeError('DATABASE_URL липсва')  # на Render не се пази нищо в локален файл
        if self.pg:
            import psycopg
            self.conn = psycopg.connect(self.url, autocommit=False, connect_timeout=15)
        else:
            import sqlite3
            self.conn = sqlite3.connect(self.url or os.path.join(HERE, 'local.db'), check_same_thread=False)

    def _q(self, sql):
        return sql if self.pg else sql.replace('%s', '?')

    def _run(self, fn):
        # една връзка, пазена с ключалка; при прекъсната връзка (Neon заспива) се свързва отново веднъж
        with self.lock:
            for attempt in (0, 1):
                try:
                    if self.conn is None:
                        self._connect()
                    cur = self.conn.cursor()
                    try:
                        res = fn(cur)
                        self.conn.commit()
                        return res
                    except Exception:
                        try:
                            self.conn.rollback()
                        except Exception:
                            pass
                        raise
                except Exception as e:
                    if attempt == 0 and self._is_conn_error(e):
                        try:
                            self.conn.close()
                        except Exception:
                            pass
                        self.conn = None
                        continue
                    raise

    def _is_conn_error(self, e):
        if not self.pg:
            return False
        import psycopg
        return isinstance(e, (psycopg.OperationalError, psycopg.InterfaceError))

    def _init(self):
        blob = 'BYTEA' if self.pg else 'BLOB'
        cur = self.conn.cursor()
        cur.execute('CREATE TABLE IF NOT EXISTS gps_docs (coll TEXT NOT NULL, id TEXT NOT NULL, data TEXT, del SMALLINT NOT NULL DEFAULT 0, seq BIGINT NOT NULL, updated BIGINT NOT NULL, PRIMARY KEY (coll, id))')
        cur.execute('CREATE INDEX IF NOT EXISTS gps_docs_seq ON gps_docs (seq)')
        cur.execute(f'CREATE TABLE IF NOT EXISTS gps_blobs (id TEXT PRIMARY KEY, mime TEXT NOT NULL, data {blob} NOT NULL, created BIGINT NOT NULL)')
        cur.execute('CREATE TABLE IF NOT EXISTS gps_ctr (k SMALLINT PRIMARY KEY, n BIGINT NOT NULL)')
        cur.execute(self._q('INSERT INTO gps_ctr (k, n) VALUES (1, 0) ON CONFLICT (k) DO NOTHING'))
        cur.execute('SELECT n FROM gps_ctr WHERE k = 1')
        self.seq = int(cur.fetchone()[0])
        self.conn.commit()

    def _next(self, cur):
        # редът в gps_ctr се заключва до края на записа, затова номерата идват подред
        cur.execute('UPDATE gps_ctr SET n = n + 1 WHERE k = 1 RETURNING n')
        return int(cur.fetchone()[0])

    def sync(self, since):
        if self.seq is not None and since >= self.seq:
            return self.seq, []

        def fn(cur):
            cur.execute(self._q('SELECT coll, id, data, del, seq FROM gps_docs WHERE seq > %s ORDER BY seq'), (since,))
            rows = cur.fetchall()
            cur.execute('SELECT n FROM gps_ctr WHERE k = 1')
            return int(cur.fetchone()[0]), rows
        n, rows = self._run(fn)
        self.seq = n
        docs = []
        for c, i, d, x, s in rows:
            if x:
                docs.append({'c': c, 'id': i, 'x': 1})
            else:
                try:
                    docs.append({'c': c, 'id': i, 'd': json.loads(d)})
                except Exception:
                    pass
        return n, docs

    def put(self, coll, did, data_json, deleted=False):
        now = int(time.time() * 1000)

        def fn(cur):
            n = self._next(cur)
            cur.execute(self._q('INSERT INTO gps_docs (coll, id, data, del, seq, updated) VALUES (%s, %s, %s, %s, %s, %s) '
                                'ON CONFLICT (coll, id) DO UPDATE SET data = excluded.data, del = excluded.del, seq = excluded.seq, updated = excluded.updated'),
                        (coll, did, None if deleted else data_json, 1 if deleted else 0, n, now))
            return n
        n = self._run(fn)
        self.seq = max(self.seq or 0, n)
        return n

    def all(self, coll):
        def fn(cur):
            cur.execute(self._q('SELECT id, data FROM gps_docs WHERE coll = %s AND del = 0'), (coll,))
            return cur.fetchall()
        out = {}
        for i, d in self._run(fn):
            try:
                out[i] = json.loads(d)
            except Exception:
                pass
        return out

    def blob_put(self, bid, mime, data):
        def fn(cur):
            cur.execute(self._q('INSERT INTO gps_blobs (id, mime, data, created) VALUES (%s, %s, %s, %s)'), (bid, mime, data, int(time.time() * 1000)))
        self._run(fn)

    def blob_get(self, bid):
        def fn(cur):
            cur.execute(self._q('SELECT mime, data FROM gps_blobs WHERE id = %s'), (bid,))
            return cur.fetchone()
        r = self._run(fn)
        return (r[0], bytes(r[1])) if r else None


db = None
db_err = ''


def get_db():
    global db, db_err
    if db is None:
        try:
            db = DB(DB_URL)
            db_err = ''
        except Exception as e:
            db_err = type(e).__name__
            raise
    return db


# ---------------- вход ----------------
def sign(user, exp):
    msg = f'{user}.{exp}'.encode()
    return hmac.new(SECRET, msg, hashlib.sha256).hexdigest()


def make_token(user, exp):
    return f'{user}.{exp}.{sign(user, exp)}'


def who(req):
    t = req.cookies.get(COOKIE) or ''
    bits = t.split('.')
    if len(bits) != 3:
        return None
    user, exp, sig = bits
    if user not in USERS or not exp.isdigit() or int(exp) < time.time():
        return None
    if not hmac.compare_digest(sig, sign(user, int(exp))):
        return None
    return user


fails = {}
fails_lock = threading.Lock()


def client_ip(req):
    f = req.headers.get('x-forwarded-for', '')
    return f.split(',')[0].strip() if f else (req.client.host if req.client else '?')


def locked_for(ip):
    with fails_lock:
        n, until = fails.get(ip, (0, 0))
        return max(0, int(until - time.time()))


def note_fail(ip):
    with fails_lock:
        n, until = fails.get(ip, (0, 0))
        n += 1
        if n >= 5:
            fails[ip] = (0, time.time() + 60)
        else:
            fails[ip] = (n, until)


def check_login(user, pw):
    u = (user or '').strip().lower()
    rec = USERS.get(u)
    if not rec:
        pw_hash(pw or '', 'x' * 16)  # същото време като при грешна парола
        return None
    return u if hmac.compare_digest(pw_hash(pw or '', rec[0]), rec[1]) else None


def safe_next(n):
    return n if isinstance(n, str) and n.startswith('/') and not n.startswith('//') and '\\' not in n else '/'


def login_page(err='', nxt='/', user=''):
    t = open(os.path.join(STATIC, 'login.html'), encoding='utf-8').read()
    e = lambda s: html.escape(s or '', quote=True)
    t = t.replace('{{ERR}}', e(err)).replace('{{NEXT}}', e(nxt)).replace('{{USER}}', e(user))
    return HTMLResponse(t, headers={'Cache-Control': 'no-store'})


# ---------------- приложение ----------------
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware('http')
async def headers(req: Request, call_next):
    res = await call_next(req)
    res.headers['X-Content-Type-Options'] = 'nosniff'
    res.headers['Referrer-Policy'] = 'same-origin'
    res.headers['X-Frame-Options'] = 'DENY'
    return res


def need_api(req, write=False):
    u = who(req)
    if not u:
        return None, JSONResponse({'code': 'revoked', 'detail': 'Влез отново.'}, status_code=401)
    if write and req.headers.get('x-gps') != '1':
        return None, JSONResponse({'code': 'invalid_argument', 'detail': 'Липсва заглавка.'}, status_code=403)
    return u, None


def db_fail(e):
    return JSONResponse({'code': 'unavailable', 'detail': 'Базата не отговаря.'}, status_code=503)


@app.get('/healthz')
def healthz():
    return PlainTextResponse('ok')


@app.get('/login')
def login_get(req: Request, next: str = '/'):
    if who(req):
        return RedirectResponse(safe_next(next), status_code=303)
    return login_page(nxt=safe_next(next))


@app.post('/login')
async def login_post(req: Request):
    body = (await req.body())[:4096].decode('utf-8', 'replace')
    f = {k: v[0] for k, v in parse_qs(body, keep_blank_values=True).items()}
    nxt = safe_next(f.get('next', '/'))
    user = f.get('username', '')
    ip = client_ip(req)
    wait = locked_for(ip)
    if wait:
        return login_page(f'Твърде много грешни опити. Опитай пак след {wait} секунди.', nxt, user)
    u = check_login(user, f.get('password', ''))
    if not u:
        note_fail(ip)
        return login_page('Грешен потребител или парола.', nxt, user)
    remember = f.get('remember') == '1'
    exp = int(time.time()) + (30 * 86400 if remember else 12 * 3600)
    res = RedirectResponse(nxt, status_code=303)
    res.set_cookie(COOKIE, make_token(u, exp), max_age=30 * 86400 if remember else None, httponly=True,
                   secure=req.url.scheme == 'https' or req.headers.get('x-forwarded-proto') == 'https', samesite='lax', path='/')
    return res


@app.api_route('/logout', methods=['GET', 'POST'])
def logout():
    res = RedirectResponse('/login', status_code=303)
    res.delete_cookie(COOKIE, path='/')
    return res


def page(name):
    return FileResponse(os.path.join(STATIC, name), headers={'Cache-Control': 'no-store'})


@app.get('/')
def index(req: Request):
    if not who(req):
        return RedirectResponse('/login', status_code=303)
    return page('index.html')


@app.get('/shim.js')
def shim():
    return page('shim.js')


@app.get('/spravka')
def spravka_page(req: Request):
    if not who(req):
        return RedirectResponse('/login?next=/spravka', status_code=303)
    try:
        d = get_db()
        cars, jobs, tanks, meta = d.all('cars'), d.all('jobs'), d.all('tanks'), d.all('meta')
    except Exception:
        return HTMLResponse('<p style="font:18px system-ui;padding:24px">Базата не отговаря. Опитай пак след малко.</p>', status_code=503)
    st = meta.get('settings') or {}
    try:
        from zoneinfo import ZoneInfo
        now = datetime.datetime.now(ZoneInfo('Europe/Sofia'))
    except Exception:
        now = datetime.datetime.utcnow() + datetime.timedelta(hours=2)
    out = spravka.build(cars, jobs, tanks, st.get('from') or 'РЕДСПОТ', st.get('to') or 'LocTracker', now.strftime('%d.%m.%Y %H:%M'))
    return HTMLResponse(out, headers={'Cache-Control': 'no-store'})


@app.get('/api/sync')
def sync(req: Request, since: int = 0):
    u, err = need_api(req)
    if err:
        return err
    try:
        n, docs = get_db().sync(max(0, since))
    except Exception as e:
        return db_fail(e)
    return JSONResponse({'seq': n, 'docs': docs}, headers={'Cache-Control': 'no-store'})


def check_path(coll, did):
    return coll in COLLS and bool(ID_RE.match(did))


@app.put('/api/doc/{coll}/{did}')
async def doc_put(coll: str, did: str, req: Request):
    u, err = need_api(req, write=True)
    if err:
        return err
    if not check_path(coll, did):
        return JSONResponse({'code': 'invalid_argument', 'detail': 'Грешен адрес.'}, status_code=400)
    raw = await req.body()
    if len(raw) > MAX_DOC:
        return JSONResponse({'code': 'invalid_argument', 'detail': 'Записът е твърде голям.'}, status_code=413)
    try:
        data = json.loads(raw)
        assert isinstance(data, dict)
    except Exception:
        return JSONResponse({'code': 'invalid_argument', 'detail': 'Грешни данни.'}, status_code=400)
    try:
        n = get_db().put(coll, did, json.dumps(data, ensure_ascii=False, separators=(',', ':')))
    except Exception as e:
        return db_fail(e)
    return {'seq': n}


@app.delete('/api/doc/{coll}/{did}')
def doc_del(coll: str, did: str, req: Request):
    u, err = need_api(req, write=True)
    if err:
        return err
    if not check_path(coll, did):
        return JSONResponse({'code': 'invalid_argument', 'detail': 'Грешен адрес.'}, status_code=400)
    try:
        n = get_db().put(coll, did, None, deleted=True)
    except Exception as e:
        return db_fail(e)
    return {'seq': n}


@app.post('/api/blob')
async def blob_put(req: Request):
    u, err = need_api(req, write=True)
    if err:
        return err
    mime = (req.headers.get('content-type') or '').split(';')[0].strip().lower()
    if mime not in ('image/jpeg', 'image/png', 'image/webp'):
        return JSONResponse({'code': 'invalid_argument', 'detail': 'Само снимки.'}, status_code=415)
    raw = await req.body()
    if not raw or len(raw) > MAX_BLOB:
        return JSONResponse({'code': 'quota_or_state', 'detail': 'Снимката е твърде голяма.'}, status_code=413)
    bid = secrets.token_urlsafe(18)
    try:
        get_db().blob_put(bid, mime, raw)
    except Exception as e:
        return JSONResponse({'code': 'store_unavailable', 'detail': 'Базата не отговаря.'}, status_code=503)
    return {'id': bid}


@app.get('/_blob/{bid}')
def blob_get(bid: str, req: Request):
    if not who(req):
        return Response(status_code=401)
    if not BLOB_RE.match(bid):
        return Response(status_code=404)
    try:
        r = get_db().blob_get(bid)
    except Exception:
        return Response(status_code=503)
    if not r:
        return Response(status_code=404)
    return Response(r[1], media_type=r[0], headers={'Cache-Control': 'private, max-age=31536000, immutable'})


# ---------------- LocTracker ----------------
# Пита LocTracker кои устройства има и кога всяко е пратило последната си позиция.
# Списъкът с устройства LocTracker позволява най-много веднъж на 5 минути, затова се пази 10 минути.
LT_USER = os.environ.get('LT_USER', '').strip()
LT_PASS = os.environ.get('LT_PASS', '').strip()
LT_BASE = 'https://locator.lt/LoctrackerFieldService/REST/v1/'
lt_cache = {'dev': (0, None), 'pos': (0, None), 'tacho': (0, None)}
lt_sum = {}  # номер на устройство -> (време, разход за 7 дни)
lt_lock = threading.Lock()


class LtError(Exception):
    pass


def lt_get(what, extra=''):
    import urllib.request, urllib.error
    url = LT_BASE + quote(LT_USER, safe='') + '/' + what + '?password=' + quote(LT_PASS, safe='') + extra
    req = urllib.request.Request(url, headers={'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            data = json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        try:
            data = json.loads(e.read().decode('utf-8'))
        except Exception:
            raise LtError(f'LocTracker отговори с грешка {e.code}.')
    except Exception:
        raise LtError('LocTracker не отговаря.')
    if not isinstance(data, dict) or data.get('status') not in (200, None):
        d = data if isinstance(data, dict) else {}
        raise LtError('LocTracker: ' + str(d.get('errorDescription') or d.get('errorCode') or 'грешка'))
    return data


def lt_fetch():
    now = time.time()
    with lt_lock:
        t, dev = lt_cache['dev']
        if dev is None or now - t > 600:
            dev = lt_get('devices').get('devices') or []
            lt_cache['dev'] = (now, dev)
        t, pos = lt_cache['pos']
        if pos is None or now - t > 60:
            pos = lt_get('positions').get('positions') or []
            lt_cache['pos'] = (now, pos)
        t, tacho = lt_cache['tacho']
        if tacho is None or now - t > 60:
            try:
                tacho = lt_get('tachographs/state').get('tachographsState') or []
            except LtError:
                tacho = []  # без тахо модул LocTracker може да върне грешка; не спира проверката
            lt_cache['tacho'] = (now, tacho)
    return dev, pos, tacho


def num_or_none(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


@app.get('/api/lt')
def lt_check(req: Request):
    u, err = need_api(req)
    if err:
        return err
    if not (LT_USER and LT_PASS):
        return JSONResponse({'code': 'not_configured', 'detail': 'Връзката с LocTracker не е настроена.'}, status_code=404)
    try:
        dev, pos, tacho = lt_fetch()
    except LtError as e:
        return JSONResponse({'code': 'unavailable', 'detail': str(e)}, status_code=502)
    last = {}
    for p in pos:
        if isinstance(p, dict) and p.get('deviceNumber') is not None:
            last[str(p['deviceNumber'])] = p
    tmap = {}
    for x in tacho:
        if isinstance(x, dict) and x.get('deviceNumber') is not None:
            tmap[str(x['deviceNumber'])] = x
    rows = []
    for d in dev:
        if not isinstance(d, dict):
            continue
        num = str(d.get('number') or '')
        p = last.get(num) or {}
        t = p.get('time')
        rows.append({
            'plate': d.get('registrationNumber') or '',
            'name': d.get('name') or '',
            'imei': num if re.fullmatch(r'\d{15}', num) else '',
            'cells': [d.get('registrationNumber') or '', d.get('name') or '', num],
            't': int(t) if isinstance(t, (int, float)) else 0,
            'online': None if t else False,
            'speed': p.get('speed'),
            'ign': p.get('ignitionState'),
            'dev': num,
            'odo': num_or_none(p.get('odometerValue')),
            'fuel': num_or_none(p.get('fuelLevel')) if p.get('fuelLevel') is not None else (
                (num_or_none(p.get('fuelLevelTank1')) or 0) + (num_or_none(p.get('fuelLevelTank2')) or 0) or None),
            'tacho': lt_tacho(tmap.get(num), p),
        })
    return JSONResponse({'rows': rows, 'devices': len(dev), 'positions': len(pos), 'at': int(time.time() * 1000)},
                        headers={'Cache-Control': 'no-store'})


def lt_tacho(x, p):
    # тахо данни: състояние от tachographs/state или поне карта на шофьор в позицията
    if isinstance(x, dict):
        return {'st': x.get('status'), 'drv': str(x.get('driverName') or x.get('driverId') or '')[:60], 't': x.get('time') or 0}
    if p.get('driver1ID') or p.get('driver1LastInsert'):
        return {'st': None, 'drv': str(p.get('driver1ID') or '')[:60], 't': p.get('driver1LastInsert') or 0}
    return None


@app.get('/api/lt/summary')
def lt_summary(req: Request, devs: str = ''):
    # разход на гориво за последните 7 дни (отчет period-summary), по едно устройство; пази се 3 часа
    u, err = need_api(req)
    if err:
        return err
    if not (LT_USER and LT_PASS):
        return JSONResponse({'code': 'not_configured'}, status_code=404)
    want = [x for x in devs.split(';') if x and ID_RE.match(x)][:30]
    now = time.time()
    to = int(now * 1000)
    out = {}
    for dn in want:
        t, v = lt_sum.get(dn, (0, None))
        if v is None or now - t > 3 * 3600:
            try:
                r = lt_get('reports/period-summary/' + quote(dn, safe=''), f'&from={to - 7 * 86400000}&to={to}')
                ps = ((r.get('periodSummaryReport') or {}).get('periodSummary')) or {}
                can = bool(ps.get('canDataAvailable')) and ps.get('canFuelUsed') is not None
                km = (ps.get('canDistance') if can else ps.get('gpsDistance')) or 0
                v = {'l100': num_or_none(ps.get('canAverageFuelUsage') if can else ps.get('gpsAverageFuelUsage')),
                     'used': num_or_none(ps.get('canFuelUsed') if can else ps.get('counterFuelUsed')),
                     'km': round(km / 1000, 1) if isinstance(km, (int, float)) else None,
                     'src': 'CAN' if can else 'GPS', 'days': 7, 'at': to}
            except LtError:
                v = {'err': 1, 'at': to}
            lt_sum[dn] = (now - (3 * 3600 - 600) if v.get('err') else now, v)  # при грешка опитва пак след 10 мин
        out[dn] = v
    return {'sum': out}



# ---------- автоматично отбелязване от сървъра ----------
# Сам проверява на всеки 10 минути, докато сървърът е буден. Събужда го и GitHub Actions на 30 минути.
# Колата със свежа позиция (до 48 ч) става „работи“, завършената смяна се потвърждава,
# а одометърът, горивото, тахографът и разходът се пазят в car.lt.d.
FRESH_MS = 48 * 3600 * 1000
LAT = {'А': 'A', 'В': 'B', 'Е': 'E', 'К': 'K', 'М': 'M', 'Н': 'H', 'О': 'O', 'Р': 'P', 'С': 'C', 'Т': 'T', 'У': 'Y', 'Х': 'X'}
PLATE_RE = re.compile(r'(^|[^A-Z0-9])([ABEKMHOPCTYX]{1,2})[\s-]?(\d{4})[\s-]?([ABEKMHOPCTYX]{2})(?![A-Z0-9])')
apply_lock = threading.Lock()
last_apply = {'at': 0, 'res': None}


def pkey(x):
    t = re.sub(r'[\s.\-]', '', str(x or '').upper())
    return ''.join(LAT.get(ch, ch) for ch in t)


def extract_plate(x):
    t = ''.join(LAT.get(ch, ch) for ch in str(x or '').upper())
    m = PLATE_RE.search(t)
    return m.group(2) + m.group(3) + m.group(4) if m else ''


def sofia_stamp(ms):
    try:
        from zoneinfo import ZoneInfo
        d = datetime.datetime.fromtimestamp(ms / 1000, ZoneInfo('Europe/Sofia'))
        n = datetime.datetime.now(ZoneInfo('Europe/Sofia'))
    except Exception:
        d = datetime.datetime.utcfromtimestamp(ms / 1000) + datetime.timedelta(hours=2)
        n = datetime.datetime.utcnow() + datetime.timedelta(hours=2)
    hm = d.strftime('%H:%M')
    if d.date() == n.date():
        return 'днес ' + hm
    return d.strftime('%d.%m') + ('.' + str(d.year) if d.year != n.year else '') + ' ' + hm


def lt_rows():
    dev, pos, tacho = lt_fetch()
    last = {str(p['deviceNumber']): p for p in pos if isinstance(p, dict) and p.get('deviceNumber') is not None}
    tmap = {str(x['deviceNumber']): x for x in tacho if isinstance(x, dict) and x.get('deviceNumber') is not None}
    rows = []
    for d in dev:
        if not isinstance(d, dict):
            continue
        n = str(d.get('number') or '')
        p = last.get(n) or {}
        t = p.get('time') if isinstance(p.get('time'), (int, float)) else 0
        fuel = num_or_none(p.get('fuelLevel'))
        if fuel is None:
            f = (num_or_none(p.get('fuelLevelTank1')) or 0) + (num_or_none(p.get('fuelLevelTank2')) or 0)
            fuel = f or None
        # данни от CAN шината: обороти, брояч на гориво от CAN, натоварване по оси
        can = {k: num_or_none(p.get(f)) for k, f in (('rpm', 'engineRPM'), ('cfc', 'canFuelCounter'), ('ax', 'axis1Weight'))}
        can = {k: v for k, v in can.items() if v}
        rows.append({'cells': [d.get('registrationNumber') or '', d.get('name') or '', n], 'dev': n, 't': int(t or 0),
                     'odo': num_or_none(p.get('odometerValue')), 'fuel': fuel, 'tacho': lt_tacho(tmap.get(n), p), 'can': can or None})
    return rows, len(dev)


def lt_cons_for(devnums):
    now = time.time()
    to = int(now * 1000)
    out = {}
    for dn in devnums[:30]:
        t, v = lt_sum.get(dn, (0, None))
        if v is None or now - t > 3 * 3600:
            try:
                r = lt_get('reports/period-summary/' + quote(dn, safe=''), f'&from={to - 7 * 86400000}&to={to}')
                ps = ((r.get('periodSummaryReport') or {}).get('periodSummary')) or {}
                can = bool(ps.get('canDataAvailable')) and ps.get('canFuelUsed') is not None
                km = (ps.get('canDistance') if can else ps.get('gpsDistance')) or 0
                v = {'l100': num_or_none(ps.get('canAverageFuelUsage') if can else ps.get('gpsAverageFuelUsage')),
                     'used': num_or_none(ps.get('canFuelUsed') if can else ps.get('counterFuelUsed')),
                     'km': round(km / 1000, 1) if isinstance(km, (int, float)) else None,
                     'src': 'CAN' if can else 'GPS', 'days': 7, 'at': to}
            except LtError:
                v = {'err': True, 'at': to}
            lt_sum[dn] = (now - (3 * 3600 - 600) if v.get('err') else now, v)
        out[dn] = v
    return out


def lt_apply(min_gap=120):
    """Проверява в LocTracker и записва резултата. Връща кратък отчет."""
    if not (LT_USER and LT_PASS):
        raise LtError('Връзката с LocTracker не е настроена.')
    if not apply_lock.acquire(timeout=60):
        raise LtError('Проверката вече върви.')
    try:
        nowms = int(time.time() * 1000)
        if last_apply['res'] and nowms - last_apply['at'] < min_gap * 1000:
            return last_apply['res']
        d = get_db()
        rows, ndev = lt_rows()
        cars = d.all('cars')
        jobs = d.all('jobs')
        byK, byI = {}, {}
        for cid, c in cars.items():
            if c.get('plate'):
                byK[pkey(c['plate'])] = cid
            im = re.sub(r'\D', '', str(c.get('imei') or ''))
            if len(im) == 15:
                byI[im] = cid
        best, not_ours = {}, 0
        for r in rows:
            cid = None
            for x in r['cells']:
                k = pkey(x)
                if k and k in byK:
                    cid = byK[k]; break
            if not cid:
                for x in r['cells']:
                    k = extract_plate(x)
                    if k and k in byK:
                        cid = byK[k]; break
            if not cid:
                for x in r['cells']:
                    m = re.search(r'\d{15}', str(x))
                    if m and m.group(0) in byI:
                        cid = byI[m.group(0)]; break
            if not cid:
                not_ours += 1
                continue
            r['ok'] = bool(r['t']) and nowms - r['t'] <= FRESH_MS
            b = best.get(cid)
            if not b or (not b['ok'] and r['ok']) or (b['ok'] == r['ok'] and r['t'] > b['t']):
                best[cid] = r
        # разход за колите, които работят, чакат или са в процес
        want = []
        for cid, r in best.items():
            c = cars[cid]
            if r['ok'] or c.get('fin') or c.get('wz') or c.get('ltok'):
                want.append(r['dev'])
        cons = lt_cons_for(want) if want else {}
        ok_n = new_ok = conf_n = 0
        for cid, r in best.items():
            c = cars[cid]
            old = c.get('lt') if isinstance(c.get('lt'), dict) else {}
            od = old.get('d') if isinstance(old.get('d'), dict) else {}
            dd = {'dev': r['dev'], 'odo': r['odo'], 'fuel': r['fuel'], 'tacho': r['tacho'], 'can': r.get('can'),
                  'cons': cons.get(r['dev']) or (od.get('cons') if od.get('dev') == r['dev'] else None)}
            last = sofia_stamp(r['t']) if r['t'] else ''
            if r['ok']:
                ok_n += 1
            changed = (old.get('ok') != r['ok'] or old.get('when') != r['t'] or od != dd or nowms - (old.get('at') or 0) > 3600 * 1000)
            c['lt'] = {'at': nowms, 'ok': r['ok'], 'when': r['t'], 'last': last, 'src': 'автоматично', 'imei': '', 'd': dd}
            if r['ok'] and not c.get('ltok'):
                changed = True
                new_ok += 1
                c['ltok'] = nowms
                log = c.get('log') if isinstance(c.get('log'), list) else []
                log.append({'t': nowms, 'm': f'Вижда се в LocTracker — последни данни {last} (автоматично)'})
                c['log'] = log[-80:]
                if c.get('fin') and not c.get('conf') and not c.get('wz'):
                    c['conf'] = nowms
                    conf_n += 1
                    mine = [(j.get('at') or 0, jid) for jid, j in jobs.items() if j.get('car') == cid]
                    if mine:
                        jid = max(mine)[1]
                        j = jobs[jid]
                        if not j.get('conf'):
                            j['conf'] = nowms
                            j['ltlast'] = last
                            j['updated'] = nowms
                            j['rev'] = (j.get('rev') or 0) + 1
                            j['cid'] = 'server'
                            d.put('jobs', jid, json.dumps(j, ensure_ascii=False, separators=(',', ':')))
            if changed:
                c['updated'] = nowms
                c['rev'] = (c.get('rev') or 0) + 1
                c['cid'] = 'server'
                d.put('cars', cid, json.dumps(c, ensure_ascii=False, separators=(',', ':')))
        meta = d.all('meta').get('settings') or {}
        meta.update({'ltAt': nowms, 'ltN': ndev, 'ltM': len(best), 'ltOk': ok_n, 'ltSrc': 'автоматично',
                     'updated': nowms, 'rev': (meta.get('rev') or 0) + 1, 'cid': 'server'})
        d.put('meta', 'settings', json.dumps(meta, ensure_ascii=False, separators=(',', ':')))
        res = {'devices': ndev, 'found': len(best), 'ok': ok_n, 'newOk': new_ok, 'conf': conf_n, 'notOurs': not_ours, 'at': nowms}
        last_apply.update(at=nowms, res=res)
        return res
    finally:
        apply_lock.release()


@app.post('/api/lt/apply')
def lt_apply_route(req: Request):
    u, err = need_api(req, write=True)
    if err:
        return err
    try:
        return lt_apply()
    except LtError as e:
        return JSONResponse({'code': 'unavailable', 'detail': str(e)}, status_code=502)
    except Exception:
        return JSONResponse({'code': 'unavailable', 'detail': 'Проверката не успя.'}, status_code=503)


def lt_loop():
    time.sleep(20)
    while True:
        try:
            if LT_USER and LT_PASS and DB_URL:
                lt_apply(min_gap=300)
        except Exception:
            pass
        time.sleep(600)


@app.on_event('startup')
def start_lt_loop():
    if os.environ.get('LT_LOOP', '1') != '0':
        threading.Thread(target=lt_loop, daemon=True).start()


@app.get('/api/tech.pdf')
def tech_pdf(req: Request, lang: str = 'bg', all: int = 0):
    # PDF за техниците: рег. номер и кои данни от LocTracker не идват
    u, err = need_api(req)
    if err:
        return err
    try:
        import techpdf
        d = get_db()
        meta = d.all('meta').get('settings') or {}
        data = techpdf.build(d.all('cars'), d.all('tanks'), 'en' if lang == 'en' else 'bg', only_bad=not all, tac=meta.get('tac'))
    except Exception as e:
        return db_fail(e)
    day = datetime.datetime.utcnow().strftime('%Y-%m-%d')
    name = ('LocTracker-problems-' if lang == 'en' else 'LocTracker-problemi-') + day + '.pdf'
    return Response(data, media_type='application/pdf',
                    headers={'Content-Disposition': f'attachment; filename="{name}"', 'Cache-Control': 'no-store'})


@app.get('/api/config')
def config(req: Request):
    u, err = need_api(req)
    if err:
        return err
    return {'user': u, 'vision': bool(VISION_KEY), 'lt': bool(LT_USER and LT_PASS)}


@app.post('/api/vision')
async def vision(req: Request):
    u, err = need_api(req, write=True)
    if err:
        return err
    if not VISION_KEY:
        return JSONResponse({'code': 'not_declared', 'detail': 'Четенето от снимка не е включено.'}, status_code=404)
    try:
        body = json.loads(await req.body())
        prompt = str(body['prompt'])[:4000]
        img = str(body['image'])
        mime = body.get('mime') or 'image/jpeg'
        assert mime in ('image/jpeg', 'image/png', 'image/webp') and len(img) < 11_000_000
    except Exception:
        return JSONResponse({'code': 'invalid_argument', 'detail': 'Грешни данни.'}, status_code=400)
    import anthropic
    from starlette.concurrency import run_in_threadpool

    def call():
        client = anthropic.Anthropic(api_key=VISION_KEY)
        return client.beta.messages.create(
            model='claude-opus-5-5',
            max_tokens=8000,
            betas=['server-side-fallback-2026-07-01'],
            fallbacks='default',
            output_config={'effort': 'low'},
            messages=[{'role': 'user', 'content': [
                {'type': 'image', 'source': {'type': 'base64', 'media_type': mime, 'data': img}},
                {'type': 'text', 'text': prompt},
            ]}],
        )
    try:
        resp = await run_in_threadpool(call)
    except anthropic.RateLimitError:
        return JSONResponse({'code': 'rate_limited'}, status_code=429)
    except anthropic.BadRequestError:
        return JSONResponse({'code': 'image_rejected'}, status_code=400)
    except anthropic.AuthenticationError:
        return JSONResponse({'code': 'not_granted'}, status_code=403)
    except (anthropic.APIStatusError, anthropic.APIConnectionError):
        return JSONResponse({'code': 'unavailable'}, status_code=503)
    if resp.stop_reason == 'refusal':
        return JSONResponse({'code': 'refused'}, status_code=422)
    text = ''.join(b.text for b in resp.content if b.type == 'text')
    a, b = text.find('{'), text.rfind('}')
    if a < 0 or b <= a:
        return JSONResponse({'code': 'empty_completion' if not text.strip() else 'invalid_json'}, status_code=422)
    try:
        return JSONResponse(json.loads(text[a:b + 1]))
    except Exception:
        return JSONResponse({'code': 'invalid_json'}, status_code=422)
