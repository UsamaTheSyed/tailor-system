import json
import sqlite3
import uuid
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import app
import restore_backup


class TailorTest(unittest.TestCase):
    def setUp(self):
        test_root = app.ROOT / '.test-artifacts'
        test_root.mkdir(exist_ok=True)
        self.test_dir = test_root / uuid.uuid4().hex
        self.test_dir.mkdir()
        self.old_db = app.DB
        self.old_restore_db = restore_backup.DB
        app.DB = self.test_dir / 'shop.sqlite3'
        restore_backup.DB = app.DB
        app.initialize()
        self.cid = app.mutate('/api/customer', {'name': 'عائشہ', 'phone': '03001234567',
                             'measurements': {'Chest': '38'}, 'measurement_unit': 'inches'})['id']

    def tearDown(self):
        app.DB = self.old_db
        restore_backup.DB = self.old_restore_db
        for path in self.test_dir.iterdir():
            path.unlink()
        self.test_dir.rmdir()

    def order(self, **overrides):
        payload = {'customer_id': self.cid, 'received': '2026-01-01', 'due': '2026-01-10', 'advance': '500',
                   'items': [{'garment': 'Shalwar kameez', 'category': 'ladies', 'rate': '1500.50',
                              'metres': '4.5', 'design': {'neck': 'Round'}},
                             {'garment': 'Suit', 'category': 'gents', 'rate': '1000', 'metres': '4'}]}
        payload.update(overrides)
        return app.mutate('/api/order', payload)['id']

    def test_unique_ids_and_unicode_persistence(self):
        second = app.mutate('/api/customer', {'name': 'Ali'})['id']
        self.assertNotEqual(second, self.cid)
        app.initialize()
        self.assertEqual(app.state()['customers'][-1]['name'], 'عائشہ')

    def test_measurement_upgrade_preserves_records_and_custom_fields(self):
        self.order()
        before = app.state()
        settings = before['settings'].copy()
        settings.pop('measurement_version')
        settings['fields'] = app.LEGACY_FIELDS + ['Custom fitting']
        with app.connect() as db:
            db.execute('UPDATE settings SET value=? WHERE id=1', (json.dumps(settings),))
        app.initialize()
        updated = app.state()
        self.assertEqual(updated['customers'], before['customers'])
        self.assertEqual(updated['orders'], before['orders'])
        self.assertEqual(len(updated['settings']['fields']), 16)
        self.assertIn('Custom fitting', updated['settings']['fields'])
        self.assertEqual(sum(f['group'] == 'kameez' for f in updated['measurement_catalog']), 11)
        self.assertEqual(sum(f['group'] == 'shalwar' for f in updated['measurement_catalog']), 4)
        # A later intentional settings edit must not be undone at startup.
        settings = updated['settings']
        settings['fields'] = ['Custom fitting']
        app.mutate('/api/settings', settings)
        app.initialize()
        self.assertEqual(app.state()['settings']['fields'], ['Custom fitting'])

    def test_multiple_suits_exact_money_partial_payment_and_pickup(self):
        oid = self.order()
        o = app.state()['orders'][0]
        self.assertEqual((o['total'], o['paid'], o['balance']), (250050, 50000, 200050))
        app.mutate('/api/payment', {'order_id': oid, 'amount': '1000.25', 'paid_on': '2026-01-03'})
        app.mutate('/api/item-status', {'id': o['items'][0]['id'], 'status': 'collected', 'picked_up': '2026-01-10'})
        o = app.state()['orders'][0]
        self.assertEqual(o['balance'], 100025)
        self.assertEqual([i['status'] for i in o['items']], ['collected', 'received'])
        app.mutate('/api/payment', {'order_id': oid, 'amount': '1000.25', 'paid_on': '2026-01-10'})
        self.assertEqual(app.state()['orders'][0]['balance'], 0)

    def test_measurements_and_unit_are_snapshots(self):
        self.order()
        app.mutate('/api/customer', {'id': self.cid, 'name': 'عائشہ', 'measurements': {'Chest': '100'}, 'measurement_unit': 'cm'})
        s = app.state()
        self.assertEqual(s['orders'][0]['measurements'], {'Chest': '38'})
        self.assertEqual(s['orders'][0]['measurement_unit'], 'inches')
        self.assertEqual(s['customers'][0]['measurement_unit'], 'cm')

    def test_invalid_order_rolls_back_all_items(self):
        with self.assertRaises(ValueError):
            self.order(items=[{'garment': 'Good', 'category': 'gents', 'rate': 20, 'metres': 3},
                              {'garment': 'Bad', 'category': 'gents', 'rate': 20, 'metres': -1}])
        with app.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM orders').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM items').fetchone()[0], 0)

    def test_invalid_money_and_overpayment(self):
        for value in ('NaN', 'Infinity', '-5', '1.001', None):
            with self.assertRaises(ValueError): app.money(value)
        with self.assertRaises(ValueError): self.order(advance=99999)
        oid = self.order()
        with self.assertRaises(ValueError):
            app.mutate('/api/payment', {'order_id': oid, 'amount': '2000.51', 'paid_on': '2026-01-02'})
        self.assertEqual(app.state()['orders'][0]['paid'], 50000)

    def test_concurrent_payments_cannot_overpay(self):
        oid = self.order()
        def pay(_):
            try:
                app.mutate('/api/payment', {'order_id': oid, 'amount': '1500', 'paid_on': '2026-01-03'})
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(pay, range(2))), 1)
        self.assertEqual(app.state()['orders'][0]['balance'], 50050)

    def test_dates_status_and_photo_validation(self):
        with self.assertRaises(ValueError): self.order(due='2025-12-31')
        with self.assertRaises(ValueError): self.order(received='2999-01-01', due='2999-01-02')
        self.order()
        item = app.state()['orders'][0]['items'][0]
        for status, picked in [('unknown', ''), ('collected', '2025-01-01'), ('collected', '2999-01-01')]:
            with self.assertRaises(ValueError):
                app.mutate('/api/item-status', {'id': item['id'], 'status': status, 'picked_up': picked})
        with self.assertRaises(ValueError): app.photo_value('data:image/svg+xml;base64,PHN2Zz4=')

    def test_backup_restore_retains_data_and_safety_copy(self):
        self.order()
        expected = app.state()
        backup = self.test_dir / 'backup.sqlite3'
        with app.connect() as source, sqlite3.connect(backup, factory=app.ClosingConnection) as dest: source.backup(dest)
        app.mutate('/api/customer', {'name': 'New customer'})
        restore_backup.restore(backup)
        self.assertEqual(app.state(), expected)
        self.assertEqual(len(list(self.test_dir.glob('before-restore-*.sqlite3'))), 1)


if __name__ == '__main__': unittest.main()
