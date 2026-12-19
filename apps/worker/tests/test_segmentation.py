from app.pipeline.segmentation import split_long_segments
from app.schemas import SubtitleSegment, WordTimestamp


def test_split_long_segments_keeps_short_segments_and_skips_blanks() -> None:
    """验证未超阈值的短句保持原样输出，空白分句被跳过并按 1 起重新编号。"""
    segments = [
        SubtitleSegment(seq=1, start_ms=500, end_ms=3200, source_text="  Buonasera a tutti.  "),
        SubtitleSegment(seq=2, start_ms=3300, end_ms=3500, source_text="   "),
        SubtitleSegment(seq=3, start_ms=3600, end_ms=6800, source_text="Benvenuti a Roma."),
    ]

    result = split_long_segments(segments)

    assert [(seg.seq, seg.start_ms, seg.end_ms, seg.source_text) for seg in result] == [
        (1, 500, 3200, "Buonasera a tutti."),
        (2, 3600, 6800, "Benvenuti a Roma."),
    ]
    assert all(seg.words is None for seg in result)


def test_split_long_segments_uses_word_punctuation_timestamps() -> None:
    """验证具备词级时间戳的超长片段优先按句末标点切分并保留精确词边界时间。"""
    words = [
        WordTimestamp(start_ms=0, end_ms=1000, word="Buonasera"),
        WordTimestamp(start_ms=1100, end_ms=2200, word="amici"),
        WordTimestamp(start_ms=2300, end_ms=3800, word="miei."),
        WordTimestamp(start_ms=4200, end_ms=5500, word="Oggi"),
        WordTimestamp(start_ms=5600, end_ms=7000, word="parliamo"),
        WordTimestamp(start_ms=7100, end_ms=8500, word="di"),
        WordTimestamp(start_ms=8600, end_ms=9500, word="Roma."),
    ]
    segment = SubtitleSegment(
        seq=1,
        start_ms=0,
        end_ms=9500,
        source_text="Buonasera amici miei. Oggi parliamo di Roma.",
        words=words,
    )

    result = split_long_segments([segment])

    assert [(seg.seq, seg.start_ms, seg.end_ms, seg.source_text) for seg in result] == [
        (1, 0, 3800, "Buonasera amici miei."),
        (2, 4200, 9500, "Oggi parliamo di Roma."),
    ]


def test_split_long_segments_uses_word_pause_when_no_strong_punctuation() -> None:
    """验证无句末标点时优先在词间长停顿处切分。"""
    words = [
        WordTimestamp(start_ms=0, end_ms=1500, word="Non"),
        WordTimestamp(start_ms=1600, end_ms=3000, word="posso"),
        WordTimestamp(start_ms=3100, end_ms=4500, word="credere"),
        # 4500ms -> 5200ms 停顿 700ms（>= 400ms）
        WordTimestamp(start_ms=5200, end_ms=6800, word="che"),
        WordTimestamp(start_ms=6900, end_ms=8800, word="sia"),
        WordTimestamp(start_ms=8900, end_ms=10200, word="vero"),
    ]
    segment = SubtitleSegment(
        seq=1,
        start_ms=0,
        end_ms=10200,
        source_text="Non posso credere che sia vero",
        words=words,
    )

    result = split_long_segments([segment])

    assert [(seg.seq, seg.start_ms, seg.end_ms, seg.source_text) for seg in result] == [
        (1, 0, 4500, "Non posso credere"),
        (2, 5200, 10200, "che sia vero"),
    ]


def test_split_long_segments_interpolates_sentence_level_long_duration() -> None:
    """验证仅有句级时间戳且时长超 7 秒时按标点拆分并连续线性插值时间戳。"""
    segment = SubtitleSegment(
        seq=1,
        start_ms=1000,
        end_ms=13000,
        source_text="Questa notte è lunghissima. Domani partiremo presto per Napoli.",
    )

    result = split_long_segments([segment])

    assert len(result) == 2
    assert result[0].seq == 1
    assert result[0].source_text == "Questa notte è lunghissima."
    assert result[0].start_ms == 1000
    assert result[1].seq == 2
    assert result[1].source_text == "Domani partiremo presto per Napoli."
    assert result[1].start_ms == result[0].end_ms
    assert result[1].end_ms == 13000
    assert all((seg.end_ms - seg.start_ms) <= 7000 for seg in result)


def test_split_long_segments_splits_overlong_text_within_short_duration() -> None:
    """验证时长未超 7 秒但字数超阈值时仍会按标点/词边界拆分为单屏可读长度。"""
    text = (
        "Quando arriviamo alla stazione centrale di Milano, dobbiamo trovare subito "
        "il binario giusto prima che il treno parta."
    )
    segment = SubtitleSegment(seq=1, start_ms=0, end_ms=6000, source_text=text)

    result = split_long_segments([segment], max_chars=84)

    assert len(result) == 2
    assert result[0].source_text == "Quando arriviamo alla stazione centrale di Milano,"
    assert result[1].source_text == (
        "dobbiamo trovare subito il binario giusto prima che il treno parta."
    )
    assert all(len(seg.source_text) <= 84 for seg in result)
    assert result[0].start_ms == 0
    assert result[1].end_ms == 6000
