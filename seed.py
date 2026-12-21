# Пренася данни от експорт (db_list as_file, по един JSON на ред с "id" и "data") в сървъра през неговия API.
# Употреба: python seed.py <адрес> <потребител> <парола> cars=<файл> tanks=<файл> [jobs=<файл>] [meta=<файл>]
import sys, json, urllib.request, urllib.parse, http.cookiejar, time
base, user, pw = sys.argv[1].rstrip('/'), sys.argv[2], sys.argv[3]
cj = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
for i in range(12):
    try:
        op.open(base + '/healthz', timeout=60).read(); break
    except Exception:
        time.sleep(10)
r = op.open(urllib.request.Request(base + '/login', data=urllib.parse.urlencode({'username': user, 'password': pw, 'next': '/'}).encode(), method='POST'), timeout=60)
if not any(c.name == 'gps_s' for c in cj):
    sys.exit('Входът не успя')
n = 0
for arg in sys.argv[4:]:
    coll, path = arg.split('=', 1)
    for line in open(path, encoding='utf-8'):
        line = line.strip()
        if not line:
            continue
        o = json.loads(line)
        if not (isinstance(o, dict) and isinstance(o.get('data'), dict) and o.get('id')):
            continue
        req = urllib.request.Request(f"{base}/api/doc/{coll}/{urllib.parse.quote(str(o['id']), safe='')}", data=json.dumps(o['data'], ensure_ascii=False).encode(),
                                     method='PUT', headers={'Content-Type': 'application/json', 'X-GPS': '1'})
        for t in range(4):
            try:
                op.open(req, timeout=60).read(); n += 1; break
            except Exception as e:
                if t == 3: raise
                time.sleep(2 + t * 3)
print('пренесени записи:', n)
