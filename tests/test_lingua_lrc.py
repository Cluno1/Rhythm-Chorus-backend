from scripts.lingua_lrc import analyze, cache_key

SAMPLE = """[ti:Song]
[00:00.00]Song (中文曲名) - Singer
[00:04.00]Lyrics by：A
[00:10.00]First
[00:12.00]第一
[00:12.00]Yeah yeah
[00:14.00]Second
[00:19.00]第二
[00:19.00]Third
[00:19.00]第三
[00:19.00]Fourth
[00:22.00]第四
[00:22.00]Last
[00:28.00]最后
"""


def detect(text):
    return 'EN' if text.isascii() else 'ZH'


def test_mixed_title_consecutive_adlibs_and_same_second():
    text = SAMPLE.replace('Yeah yeah', 'Oh\n[00:13.00]Yeah yeah')
    fixed, info = analyze(text, 30000, detect)
    assert '[00:10.00]第一' in fixed and '[00:14.00]第二' in fixed
    assert '[00:12.00]Oh\n[00:13.00]Yeah yeah' in fixed
    assert '[00:22.00]最后' in fixed
    assert info['sections'][0]['pairs'][1] == [8, 9, 14000]
    assert info['sections'][0]['delayed'] == 4
    assert analyze(fixed, 30000, detect)[0] == fixed


def test_unknown_language_and_mixed_unpaired_verse_are_preserved():
    for language in (None, 'ZH'):
        assert analyze(SAMPLE, 30000, lambda _: language)[0] == SAMPLE
    for text in (SAMPLE + '[00:30.00]另一段\n', SAMPLE.replace('First', '男：First'),
                 SAMPLE.replace('Third', '<00:19.00>Third'), SAMPLE.replace('Last', '(Last)')):
        assert analyze(text, 30000, detect)[0] == text


def test_japanese_and_korean_shifted_pairs_are_aligned():
    ja_sample = (
        "[00:14.00]靴紐が解けてる\n[00:18.00]鞋带松了\n"
        "[00:18.00]木漏れ日は足を舐む\n[00:22.00]斑驳日光亲吻着脚面\n"
        "[00:22.00]息を吸う音だけ聞こえてる\n[00:29.00]耳边只有呼吸声浅浅\n"
        "[00:29.00]貴方は今立ち上がる\n[00:32.00]你站起身来\n"
    )
    fixed, info = analyze(ja_sample, 60000, lambda t: 'JA' if any('\u3040' <= c <= '\u30ff' for c in t) else 'ZH')
    assert '[00:14.00]鞋带松了' in fixed
    assert '[00:29.00]你站起身来' in fixed
    assert info['sections'][0]['languages'] == ['JA', 'ZH']
    assert info['sections'][0]['delayed'] == 4

    ko_sample = (
        "[00:10.00]오늘 밤\n[00:14.00]今夜\n"
        "[00:14.00]별빛 아래\n[00:18.00]星光之下\n"
        "[00:18.00]우리 둘이\n[00:22.00]我们两人\n"
        "[00:22.00]춤을 추네\n[00:26.00]翩翩起舞\n"
    )
    fixed_ko, info_ko = analyze(ko_sample, 60000, lambda t: 'KO' if any('\uac00' <= c <= '\ud7af' for c in t) else 'ZH')
    assert '[00:10.00]今夜' in fixed_ko
    assert info_ko['sections'][0]['languages'] == ['KO', 'ZH']


def test_same_time_chinese_first_and_cache_invalidation():
    text = ''.join(f'[00:0{i}.00]中文\n[00:0{i}.00]English\n' for i in range(1, 8))
    assert analyze(text, 30000, detect)[0] == text
    assert cache_key('a','b',text,30000) != cache_key('a','b',text+'!',30000)


def test_provider_attribution_is_not_an_unpaired_chinese_verse():
    header = '[00:01.00]词：作者\n[00:02.00]曲：作曲家\n[00:03.00]以下歌词翻译由某平台提供\n'
    text = SAMPLE.replace('[00:04.00]', header + '[00:04.00]')
    fixed, info = analyze(text, 30000, detect)
    assert header in fixed
    assert info['sections'][0]['delayed'] == 4
    assert '[00:10.00]第一' in fixed
