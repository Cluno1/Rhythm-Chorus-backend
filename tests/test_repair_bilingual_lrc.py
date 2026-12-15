import sqlite3

import pytest

from scripts.repair_bilingual_lrc import plan, repair, write

TEXT = """[ti:Example]
[00:00.00]Credits
[00:00.00]One
[00:01.00]一
[00:01.00]Two
[00:02.00]二
[00:02.00]Three
[00:02.00]三
[00:02.00]Four
[00:05.00]四
"""


def test_timestamps_only():
    original = TEXT.replace('\n', '\r\n')
    expected = original.replace('01.00]一', '00.00]一').replace('02.00]二', '01.00]二').replace('05.00]四', '02.00]四')
    assert repair(original) == expected
    assert repair(expected) == expected


@pytest.mark.parametrize('bad', ['v1:Two', '男：Two', '[bg:Two]', '<00:01.00>Two', '二', '(Two)'])
def test_leave_ambiguous_or_structured_lyrics_alone(bad):
    original = TEXT.replace('Two', bad)
    assert repair(original) == original


def test_ownership_rollback_and_concurrent_edit():
    db = sqlite3.connect(':memory:')
    db.execute("""CREATE TABLE v2_music_song_metadata(
        source_id,song_id,lyrics_lrc,duration_ms,updated_at,lyrics_updated_at,mode,lyrics_mode,lyrics_provider)""")
    for i, mode in enumerate(['auto', 'auto', 'manual', None]):
        db.execute("INSERT INTO v2_music_song_metadata VALUES('s',?,?,6000,NULL,NULL,'auto',?,'source')",
                   (i, TEXT, mode))
    db.commit()
    rows = plan(db)
    assert [r['song'] for r in rows] == [0, 1]
    batch = dict(time='now', rows=rows)
    with db:
        write(db, batch)
    assert not plan(db)
    with db:
        write(db, batch, undo=True)
    assert plan(db) == rows
    with db:
        db.execute("UPDATE v2_music_song_metadata SET lyrics_mode='manual' WHERE song_id=1")
    with pytest.raises(RuntimeError), db:
        write(db, batch)
    assert plan(db) == rows[:1]
