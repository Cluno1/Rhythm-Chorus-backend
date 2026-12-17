"""Incremental Lingua analysis for automatic public lyrics. No web calls."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import sqlite3
import unicodedata

from scripts.repair_bilingual_lrc import (
    HAN, META, STAMP, digest, fingerprint, save_backup, without_timestamps, write,
)

VERSION = "201.1"
KANA = re.compile(r"[\u3040-\u30ff]")
HANGUL = re.compile(r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]")
STRUCTURED = re.compile(
    r"<\d+:|\[bg:|^\[|^<|^\(|^(?:v(?:oice)?[123]|男|女|合唱?|和声)[:：]", re.I
)
CREDIT = re.compile(
    r"^(?:以下歌词翻译由|TME享有本翻译作品|(?:(?:lyrics|words|music|written|composed|produced|arranged|translated)"
    r"(?:\s+by)?|作词|作曲|词|曲|编曲|制作人|翻译)\s*[:：])", re.I
)
SQL = """SELECT source_id,song_id,lyrics_lrc,duration_ms,updated_at,lyrics_updated_at
         FROM v2_music_song_metadata WHERE mode='auto' AND lyrics_mode='auto'
         AND lyrics_provider='source' AND lyrics_lrc IS NOT NULL ORDER BY source_id,song_id"""


@lru_cache(maxsize=1)
def detector():
    from lingua import LanguageDetectorBuilder, Language as L
    return LanguageDetectorBuilder.from_languages(
        L.CHINESE, L.ENGLISH, L.JAPANESE, L.KOREAN, L.FRENCH, L.SPANISH,
        L.GERMAN, L.PORTUGUESE, L.ITALIAN
    ).with_minimum_relative_distance(0.15).build()


def identify(text):
    lang = detector().detect_language_of(text[:2500])
    return lang.iso_code_639_1.name if lang else None


def analyze(lrc, duration, detect=identify):
    lines = lrc.splitlines(keepends=True)
    rows = []
    for index, line in enumerate(lines):
        stamp = STAMP.match(line)
        if not stamp:
            if line.strip() and not META.match(line.strip()):
                return lrc, {"skip": "untimed"}
            continue
        text = line[stamp.end():].strip()
        if len(stamp[2]) > 4 or STRUCTURED.search(text):
            return lrc, {"skip": "structured"}
        ms = (int(stamp[2])*60 + int(stamp[3]))*1000 + int((stamp[4] or '').ljust(3,'0'))
        if (rows and ms < rows[-1][0]) or (duration and duration > 0 and ms > duration+5000):
            return lrc, {"skip": "timing"}
        if not text or CREDIT.match(text) or (ms == 0 and ' - ' in text):
            kind = '-'
        elif KANA.search(text) or HANGUL.search(text) or (
            any(c.isalpha() for c in text) and not HAN.search(text)
        ):
            kind = 'F'
        elif HAN.search(text):
            kind = 'H'
        else:
            kind = '-'
        rows.append((ms,kind,index,stamp,text))

    # Detect on groups, never decide a language from an isolated "oh".
    info = {"sections": []}
    i = 0
    while i < len(rows):
        if rows[i][1] != 'F':
            i += 1
            continue
        start = i
        pairs = []
        while i < len(rows) and rows[i][1] == 'F':
            if i+1 == len(rows) or rows[i+1][1] != 'H':
                i += 1
                continue
            a,b = rows[i:i+2]
            if (a[0] < b[0] and i+2 < len(rows) and rows[i+2][1] == 'F'
                    and rows[i+2][0] != b[0]):
                i += 1
                break
            pairs.append((a,b))
            i += 2
        if len(pairs) < 4:
            continue
        if start and rows[start-1][1] == 'H' and rows[start-1][0] == rows[start][0]:
            continue
        if rows[i-1][1] == 'F' and rows[i-2][1] == 'H' and rows[i-2][0] == rows[i-1][0]:
            continue
        delayed = sum(a[0] < b[0] for a,b in pairs)
        if delayed and (delayed < 3 or delayed*2 < len(pairs)):
            continue
        languages = [detect(' '.join(pair[side][4] for pair in pairs)) for side in (0,1)]
        if not languages[0] or languages[0] == 'ZH' or languages[1] != 'ZH':
            info['skip'] = 'language'
            info.setdefault('other_languages', []).append(languages)
            continue
        info['sections'].append({
            'languages': languages,
            'pairs': [[a[2]+1,b[2]+1,a[0]] for a,b in pairs],
            'delayed': delayed,
        })
        for a,b in pairs:
            if a[0] != b[0]:
                line = lines[b[2]]
                lines[b[2]] = line[:b[3].start(1)] + a[3][1] + line[b[3].end(1):]
    # Local playback can use independent segments. Persist only complete, unambiguous
    # Chinese coverage so a mixed-language verse never gets partially rewritten.
    if any(s['delayed'] for s in info['sections']):
        matched = sum(len(s['pairs']) for s in info['sections'])
        if matched != sum(r[1] == 'H' for r in rows):
            info['skip'] = 'mixed'
            return lrc, info
    return ''.join(lines), info


def cache_key(source, song, text, duration):
    return fingerprint([VERSION,source,song,duration,digest(text)])


def run(db, folder, apply, expect):
    rows = []
    counters = Counter()
    pending = []
    for source,song,old,duration,updated,lyrics_updated in db.execute(SQL).fetchall():
        key = cache_key(source,song,old,duration)
        if (folder/'analysis'/key).exists():
            counters['cached'] += 1
            continue
        new,info = analyze(old,duration)
        counters[info.get('skip','analyzed')] += 1
        pending.append((key,info))
        if new == old:
            continue
        if without_timestamps(old) != without_timestamps(new) or analyze(new,duration)[0] != new:
            raise ValueError('content or idempotence check failed')
        counters['delayed'] += sum(x['delayed'] for x in info['sections'])
        counters['paired'] += sum(len(x['pairs']) for x in info['sections'])
        counters[source] += 1
        rows.append(dict(source=source,song=song,old=old,new=new,
                         updated=updated,lyrics_updated=lyrics_updated))
        aligned = dict(info, sections=[dict(s, delayed=0) for s in info['sections']])
        pending.append((cache_key(source,song,new,duration),aligned))
    token = fingerprint(rows)
    print('preview',len(rows),dict(counters),token,flush=True)
    if expect and token != expect:
        raise RuntimeError('preview changed')
    if not apply:
        return
    if rows:
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(' ',timespec='microseconds')
        batch = dict(time=now,rows=rows,fingerprint=token)
        save_backup(folder,batch)
        with db:
            write(db,batch)
        print('committed',len(rows))
    # Publish content-addressed line mappings only after successful commit.
    cache = folder/'analysis'
    cache.mkdir(mode=0o700,parents=True,exist_ok=True)
    for key,info in pending:
        temp = cache/(key+'.tmp')
        temp.write_text(json.dumps(info))
        temp.replace(cache/key)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('db',type=Path)
    parser.add_argument('folder',type=Path)
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--expect')
    args = parser.parse_args()
    os.umask(0o077)
    mode = 'rw' if args.apply else 'ro'
    db = sqlite3.connect(args.db.resolve().as_uri()+'?mode='+mode,uri=True,timeout=4)
    try:
        run(db,args.folder,args.apply,args.expect)
    finally:
        db.close()


if __name__ == '__main__':
    main()
