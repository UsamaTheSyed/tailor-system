"""Interactive restore with validation and a safety copy."""
import shutil
import socket
import sqlite3
from datetime import datetime
from pathlib import Path
from app import DB, ClosingConnection


def restore(source):
    source = Path(source).resolve()
    if not source.is_file() or source == DB.resolve():
        raise ValueError('Choose a separate backup file.')
    with sqlite3.connect(source.as_uri() + '?mode=ro', uri=True, factory=ClosingConnection) as conn:
        if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('Backup integrity check failed.')
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'customers', 'orders', 'items', 'payments', 'settings'} <= tables:
            raise ValueError('This is not a Tailor Desk backup.')
        expected = {'customers': {'id','name','phone','measurements'}, 'orders': {'id','customer_id','received','due','notes','measurements','created'}, 'items': {'id','order_id','garment','category','rate','metres','design','photo','status','picked_up'}, 'payments': {'id','order_id','amount','paid_on','note'}, 'settings': {'id','value'}}
        for table, columns in expected.items():
            if not columns <= {r[1] for r in conn.execute(f'PRAGMA table_info({table})')}:
                raise ValueError('Backup schema is not compatible.')
        if conn.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('Backup contains broken references.')
    DB.parent.mkdir(parents=True, exist_ok=True)
    if DB.exists():
        safety = DB.with_name(f'before-restore-{datetime.now():%Y%m%d-%H%M%S}.sqlite3')
        shutil.copy2(DB, safety)
        print(f'Previous database saved at: {safety}')
    shutil.copy2(source, DB)


if __name__ == '__main__':
    try:
        with socket.socket() as sock:
            if sock.connect_ex(('127.0.0.1', 8765)) == 0:
                raise ValueError('Close Tailor Desk server before restoring.')
        path = input('Backup file path (drag the file here, then Enter): ').strip().strip('"')
        if input('Replace current records with this backup? Type RESTORE: ').strip() == 'RESTORE':
            restore(path)
            print('Restore complete. Open Start Tailor Desk.cmd.')
        else:
            print('Cancelled. No records changed.')
    except (ValueError, OSError, sqlite3.DatabaseError) as exc:
        print(f'Restore failed: {exc}')
