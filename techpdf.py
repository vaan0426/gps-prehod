"""PDF за техническия екип: кои коли и кои данни от LocTracker не идват. На български или английски."""
import os, re, datetime
from fpdf import FPDF
from fpdf.fonts import FontFace

HERE = os.path.dirname(os.path.abspath(__file__))
FONT = os.path.join(HERE, 'static', 'fonts', 'DejaVuSans.ttf')
FONT_B = os.path.join(HERE, 'static', 'fonts', 'DejaVuSans-Bold.ttf')
FRESH_MS = 48 * 3600 * 1000
TACHO_M = {'FMC650', 'FMC640', 'FMB650', 'FMB640', 'FMB630'}

TX = {
    'bg': {
        'title': 'Данни от LocTracker — какво не работи',
        'sub': 'Справка за техническия екип към {d}',
        'sum': 'Коли в справката: {n} · с липсващи данни: {bad} · всичко идва: {good}',
        'only': 'Показани са само колите, при които нещо липсва.',
        'all': 'Показани са всички коли, които работят или чакат потвърждение.',
        'cols': ['Рег. номер', 'Автомобил', 'Устройство', 'Последни данни', 'Не работи', 'Работи'],
        'pos': 'Позиция', 'odo': 'Одометър', 'fuel': 'Гориво в резервоара', 'tacho': 'Тахограф (K-линия)', 'can': 'CAN2', 'cons': 'Разход на гориво',
        'notseen': 'Не се вижда в LocTracker', 'old': 'Позиция — стари данни', 'never': 'няма данни',
        'none': 'Няма коли с липсващи данни.', 'all_ok': 'всичко идва',
        'note': 'Свежа позиция = данни от последните 48 часа. Разходът е за последните 7 дни. Тахограф (K-линия) и CAN2 се проверяват само при FMC650, FMC640, FMB650, FMB640 и FMB630. Данните се проверяват автоматично на всеки 10 минути.',
        'unk': 'модел ?',
        'page': 'стр.',
    },
    'en': {
        'title': 'LocTracker data — what is not working',
        'sub': 'Report for the technical team, as of {d}',
        'sum': 'Vehicles in this report: {n} · with missing data: {bad} · all data OK: {good}',
        'only': 'Only vehicles with missing data are listed.',
        'all': 'All vehicles that are working or awaiting confirmation are listed.',
        'cols': ['Plate', 'Vehicle', 'Device', 'Last data', 'Not working', 'Working'],
        'pos': 'GPS position', 'odo': 'Odometer', 'fuel': 'Fuel level', 'tacho': 'Tachograph (K-line)', 'can': 'CAN2', 'cons': 'Fuel consumption',
        'notseen': 'Not visible in LocTracker', 'old': 'GPS position — data is old', 'never': 'no data',
        'none': 'No vehicles with missing data.', 'all_ok': 'all data OK',
        'note': 'Fresh position = data from the last 48 hours. Consumption covers the last 7 days. Tachograph (K-line) and CAN2 are checked only on FMC650, FMC640, FMB650, FMB640 and FMB630. Data is checked automatically every 10 minutes.',
        'unk': 'model ?',
        'page': 'page',
    },
}


def _pkey(x):
    lat = {'А': 'A', 'В': 'B', 'Е': 'E', 'К': 'K', 'М': 'M', 'Н': 'H', 'О': 'O', 'Р': 'P', 'С': 'C', 'Т': 'T', 'У': 'Y', 'Х': 'X'}
    t = re.sub(r'[\s.\-]', '', str(x or '').upper())
    return ''.join(lat.get(ch, ch) for ch in t)


def _stamp(ms, tz):
    if not ms:
        return ''
    d = datetime.datetime.fromtimestamp(ms / 1000, tz)
    return d.strftime('%d.%m.%Y %H:%M')


MAKES = {'ПЕЖО': 'Peugeot', 'БОКСЕР': 'Boxer', 'ДАФ': 'DAF', 'МЕРЦЕДЕС': 'Mercedes', 'МЕРЦЕДЕС-БЕНЦ': 'Mercedes-Benz',
         'СПРИНТЕР': 'Sprinter', 'РЕНО': 'Renault', 'ИВЕКО': 'Iveco', 'ДЕЙЛИ': 'Daily', 'МАН': 'MAN', 'ВОЛВО': 'Volvo',
         'СКАНИЯ': 'Scania', 'ФОРД': 'Ford', 'ТРАНЗИТ': 'Transit', 'ФОЛКСВАГЕН': 'Volkswagen', 'СИТРОЕН': 'Citroen',
         'ДЖЪМПЕР': 'Jumper', 'ФИАТ': 'Fiat', 'ДУКАТО': 'Ducato', 'ОПЕЛ': 'Opel', 'МОВАНО': 'Movano', 'ТОЙОТА': 'Toyota',
         'КРАФТЕР': 'Crafter', 'МАСТЕР': 'Master', 'ТРАФИК': 'Trafic', 'НИСАН': 'Nissan', 'ШКОДА': 'Skoda', 'ДАЧИЯ': 'Dacia'}
TR = dict(zip('АБВГДЕЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЬЮЯ', ['A', 'B', 'V', 'G', 'D', 'E', 'Zh', 'Z', 'I', 'Y', 'K', 'L', 'M', 'N', 'O', 'P', 'R', 'S',
                                                 'T', 'U', 'F', 'H', 'Ts', 'Ch', 'Sh', 'Sht', 'A', 'Y', 'Yu', 'Ya']))


def _latin(text):
    out = []
    for w in str(text).split(' '):
        m = MAKES.get(w.upper().strip(','))
        if m:
            out.append(m + (',' if w.endswith(',') else ''))
            continue
        r = ''
        for ch in w:
            u = TR.get(ch.upper())
            r += ch if u is None else (u if ch.isupper() else u.lower())
        out.append(r)
    return ' '.join(out)


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def dev_model(c, tac):
    im = re.sub(r'\s', '', str(c.get('imei') or ''))
    return c.get('model') or (tac or {}).get(im[:8]) or ''


def checks(c, now_ms, tac=None):
    """Връща (seen, [(ключ, работи ли)]) по същите правила като екрана на колата."""
    lt = c.get('lt') if isinstance(c.get('lt'), dict) else {}
    d = lt.get('d') if isinstance(lt.get('d'), dict) else None
    if not d:
        return False, []
    co = d.get('cons') if isinstance(d.get('cons'), dict) else None
    pos_ok = bool(lt.get('when')) and bool(lt.get('ok')) and now_ms - (lt.get('when') or 0) <= FRESH_MS
    cons_ok = bool(co and not co.get('err') and ((co.get('l100') or 0) > 0 or (co.get('used') or 0) > 0))
    out = [
        ('pos', pos_ok),
        ('odo', _num(d.get('odo')) and d['odo'] > 0),
        ('fuel', _num(d.get('fuel')) and d['fuel'] > 0),
        ('cons', cons_ok),
    ]
    m = dev_model(c, tac)
    if (m in TACHO_M) if m else bool(d.get('tacho')):
        cn = d.get('can') if isinstance(d.get('can'), dict) else {}
        can_ok = any(cn.get(k) for k in ('rpm', 'cfc', 'ax')) or bool(co and co.get('src') == 'CAN' and cons_ok)
        out += [('tacho', bool(d.get('tacho'))), ('can', can_ok)]
    return True, out


def build(cars, tanks, lang='bg', only_bad=True, now_ms=None, tz=None, tac=None):
    t = TX.get(lang) or TX['bg']
    if tz is None:
        try:
            from zoneinfo import ZoneInfo
            tz = ZoneInfo('Europe/Sofia')
        except Exception:
            tz = datetime.timezone(datetime.timedelta(hours=2))
    now_ms = now_ms or int(datetime.datetime.now(tz).timestamp() * 1000)
    rows, bad_n = [], 0
    for c in cars.values():
        if not isinstance(c, dict) or not (c.get('ltok') or c.get('fin')):
            continue
        seen, ch = checks(c, now_ms, tac)
        if not seen:
            miss, okl = [t['notseen']], []
        else:
            miss = [(t['old'] if k == 'pos' and (c.get('lt') or {}).get('when') else t[k]) for k, ok in ch if not ok]
            okl = [t[k] for k, ok in ch if ok]
        if miss:
            bad_n += 1
        elif only_bad:
            continue
        tk = tanks.get('p-' + _pkey(c.get('plate'))) or {}
        make = c.get('make') or tk.get('make') or ''
        words = []
        for x in (make + ' ' + str(c.get('vmodel') or '')).split():
            if x.upper() not in [w.upper() for w in words]:
                words.append(x)
        veh = ' '.join(words)
        if c.get('year'):
            veh = (veh + ', ' if veh else '') + str(c['year'])
        dev = ' · '.join(x for x in [dev_model(c, tac) or t['unk'], ('IMEI ' + str(c['imei'])) if c.get('imei') else ''] if x)
        lt = c.get('lt') if isinstance(c.get('lt'), dict) else {}
        if lang == 'en':
            veh = _latin(veh)
        rows.append([c.get('plate') or '—', veh or '—', dev or '—', _stamp(lt.get('when'), tz) or t['never'],
                     ', '.join(miss) or t['all_ok'], ', '.join(okl) or '—', bool(miss)])
    rows.sort(key=lambda r: (not r[6], _pkey(r[0])))
    total = sum(1 for c in cars.values() if isinstance(c, dict) and (c.get('ltok') or c.get('fin')))

    pdf = FPDF(orientation='L', unit='mm', format='A4')
    pdf.set_auto_page_break(True, 14)
    pdf.add_font('dv', '', FONT)
    pdf.add_font('dv', 'B', FONT_B)
    pdf.set_title(t['title'])
    pg = t['page']

    def footer():
        pdf.set_y(-10)
        pdf.set_font('dv', '', 8)
        pdf.set_text_color(110)
        pdf.cell(0, 5, f'{pg} {pdf.page_no()}', align='R')
    pdf.footer = footer

    pdf.add_page()
    pdf.set_font('dv', 'B', 17)
    pdf.cell(0, 9, t['title'], new_x='LMARGIN', new_y='NEXT')
    pdf.set_font('dv', '', 10)
    pdf.set_text_color(90)
    pdf.cell(0, 6, t['sub'].format(d=_stamp(now_ms, tz)), new_x='LMARGIN', new_y='NEXT')
    pdf.set_text_color(0)
    pdf.set_font('dv', 'B', 11)
    pdf.cell(0, 7, t['sum'].format(n=total, bad=bad_n, good=total - bad_n), new_x='LMARGIN', new_y='NEXT')
    pdf.set_font('dv', '', 9)
    pdf.set_text_color(90)
    pdf.cell(0, 5, t['only'] if only_bad else t['all'], new_x='LMARGIN', new_y='NEXT')
    pdf.set_text_color(0)
    pdf.ln(2)
    if not rows:
        pdf.set_font('dv', '', 12)
        pdf.cell(0, 8, t['none'], new_x='LMARGIN', new_y='NEXT')
    else:
        pdf.set_font('dv', '', 9)
        head = FontFace(emphasis='BOLD', fill_color=(232, 232, 228))
        red = FontFace(color=(170, 30, 30))
        green = FontFace(color=(19, 110, 50))
        with pdf.table(col_widths=(24, 40, 50, 28, 70, 65), headings_style=head, line_height=5,
                       text_align='LEFT', borders_layout='HORIZONTAL_LINES', padding=1.2) as tb:
            tb.row(t['cols'])
            for r in rows:
                row = tb.row()
                row.cell(r[0], style=FontFace(emphasis='BOLD'))
                for v in r[1:4]:
                    row.cell(v)
                row.cell(r[4], style=red if r[6] else green)
                row.cell(r[5], style=green)
    pdf.ln(4)
    pdf.set_font('dv', '', 8)
    pdf.set_text_color(90)
    pdf.multi_cell(0, 4, t['note'])
    return bytes(pdf.output())
