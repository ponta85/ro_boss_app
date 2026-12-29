"""Scheduled backup; use Python Task Scheduler, not a Flask request."""
import datetime
import os
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parent
SOURCE=ROOT/'data'/'boss.db'
LOCAL=ROOT/'backups'
DEST=Path(os.environ.get('RO_BACKUP_DEST',str(LOCAL)))
STAMP=datetime.datetime.now().strftime('%Y%m%d_%H%M%S')

def main():
    if not SOURCE.is_file():raise FileNotFoundError(SOURCE)
    LOCAL.mkdir(parents=True,exist_ok=True)
    # First take a transaction-consistent SQLite snapshot on local disk.
    snap=LOCAL/('ro_boss_'+STAMP+'.db')
    with sqlite3.connect(str(SOURCE),timeout=30) as src,sqlite3.connect(str(snap)) as dst:
        src.backup(dst)
    with sqlite3.connect(str(snap)) as c:
        if c.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise RuntimeError('DB integrity check failed')
    # Images are backed up separately, with the same timestamp.
    images=ROOT/'data'/'images'
    image_archive=LOCAL/('ro_images_'+STAMP+'.zip')
    if images.exists():shutil.make_archive(str(image_archive.with_suffix('')),'zip',str(images))
    if DEST.resolve()!=LOCAL.resolve():
        DEST.mkdir(parents=True,exist_ok=True)
        shutil.copy2(snap,DEST/snap.name)
        if image_archive.exists():shutil.copy2(image_archive,DEST/image_archive.name)
    print('Backup OK:',snap,'remote:',DEST)

if __name__=='__main__':
    try:main()
    except Exception as e:
        print('Backup FAILED:',e,file=sys.stderr)
        sys.exit(1)
