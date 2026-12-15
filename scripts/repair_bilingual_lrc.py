"""Repair high-confidence shifted LRC pairs. Dry-run by default, no lyric text in logs."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import unicodedata

STAMP = re.compile(r'^\s*(\[(\d+):([0-5]\d)(?:[.:](\d{1,3}))?\])')
HAN = re.compile(r'[\u3400-\u9fff]')
UNSUPPORTED = re.compile(r'[\u3040-\u30ff]|<\d+:|\[bg:|^\[|^<|^\(|^(?:v(?:oice)?[123]|男|女|合唱?|和声)[:：]', re.I)
META = re.compile(r'^\[(?:ti|ar|al|by|offset|re|ve|length):', re.I)


def repair(lrc, duration=None):
    """Return original text unless every pair satisfies the same next-start rule."""
    lines = lrc.splitlines(keepends=True)
    rows = []
    for index, line in enumerate(lines):
        stamp = STAMP.match(line)
        if not stamp:
            if line.strip() and not META.match(line.strip()):
                return lrc
            continue
        if len(stamp[2]) > 4:
            return lrc
        text = line[stamp.end():].strip()
        if not text:
            continue
        if UNSUPPORTED.search(text):
            return lrc
        ms = (int(stamp[2])*60 + int(stamp[3]))*1000 + int((stamp[4] or '').ljust(3, '0'))
        if (rows and ms < rows[-1][0]) or (duration and duration > 0 and ms > duration + 5000):
            return lrc
        rows.append((ms, index, stamp, text))

    first = next((i for i, row in enumerate(rows) if HAN.search(row[3])), 0) - 1
    if first < 0 or (len(rows)-first) % 2:
        return lrc
    pairs = list(zip(rows[first::2], rows[first+1::2]))
    if len(pairs) < 4 or pairs[0][0][0] == pairs[0][1][0] or pairs[-1][0][0] == pairs[-1][1][0]:
        return lrc
    if sum(a[0] < b[0] for a,b in pairs) < max(3, (len(pairs)+1)//2):
        return lrc
    for i, (a,b) in enumerate(pairs):
        letters = [x for x in a[3] if x.isalpha()]
        if not letters or not all('LATIN' in unicodedata.name(x, '') for x in letters):
            return lrc
        if not HAN.search(b[3]) or (i+1 < len(pairs) and b[0] != pairs[i+1][0][0]):
            return lrc
        if a[0] != b[0]:
            line = lines[b[1]]
            lines[b[1]] = line[:b[2].start(1)] + a[2][1] + line[b[2].end(1):]
    return ''.join(lines)


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def plan(db):
    changes = []
    sql = """SELECT source_id,song_id,lyrics_lrc,duration_ms,updated_at,lyrics_updated_at
             FROM v2_music_song_metadata WHERE mode='auto' AND lyrics_mode='auto'
             AND lyrics_provider='source' AND lyrics_lrc IS NOT NULL ORDER BY source_id,song_id"""
    for source,song,old,duration,updated,lyrics_updated in db.execute(sql):
        new = repair(old,duration)
        if new == old:
            continue
        if repair(new,duration) != new or without_timestamps(old) != without_timestamps(new):
            raise ValueError('content or idempotence check failed')
        changes.append(dict(source=source,song=song,old=old,new=new,
                            updated=updated,lyrics_updated=lyrics_updated))
    return changes


def without_timestamps(text):
    return [STAMP.sub('',line) for line in text.splitlines(keepends=True)]


def fingerprint(rows):
    return digest(json.dumps(rows, sort_keys=True))


def save_backup(directory, batch):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / (batch['time'].replace(':','-').replace(' ','T')+'.json')
    with path.open('x') as f:
        json.dump(batch,f,ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    fd = os.open(directory,os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    if json.loads(path.read_text()) != batch:
        raise RuntimeError('backup verification failed')
    print('backup',path)


def write(db,batch,undo=False):
    now = batch['time']
    for row in batch['rows']:
        old = row['old']
        new = row['new']
        before = (new,now,now) if undo else (old,row['updated'],row['lyrics_updated'])
        after = (old,row['updated'],row['lyrics_updated']) if undo else (new,now,now)
        changed = db.execute("""UPDATE v2_music_song_metadata
            SET lyrics_lrc=?,updated_at=?,lyrics_updated_at=?
            WHERE source_id=? AND song_id=? AND mode='auto' AND lyrics_mode='auto'
            AND lyrics_provider='source' AND lyrics_lrc=? AND updated_at IS ? AND lyrics_updated_at IS ?""",
            (*after,row['source'],row['song'],*before))
        if changed.rowcount != 1:
            raise RuntimeError('stale row, abort entire batch')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('db',type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--apply',type=Path,metavar='BACKUP_DIR')
    group.add_argument('--rollback',type=Path,metavar='BACKUP_FILE')
    parser.add_argument('--expect')
    args = parser.parse_args()
    os.umask(0o077)
    mode = 'rw' if args.apply or args.rollback else 'ro'
    db = sqlite3.connect(args.db.resolve().as_uri()+'?mode='+mode,uri=True,timeout=4)
    with db:
        if args.rollback:
            batch = json.loads(args.rollback.read_text())
            if fingerprint(batch['rows']) != batch['fingerprint']:
                raise ValueError('invalid backup')
            write(db,batch,True)
            print('restored',len(batch['rows']))
            return
        rows = plan(db)
        token = fingerprint(rows)
        print('candidate_count',len(rows),dict(Counter(r['source'] for r in rows)),token)
        if args.expect and args.expect != token:
            raise RuntimeError('preview changed')
        if not args.apply or not rows:
            return
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(' ',timespec='microseconds')
        batch = dict(time=now,rows=rows,fingerprint=token)
        save_backup(args.apply,batch)
        write(db,batch)
    print('committed',len(rows))


if __name__ == '__main__':
    main()
