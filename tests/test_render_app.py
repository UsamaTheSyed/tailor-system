import re
import sqlite3
import unittest
import uuid
import app as shop
from render_app import create_app


class RenderTests(unittest.TestCase):
    def setUp(self):
        self.old_db = shop.DB
        self.folder = shop.ROOT / '.test-artifacts' / uuid.uuid4().hex
        self.folder.mkdir(parents=True)
        self.password = 'test-password-for-render-only'
        self.config = {'TESTING':True, 'SECRET_KEY':'test-secret-'*6,
                       'ADMIN_PASSWORD':self.password, 'DATABASE_PATH':str(self.folder/'shop.sqlite3'),
                       'PUBLIC_ORIGIN':'https://shop.example'}
        self.web = create_app(self.config)
        self.client = self.web.test_client()

    def tearDown(self):
        shop.DB = self.old_db
        for p in self.folder.iterdir(): p.unlink()
        self.folder.rmdir()

    def get(self,path):
        return self.client.get(path,base_url='https://shop.example')

    def post(self,path,**kwargs):
        return self.client.post(path,base_url='https://shop.example',headers={'Origin':'https://shop.example'},**kwargs)

    def login(self,password=None):
        page=self.get('/login')
        csrf=re.search(r'name="csrf" value="([^"]+)"',page.text)[1]
        return self.post('/login',data={'username':'admin','password':password or self.password,'csrf':csrf})

    def test_login_guards_data_and_logout_revokes_session(self):
        self.assertEqual(self.get('/healthz').status_code,200)
        for path in ['/api/state','/api/backup']:
            self.assertEqual(self.get(path).status_code,401)
        self.assertEqual(self.get('/').status_code,302)
        self.assertEqual(self.login('incorrect').status_code,401)
        result=self.login()
        self.assertEqual(result.status_code,302)
        cookie=result.headers['Set-Cookie']
        self.assertIn('Secure',cookie)
        self.assertIn('HttpOnly',cookie)
        self.assertIn('SameSite=Lax',cookie)
        self.assertEqual(self.get('/api/state').status_code,200)
        self.assertEqual(self.post('/logout').status_code,302)
        self.assertEqual(self.get('/api/state').status_code,401)
        with shop.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM web_sessions').fetchone()[0],0)

    def test_cross_origin_and_missing_csrf_rejected(self):
        self.assertEqual(self.post('/login',data={'username':'admin','password':self.password}).status_code,403)
        self.login()
        r=self.client.post('/api/customer',json={'name':'Bad'},base_url='https://shop.example',headers={'Origin':'https://other.example'})
        self.assertEqual(r.status_code,403)
        self.assertEqual(self.get('/api/state').json['customers'],[])

    def test_persistence_backup_and_hosted_copy(self):
        self.login()
        response=self.post('/api/customer',json={'name':'Test Customer','measurements':{'Lambai':'40'}})
        self.assertEqual(response.status_code,200)
        self.assertIn('render-client.js',self.get('/').text)
        backup=self.get('/api/backup')
        self.assertEqual(backup.status_code,200)
        with sqlite3.connect(':memory:',factory=shop.ClosingConnection) as db:
            db.deserialize(backup.data)
            self.assertEqual(db.execute('SELECT name FROM customers').fetchone()[0],'Test Customer')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM web_sessions').fetchone()[0],0)
        restarted=create_app(self.config).test_client()
        self.assertEqual(restarted.get('/healthz',base_url='https://shop.example').status_code,200)
        self.assertEqual(len(shop.state()['customers']),1)

    def test_login_rate_limit_and_missing_secrets(self):
        with shop.connect() as db:
            import time
            db.executemany('INSERT INTO login_attempts(attempted) VALUES(?)',[(time.time(),)]*20)
        self.assertEqual(self.login().status_code,429)
        with self.assertRaises(RuntimeError):create_app({**self.config,'SECRET_KEY':''})


if __name__=='__main__': unittest.main()
