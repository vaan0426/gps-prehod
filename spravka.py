# Прави страницата „Напредък“ от данните на приложението „Трансфер към LocTracker“.
# Сървърна версия: build() получава речници {id: данни} от базата.
import json, html, datetime

LAT = {'А':'A','В':'B','Е':'E','К':'K','М':'M','Н':'H','О':'O','Р':'P','С':'C','Т':'T','У':'Y','Х':'X'}
def pkey(s):
    s = ''.join(str(s or '').upper().split()).replace('.', '').replace('-', '')
    return ''.join(LAT.get(c, c) for c in s)

def _unused_load(path):
    out = {}
    if not path or path == '-':
        return out
    with open(path, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            o = json.loads(line)
            if isinstance(o, dict) and isinstance(o.get('data'), dict) and o.get('id'):
                out[str(o['id'])] = o['data']
    return out


def build(cars, jobs, tanks, FROM='РЕДСПОТ', TO='LocTracker', now_str=''):
    e = lambda s: html.escape(str(s or ''), quote=True)
    TYP = {'sim': 'Смяна на SIM карта', 'dev': 'Ново устройство'}

    def status(c):
        if c.get('wz'): return 'prog'
        if c.get('ltok'): return 'ok' if c.get('fin') else 'seen'
        if c.get('fin'): return 'wait'
        return 'new'

    def bg(d):
        return '.'.join(reversed(d.split('-'))) if isinstance(d, str) and len(d) == 10 else ''

    def ms_date(t):
        try:
            return datetime.datetime.fromtimestamp(int(t) / 1000).strftime('%d.%m.%Y')
        except Exception:
            return ''

    last_job = {}
    for jid, j in jobs.items():
        cid = j.get('car')
        if cid and (cid not in last_job or (j.get('at') or 0) > (last_job[cid].get('at') or 0)):
            last_job[cid] = j

    rows, rest = [], []
    cnt = {'ok': 0, 'seen': 0, 'wait': 0, 'prog': 0, 'new': 0}
    for cid, c in cars.items():
        s = status(c); cnt[s] += 1
        plate = c.get('plate') or 'без номер'
        t = tanks.get('p-' + pkey(c.get('plate')), {})
        veh = ' '.join(x for x in [c.get('make') or t.get('make') or '', c.get('vmodel') or ''] if x)
        if c.get('year'): veh = (veh + ', ' if veh else '') + str(c.get('year')) + ' г.'
        if s in ('ok', 'seen', 'wait'):
            j = last_job.get(cid)
            rows.append({'plate': plate, 'veh': veh, 'what': TYP.get(j.get('type'), 'Смяна') if j else 'без записана смяна',
                         'date': bg(c.get('fin')) or ms_date(c.get('ltok')), 'ok': s != 'wait'})
        else:
            rest.append((plate, s))

    rows.sort(key=lambda r: pkey(r['plate']))
    rest.sort(key=lambda r: pkey(r[0]))
    n = len(cars); ok = cnt['ok'] + cnt['seen']; wait = cnt['wait']; prog = cnt['prog']; new = cnt['new']
    pct = lambda x: f'{(x / n * 100):.1f}' if n else '0'
    now = now_str
    done_pct = round(ok / n * 100) if n else 0

    table = ''.join(
        f'<tr><td><b>{e(r["plate"])}</b></td><td>{e(r["veh"]) or "—"}</td><td>{e(r["what"])}</td><td>{e(r["date"])}</td>'
        f'<td><span class="t {"ok" if r["ok"] else "w"}">{"работи" if r["ok"] else "чака потвърждение"}</span></td></tr>'
        for r in rows)
    chips = ''.join(f'<li class="{"p" if s == "prog" else ""}">{e(p)}{"<small>в процес</small>" if s == "prog" else ""}</li>' for p, s in rest)

    page = f'''<!DOCTYPE html>
    <html lang="bg">
    <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Напредък: прехвърляне към {e(TO)}</title>
    <meta name="claude:search" content="Справка за напредъка по прехвърлянето на автопарк от една GPS система към {e(TO)}: колко коли вече работят, колко чакат потвърждение и колко остават. Голям брояч, лента на напредъка, таблица на направените коли с дата и какво е сменено, и списък на оставащите номера.">
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Hanken+Grotesk:wght@400;500;700;800&display=swap" rel="stylesheet">
    <style>
    :root{{color-scheme:light dark;--bg:light-dark(#fff,#1a1a19);--ink:light-dark(#111,#f1f0ea);--mut:light-dark(#5a5a56,#aaa9a2);--pl:light-dark(#d8d8d4,#2c2c2a);--pl2:light-dark(#f1f1ee,#222221);--ln:light-dark(#111,#ecebe5);--ok:light-dark(#13803a,#4fd282);--wait:light-dark(#9a5800,#f3b14a)}}
    :root[data-theme=light]{{color-scheme:light}}:root[data-theme=dark]{{color-scheme:dark}}
    *{{box-sizing:border-box;min-width:0}}
    body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 'Hanken Grotesk',system-ui,-apple-system,'Segoe UI',sans-serif;overflow-x:clip}}
    .band{{padding:clamp(22px,4vw,48px) max(5vw,16px)}}
    .wrap{{max-width:1040px;margin:0 auto}}
    p{{margin:0}}
    .mut{{color:var(--mut)}}
    .eyebrow{{font-size:16px;font-weight:500;margin-bottom:6px}}
    h1{{font-size:clamp(28px,4.6vw,48px);line-height:1.05;font-weight:800;margin:0}}
    h2{{font-size:24px;line-height:1.15;margin:0 0 12px;font-weight:800}}
    .when{{margin-top:8px;color:var(--mut);font-size:15px}}
    .big{{font-size:clamp(64px,12vw,140px);font-weight:800;line-height:.92;letter-spacing:-.035em;margin-top:22px}}
    .big span{{font-size:.34em;font-weight:500;letter-spacing:0}}
    .lbl{{font-size:19px;margin-top:6px}}
    .bar{{display:flex;height:24px;background:var(--pl);border-radius:4px;overflow:hidden;margin-top:18px}}
    .bar i{{display:block;height:100%}}
    .cnts{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-top:18px}}
    @media(max-width:700px){{.cnts{{grid-template-columns:repeat(2,minmax(0,1fr))}}}}
    .cnts div{{border:2px solid var(--pl);border-radius:10px;padding:12px 14px}}
    .cnts b{{display:block;font-size:clamp(30px,5vw,46px);line-height:1;font-weight:800}}
    .cnts span{{font-size:15px}}
    .cnts .ok b{{color:var(--ok)}}.cnts .w b{{color:var(--wait)}}
    .key{{display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:10px;font-size:14px;color:var(--mut)}}
    .key i{{display:inline-block;width:12px;height:12px;border-radius:2px;margin-right:6px;vertical-align:-1px}}
    .low{{background:var(--pl2)}}
    table{{width:100%;border-collapse:collapse}}
    th{{text-align:start;font-size:14px;color:var(--mut);font-weight:500;padding:8px;border-bottom:2px solid var(--ln)}}
    td{{padding:10px 8px;border-bottom:1px solid var(--pl);vertical-align:top}}
    .t{{font-weight:700;white-space:nowrap}}.t.ok{{color:var(--ok)}}.t.w{{color:var(--wait)}}
    .empty{{font-size:20px;font-weight:700;padding:8px 0}}
    details summary{{cursor:pointer;font-size:22px;font-weight:800;padding:6px 0}}
    .chips{{list-style:none;margin:14px 0 0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:8px}}
    .chips li{{border:1.5px solid var(--pl);border-radius:6px;padding:6px 10px;font-weight:700;background:var(--bg)}}
    .chips li.p{{border-color:var(--ln)}}
    .chips small{{display:block;font-weight:500;color:var(--mut);font-size:13px}}
    @media(max-width:600px){{table{{font-size:14px}}.stack thead{{display:none}}.stack tr{{display:grid;padding-block:10px;border-bottom:1px solid var(--pl)}}.stack td{{display:flow-root;border:0;padding:3px 0;padding-inline-start:8em;text-align:start}}.stack td::before{{content:attr(data-l);float:inline-start;width:7.5em;margin-inline-start:-8em;white-space:normal;color:var(--mut)}}.stack td:empty{{display:none}}}}
    .lg-out{{color:inherit;font-weight:700}}
</style>
    <script>new MutationObserver(()=>{{for(const c of document.querySelectorAll('.stack td:not([data-l])')){{let i=0,p=c;while(p=p.previousElementSibling)i+=p.colSpan;c.dataset.l=c.closest('table').rows[0].cells[i]?.textContent||''}}}}).observe(document,{{childList:true,subtree:true}})</script>
    </head>
    <body>
    <header class="band">
     <div class="wrap">
      <p class="eyebrow">Прехвърляне на GPS проследяването · {e(FROM)} → {e(TO)}</p>
      <h1>Напредък по прехвърлянето</h1>
      <p class="when">Данни към {now} · <a class="lg-out" href="/logout">Изход</a> · <a class="lg-out" href="/">Към приложението</a></p>
      <p class="big">{ok}<span> от {n}</span></p>
      <p class="lbl">коли работят в {e(TO)} · готови {done_pct}%</p>
      <div class="bar" role="img" aria-label="Работят {ok}, чакат {wait}, в процес {prog} от {n}"><i style="width:{pct(ok)}%;background:var(--ok)"></i><i style="width:{pct(wait)}%;background:var(--wait)"></i><i style="width:{pct(prog)}%;background:var(--ln)"></i></div>
      <div class="key"><span><i style="background:var(--ok)"></i>работят</span><span><i style="background:var(--wait)"></i>направени, чакат потвърждение</span><span><i style="background:var(--ln)"></i>в процес</span><span><i style="background:var(--pl)"></i>не са започнати</span></div>
      <div class="cnts">
       <div class="ok"><b>{ok}</b><span>работят в {e(TO)}</span></div>
       <div class="w"><b>{wait}</b><span>чакат потвърждение</span></div>
       <div><b>{prog}</b><span>в процес</span></div>
       <div><b>{new}</b><span>не са започнати</span></div>
      </div>
     </div>
    </header>
    <section class="band low">
     <div class="wrap">
      <h2>Направени автомобили ({len(rows)})</h2>
      {f'<div style="overflow-x:auto"><table class="stack"><thead><tr><th>Кола</th><th>Автомобил</th><th>Какво е направено</th><th>Дата</th><th>{e(TO)}</th></tr></thead><tbody>{table}</tbody></table></div>' if rows else '<p class="empty">Още няма направени автомобили.</p><p class="mut">Щом първите коли минат към ' + e(TO) + ', ще се появят тук.</p>'}
     </div>
    </section>
    <section class="band">
     <div class="wrap">
      <details>
       <summary>Остават ({len(rest)})</summary>
       <ul class="chips">{chips}</ul>
      </details>
     </div>
    </section>
    </body>
    </html>
    '''

    return page
