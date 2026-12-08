"""Convert an online JSON backup to an offline SQLite file without replacing shop data."""
import json
import sys
from pathlib import Path
import app


def convert(source, target):
    target = Path(target)
    if target.exists():
        raise ValueError('Output already exists; choose a new filename.')
    data = json.loads(Path(source).read_text(encoding='utf-8'))
    if data.get('format') != 'tailor-desk-online-v1':
        raise ValueError('Not a Tailor Desk online backup.')
    old = app.DB
    try:
        app.DB = target
        app.initialize()
        with app.connect() as db:
            for c in data['customers']:
                db.execute('INSERT INTO customers(id,name,phone,measurements,measurement_unit) VALUES(?,?,?,?,?)',
                           (c['id'],c['name'],c['phone'],json.dumps(c['measurements'],ensure_ascii=False),c['measurement_unit']))
            for o in data['orders']:
                db.execute('INSERT INTO orders(id,customer_id,received,due,notes,measurements,created,measurement_unit) VALUES(?,?,?,?,?,?,?,?)',
                           (o['id'],o['customer_id'],o['received'],o['due'],o['notes'],json.dumps(o['measurements'],ensure_ascii=False),o['created'],o['measurement_unit']))
                for i in o['items']:
                    db.execute('INSERT INTO items(id,order_id,garment,category,rate,metres,design,photo,status,picked_up) VALUES(?,?,?,?,?,?,?,?,?,?)',
                               tuple(i[k] for k in ('id','order_id','garment','category','rate','metres','design','photo','status','picked_up')))
                for p in o['payments']:
                    db.execute('INSERT INTO payments(id,order_id,amount,paid_on,note) VALUES(?,?,?,?,?)',
                               tuple(p[k] for k in ('id','order_id','amount','paid_on','note')))
            db.execute('UPDATE settings SET value=? WHERE id=1',(json.dumps(data['settings'],ensure_ascii=False),))
    finally:
        app.DB = old
    print(f'Created {target}. Use Restore Backup.cmd with this file to restore offline.')


if __name__ == '__main__':
    if len(sys.argv)!=3:
        print('Usage: python convert_online_backup.py downloaded.json converted.sqlite3')
        sys.exit(1)
    convert(sys.argv[1],sys.argv[2])
