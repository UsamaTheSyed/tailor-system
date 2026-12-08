"""Offline tailor shop, Python standard library only."""
import argparse
import base64
import json
import sqlite3
import threading
import webbrowser
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MEASUREMENT_CATALOG = json.loads((ROOT / 'measurements.json').read_text(encoding='utf-8'))
LEGACY_FIELDS = ['Length / لمبائی', 'Chest / چھاتی', 'Waist / کمر', 'Shoulder / کندھا',
                 'Sleeve / بازو', 'Neck / گلا', 'Hip / کولہا', 'Trouser length / شلوار لمبائی',
                 'Bottom / پائنچہ']
DB = ROOT / 'data' / 'tailor.sqlite3'
MAX_BODY = 24 * 1024 * 1024
STATUSES = ('received', 'cutting', 'stitching', 'ready', 'collected')


class ClosingConnection(sqlite3.Connection):
    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()


def connect():
    db = sqlite3.connect(DB, timeout=15, factory=ClosingConnection)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    return db


def initialize():
    DB.parent.mkdir(parents=True, exist_ok=True)
    with connect() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS customers (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            phone TEXT NOT NULL DEFAULT '', measurements TEXT NOT NULL DEFAULT '{}', measurement_unit TEXT NOT NULL DEFAULT 'inches');
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT, customer_id INTEGER NOT NULL REFERENCES customers(id),
            received TEXT NOT NULL, due TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '',
            measurements TEXT NOT NULL, created TEXT NOT NULL, measurement_unit TEXT NOT NULL DEFAULT 'inches');
        CREATE TABLE IF NOT EXISTS items (
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL REFERENCES orders(id),
            garment TEXT NOT NULL, category TEXT NOT NULL, rate INTEGER NOT NULL, metres REAL NOT NULL,
            design TEXT NOT NULL, photo TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'received',
            picked_up TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL REFERENCES orders(id),
            amount INTEGER NOT NULL, paid_on TEXT NOT NULL, note TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL);
        ''')
        for table in ('customers', 'orders'):
            if 'measurement_unit' not in {r[1] for r in db.execute(f'PRAGMA table_info({table})')}:
                db.execute(f"ALTER TABLE {table} ADD COLUMN measurement_unit TEXT NOT NULL DEFAULT 'inches'")
        db.execute('INSERT OR IGNORE INTO settings VALUES (1, ?)', (json.dumps({
            'name': '', 'phone': '', 'address': '', 'receipt_width': '80', 'language': 'en',
            'fields': [f['key'] for f in MEASUREMENT_CATALOG], 'unit': 'inches', 'measurement_version': 1
        }),))
        settings = json.loads(db.execute('SELECT value FROM settings WHERE id=1').fetchone()[0])
        if settings.get('measurement_version', 0) < 1:
            extras = [f for f in settings['fields'] if f not in LEGACY_FIELDS]
            settings['fields'] = list(dict.fromkeys([f['key'] for f in MEASUREMENT_CATALOG] + extras))
            settings['measurement_version'] = 1
            db.execute('UPDATE settings SET value=? WHERE id=1', (json.dumps(settings, ensure_ascii=False),))


def text_value(value, label, required=False, limit=4000):
    if not isinstance(value, str):
        raise ValueError(f'{label}: text required')
    value = value.strip()
    if required and not value:
        raise ValueError(f'{label} is required')
    if len(value) > limit:
        raise ValueError(f'{label} is too long')
    return value


def money(value, label='Amount'):
    from decimal import Decimal, InvalidOperation
    try:
        n = Decimal(str(value))
        if not n.is_finite() or n < 0 or n > 100000000 or n * 100 != (n * 100).to_integral_value():
            raise ValueError()
        return int(n * 100)
    except (InvalidOperation, ValueError):
        raise ValueError(f'{label}: enter a positive amount with at most 2 decimals')


def valid_date(value, label):
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError):
        raise ValueError(f'{label}: invalid date')


def measurements(value):
    if not isinstance(value, dict) or len(value) > 100:
        raise ValueError('Invalid measurements')
    return {text_value(k, 'Measurement name', True, 100): text_value(v, 'Measurement', False, 100)
            for k, v in value.items()}


def photo_value(value):
    if not value:
        return ''
    if not isinstance(value, str) or len(value) > 3_000_000:
        raise ValueError('Photo must be smaller than 2 MB')
    try:
        prefix, data = value.split(',', 1)
        raw = base64.b64decode(data, validate=True)
        valid = ((prefix == 'data:image/jpeg;base64' and raw.startswith(b'\xff\xd8\xff')) or
                 (prefix == 'data:image/png;base64' and raw.startswith(b'\x89PNG\r\n\x1a\n')) or
                 (prefix == 'data:image/webp;base64' and raw[:4] == b'RIFF' and raw[8:12] == b'WEBP'))
        if not valid or len(raw) > 2_000_000:
            raise ValueError()
    except (ValueError, TypeError):
        raise ValueError('Use a PNG, JPEG or WebP photo smaller than 2 MB')
    return value


def state():
    with connect() as db:
        customers = [dict(r) for r in db.execute('SELECT * FROM customers ORDER BY id DESC')]
        orders = [dict(r) for r in db.execute('SELECT * FROM orders ORDER BY id DESC')]
        items = [dict(r) for r in db.execute('SELECT * FROM items ORDER BY id')]
        payments = [dict(r) for r in db.execute('SELECT * FROM payments ORDER BY id')]
        for c in customers:
            c['measurements'] = json.loads(c['measurements'])
        for o in orders:
            o['measurements'] = json.loads(o['measurements'])
            o['items'] = [i for i in items if i['order_id'] == o['id']]
            o['payments'] = [p for p in payments if p['order_id'] == o['id']]
            o['total'] = sum(i['rate'] for i in o['items'])
            o['paid'] = sum(p['amount'] for p in o['payments'])
            o['balance'] = o['total'] - o['paid']
        return {'customers': customers, 'orders': orders, 'measurement_catalog': MEASUREMENT_CATALOG,
                'settings': json.loads(db.execute('SELECT value FROM settings WHERE id=1').fetchone()[0])}


def mutate(route, data):
    if not isinstance(data, dict):
        raise ValueError('Expected an object')
    with connect() as db:
        # Serialize writes, including the balance check before each payment.
        db.execute('BEGIN IMMEDIATE')
        if route == '/api/customer':
            unit = data.get('measurement_unit', 'inches')
            if unit not in ('inches', 'cm'):
                raise ValueError('Invalid measurement unit')
            values = (text_value(data.get('name'), 'Name', True, 150),
                      text_value(data.get('phone', ''), 'Phone', False, 40),
                      json.dumps(measurements(data.get('measurements', {})), ensure_ascii=False), unit)
            if data.get('id'):
                cursor = db.execute('UPDATE customers SET name=?,phone=?,measurements=?,measurement_unit=? WHERE id=?', values + (data['id'],))
                if not cursor.rowcount:
                    raise ValueError('Customer not found')
                return {'id': data['id']}
            return {'id': db.execute('INSERT INTO customers(name,phone,measurements,measurement_unit) VALUES (?,?,?,?)', values).lastrowid}

        if route == '/api/order':
            customer = db.execute('SELECT * FROM customers WHERE id=?', (data.get('customer_id'),)).fetchone()
            if not customer:
                raise ValueError('Choose a customer')
            received = valid_date(data.get('received'), 'Received date')
            due = valid_date(data.get('due'), 'Delivery date')
            if received > date.today().isoformat():
                raise ValueError('Received date cannot be in the future')
            if due < received:
                raise ValueError('Delivery date cannot be before received date')
            rows = data.get('items')
            if not isinstance(rows, list) or not 1 <= len(rows) <= 50:
                raise ValueError('Add between 1 and 50 suits')
            oid = db.execute('INSERT INTO orders(customer_id,received,due,notes,measurements,created,measurement_unit) VALUES(?,?,?,?,?,?,?)',
                             (customer['id'], received, due, text_value(data.get('notes', ''), 'Notes'),
                              customer['measurements'], datetime.now().isoformat(timespec='seconds'), customer['measurement_unit'])).lastrowid
            total = 0
            for item in rows:
                if not isinstance(item, dict):
                    raise ValueError('Invalid suit')
                rate = money(item.get('rate'), 'Rate')
                try:
                    metres = float(item.get('metres'))
                    if not 0 < metres <= 1000:
                        raise ValueError()
                except (TypeError, ValueError):
                    raise ValueError('Cloth metres must be greater than zero and at most 1000')
                category = item.get('category')
                if category not in ('gents', 'ladies'):
                    raise ValueError('Choose gents or ladies')
                design = item.get('design', {})
                if not isinstance(design, dict):
                    raise ValueError('Invalid design')
                design = {k: text_value(design.get(k, ''), k) for k in ('neck', 'collar', 'cuff', 'pocket', 'notes')}
                db.execute('INSERT INTO items(order_id,garment,category,rate,metres,design,photo) VALUES(?,?,?,?,?,?,?)',
                           (oid, text_value(item.get('garment'), 'Garment', True, 150), category, rate, metres,
                            json.dumps(design, ensure_ascii=False), photo_value(item.get('photo', ''))))
                total += rate
            advance = money(data.get('advance', 0), 'Advance')
            if advance > total:
                raise ValueError('Advance cannot exceed the order total')
            if advance:
                db.execute('INSERT INTO payments(order_id,amount,paid_on,note) VALUES(?,?,?,?)', (oid, advance, received, 'Advance / پیشگی'))
            return {'id': oid}

        if route == '/api/payment':
            oid = data.get('order_id')
            order = db.execute('SELECT * FROM orders WHERE id=?', (oid,)).fetchone()
            if not order:
                raise ValueError('Order not found')
            total = db.execute('SELECT COALESCE(SUM(rate),0) FROM items WHERE order_id=?', (oid,)).fetchone()[0]
            paid = db.execute('SELECT COALESCE(SUM(amount),0) FROM payments WHERE order_id=?', (oid,)).fetchone()[0]
            amount = money(data.get('amount'))
            if amount <= 0 or amount > total - paid:
                raise ValueError('Payment must be greater than zero and cannot exceed the balance')
            paid_on = valid_date(data.get('paid_on'), 'Payment date')
            if paid_on < order['received'] or paid_on > date.today().isoformat():
                raise ValueError('Payment date must be between the received date and today')
            db.execute('INSERT INTO payments(order_id,amount,paid_on,note) VALUES(?,?,?,?)',
                       (oid, amount, paid_on, text_value(data.get('note', ''), 'Note')))
            return {'id': oid}

        if route == '/api/item-status':
            item = db.execute('SELECT items.*,orders.received FROM items JOIN orders ON orders.id=items.order_id WHERE items.id=?', (data.get('id'),)).fetchone()
            if not item:
                raise ValueError('Suit not found')
            status = data.get('status')
            if status not in STATUSES:
                raise ValueError('Invalid status')
            picked_up = valid_date(data.get('picked_up'), 'Pickup date') if status == 'collected' else ''
            if picked_up and (picked_up < item['received'] or picked_up > date.today().isoformat()):
                raise ValueError('Pickup date must be between the received date and today')
            db.execute('UPDATE items SET status=?,picked_up=? WHERE id=?', (status, picked_up, item['id']))
            return {'id': item['order_id']}

        if route == '/api/settings':
            settings = {k: text_value(data.get(k, ''), k, False, 500) for k in ('name', 'phone', 'address')}
            if data.get('receipt_width') not in ('58', '80') or data.get('language') not in ('en', 'ur') or data.get('unit') not in ('inches', 'cm'):
                raise ValueError('Invalid settings')
            fields = data.get('fields', [])
            if not isinstance(fields, list) or len(fields) > 60:
                raise ValueError('Use at most 60 measurement fields')
            settings.update({k: data[k] for k in ('receipt_width', 'language', 'unit')})
            settings['fields'] = list(dict.fromkeys(text_value(f, 'Field', True, 100) for f in fields))
            settings['measurement_version'] = 1
            db.execute('UPDATE settings SET value=? WHERE id=1', (json.dumps(settings, ensure_ascii=False),))
            return {'ok': True}
        raise ValueError('Unknown action')


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def respond(self, body, code=200, content_type='application/json; charset=utf-8', headers=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        route = self.path.split('?')[0]
        if route == '/api/state':
            return self.respond(state())
        if route == '/api/backup':
            with connect() as source, sqlite3.connect(':memory:', factory=ClosingConnection) as dest:
                source.backup(dest)
                self.respond(dest.serialize(), content_type='application/octet-stream',
                             headers={'Content-Disposition': f'attachment; filename="tailor-backup-{date.today()}.sqlite3"'})
            return
        assets = {'/': ('index.html', 'text/html; charset=utf-8'), '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
                  '/style.css': ('style.css', 'text/css; charset=utf-8')}
        if route in assets:
            filename, mime = assets[route]
            return self.respond((ROOT / 'static' / filename).read_bytes(), content_type=mime)
        self.respond({'error': 'Not found'}, 404)

    def do_POST(self):
        try:
            origin = self.headers.get('Origin')
            if origin and origin != f'http://{self.headers.get("Host")}':
                return self.respond({'error': 'Invalid origin'}, 403)
            if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                return self.respond({'error': 'JSON required'}, 415)
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= MAX_BODY:
                return self.respond({'error': 'Request too large or empty'}, 413)
            payload = json.loads(self.rfile.read(length))
            return self.respond(mutate(self.path, payload))
        except (ValueError, TypeError, sqlite3.IntegrityError) as exc:
            return self.respond({'error': str(exc)}, 400)
        except Exception:
            return self.respond({'error': 'Unable to save. Please try again.'}, 500)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    initialize()
    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    url = f'http://127.0.0.1:{args.port}'
    print(f'Tailor Desk: {url}\nData: {DB}\nKeep this window open. Ctrl+C to stop.', flush=True)
    if not args.no_browser:
        threading.Timer(0.7, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
