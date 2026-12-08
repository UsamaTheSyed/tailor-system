"""Authenticated production HTTP adapter. Offline app.py stays dependency-free."""
import hashlib
import hmac
import io
import os
import secrets
import sqlite3
import time
from datetime import timedelta
from pathlib import Path

from flask import Flask, Response, jsonify, redirect, render_template, request, send_file, session
from werkzeug.exceptions import HTTPException
import app as shop


def create_app(config=None):
    web = Flask(__name__, static_folder=None)
    web.config.update(
        SECRET_KEY=os.environ.get('TAILOR_SESSION_SECRET', ''),
        ADMIN_USERNAME=os.environ.get('TAILOR_ADMIN_USERNAME', 'admin'),
        ADMIN_PASSWORD=os.environ.get('TAILOR_ADMIN_PASSWORD', ''),
        DATABASE_PATH=os.environ.get('TAILOR_DB_PATH', ''),
        PUBLIC_ORIGIN=os.environ.get('TAILOR_PUBLIC_ORIGIN') or os.environ.get('RENDER_EXTERNAL_URL', ''),
        SESSION_COOKIE_NAME='tailor_session', SESSION_COOKIE_SECURE=True,
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax',
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8), SESSION_REFRESH_EACH_REQUEST=False,
        MAX_CONTENT_LENGTH=shop.MAX_BODY,
    )
    if config:
        web.config.update(config)
    if len(web.config['SECRET_KEY']) < 32 or len(web.config['ADMIN_PASSWORD']) < 16:
        raise RuntimeError('Set TAILOR_SESSION_SECRET (32+ chars) and TAILOR_ADMIN_PASSWORD (16+ chars) in Render environment settings.')
    if not web.config['DATABASE_PATH'] or not Path(web.config['DATABASE_PATH']).is_absolute():
        raise RuntimeError('TAILOR_DB_PATH must be an absolute persistent disk path.')
    shop.DB = Path(web.config['DATABASE_PATH'])
    shop.initialize()
    # Store only a salted password hash in application config after startup.
    salt = secrets.token_bytes(16)
    password_hash = hashlib.scrypt(web.config.pop('ADMIN_PASSWORD').encode(), salt=salt, n=16384, r=8, p=1)
    with shop.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS login_attempts (id INTEGER PRIMARY KEY, attempted REAL NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS web_sessions (token_hash TEXT PRIMARY KEY, expires REAL NOT NULL)')

    def signed_in():
        token = session.get('login_token')
        if not token:
            return False
        digest = hashlib.sha256(token.encode()).hexdigest()
        with shop.connect() as db:
            return db.execute('SELECT 1 FROM web_sessions WHERE token_hash=? AND expires>?', (digest, time.time())).fetchone() is not None

    @web.before_request
    def protect():
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            origin = request.headers.get('Origin', '')
            expected = web.config['PUBLIC_ORIGIN'].rstrip('/') or request.host_url.rstrip('/')
            if origin != expected or request.headers.get('Sec-Fetch-Site') == 'cross-site':
                return jsonify(error='Invalid request origin'), 403
        if request.path not in ('/login', '/healthz', '/style.css') and not signed_in():
            if request.path.startswith('/api/'):
                return jsonify(error='Your session expired. Please sign in again.'), 401
            return redirect('/login')

    @web.after_request
    def headers(response):
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'same-origin'
        return response

    @web.get('/healthz')
    def health():
        with shop.connect() as db:
            db.execute('SELECT 1 FROM settings LIMIT 1').fetchone()
        return jsonify(ok=True)

    @web.route('/login', methods=['GET', 'POST'])
    def login():
        if request.method == 'GET':
            session.setdefault('csrf', secrets.token_urlsafe(24))
            return render_template('login.html', error='', csrf=session['csrf'])
        if not hmac.compare_digest(request.form.get('csrf', ''), session.get('csrf', 'missing')):
            return jsonify(error='Reload the sign-in page and try again.'), 403
        # Global shop login limit deliberately cannot be bypassed by spoofing proxy IP headers.
        with shop.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM login_attempts WHERE attempted<?', (time.time()-300,))
            if db.execute('SELECT COUNT(*) FROM login_attempts').fetchone()[0] >= 20:
                return render_template('login.html', error='Too many attempts. Try again in five minutes. / پانچ منٹ بعد کوشش کریں۔', csrf=session['csrf']), 429
            db.execute('INSERT INTO login_attempts(attempted) VALUES(?)', (time.time(),))
        supplied = request.form.get('password', '')
        valid = len(supplied) <= 1024 and hmac.compare_digest(hashlib.scrypt(supplied.encode(), salt=salt, n=16384, r=8, p=1), password_hash)
        if not (valid and hmac.compare_digest(request.form.get('username','').encode(), web.config['ADMIN_USERNAME'].encode())):
            return render_template('login.html', error='Incorrect username or password. / نام یا پاس ورڈ غلط ہے۔', csrf=session['csrf']), 401
        session.clear()
        session.permanent = True
        token = secrets.token_urlsafe(32)
        session['login_token'] = token
        with shop.connect() as db:
            db.execute('DELETE FROM web_sessions WHERE expires<=?', (time.time(),))
            db.execute('INSERT INTO web_sessions VALUES (?,?)', (hashlib.sha256(token.encode()).hexdigest(),time.time()+28800))
        return redirect('/')

    @web.post('/logout')
    def logout():
        token = session.get('login_token', '')
        with shop.connect() as db:
            db.execute('DELETE FROM web_sessions WHERE token_hash=?', (hashlib.sha256(token.encode()).hexdigest(),))
        session.clear()
        return redirect('/login')

    @web.get('/')
    def index():
        html = (shop.ROOT/'static/index.html').read_text(encoding='utf-8')
        html = html.replace('LOCAL DATABASE · PKR','PRIVATE ONLINE · PKR')
        html = html.replace('<script src="/app.js"></script>', '<script src="/app.js"></script><script src="/render-client.js"></script>')
        html = html.replace('<span class="avatar">TD</span>', '<form method="post" action="/logout"><button class="language" type="submit">Sign out / خروج</button></form>')
        return Response(html, mimetype='text/html')

    @web.get('/<asset>')
    def asset(asset):
        paths = {'app.js':shop.ROOT/'static/app.js','style.css':shop.ROOT/'static/style.css','render-client.js':shop.ROOT/'static/render-client.js'}
        if asset not in paths:
            return jsonify(error='Not found'),404
        return send_file(paths[asset])

    @web.get('/api/state')
    def state():
        return jsonify(shop.state())

    @web.get('/api/backup')
    def backup():
        with shop.connect() as source, sqlite3.connect(':memory:',factory=shop.ClosingConnection) as dest:
            source.backup(dest)
            # Never export live authentication sessions in business-data backups.
            dest.execute('DELETE FROM web_sessions')
            dest.execute('DELETE FROM login_attempts')
            data = dest.serialize()
        return send_file(io.BytesIO(data),mimetype='application/octet-stream',as_attachment=True,download_name=f'tailor-backup-{shop.date.today()}.sqlite3')

    @web.post('/api/<action>')
    def mutate(action):
        if not request.is_json:
            return jsonify(error='JSON required'),415
        try:
            return jsonify(shop.mutate('/api/'+action,request.get_json()))
        except (ValueError,TypeError,sqlite3.IntegrityError) as exc:
            return jsonify(error=str(exc)),400

    @web.errorhandler(Exception)
    def error(exc):
        if isinstance(exc,HTTPException):
            return jsonify(error=exc.description),exc.code
        web.logger.exception('Request failed')
        return jsonify(error='Unable to complete this request. Please try again.'),500
    return web
