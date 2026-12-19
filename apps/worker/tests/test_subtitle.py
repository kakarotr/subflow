from pathlib import Path

import pytest

from app.pipeline.subtitle import (
    SubtitleExportError,
    export_chinese_srt,
    format_srt_timestamp,
    wrap_chinese_subtitle,
)
from app.schemas import SubtitleSegment


def test_wrap_chinese_subtitle_keeps_short_text_on_single_line() -> None:
    """验证不超过 22 个字符的译文保持单行且清理多余空白。"""
    assert wrap_chinese_subtitle("  大家好，欢迎来到罗马。  ") == "大家好，欢迎来到罗马。"
    exact_22 = "一二三四五六七八九十一二三四五六七八九十一二"
    assert len(exact_22) == 22
    assert wrap_chinese_subtitle(exact_22) == exact_22


def test_wrap_chinese_subtitle_prefers_punctuation_and_respects_max_chars() -> None:
    """验证超过 22 字时优先在靠近中点的标点处断行，且每行不超过 22 字。"""
    text = "我们今天晚上必须出发去车站，不然就会错过最后那一班列车。"
    wrapped = wrap_chinese_subtitle(text)
    lines = wrapped.splitlines()

    assert len(lines) == 2
    assert lines[0] == "我们今天晚上必须出发去车站，"
    assert lines[1] == "不然就会错过最后那一班列车。"
    assert all(len(line) <= 22 for line in lines)


def test_wrap_chinese_subtitle_splits_without_punctuation_and_avoids_leading_punctuation() -> None:
    """验证无标点长句在中点附近切分为两行，且不让标点孤立出现在第二行行首。"""
    no_punct = "我们今天晚上一定要在广场东面的古老钟楼下面准时见面"
    wrapped = wrap_chinese_subtitle(no_punct)
    lines = wrapped.splitlines()

    assert len(lines) == 2
    assert "".join(lines) == no_punct
    assert all(len(line) <= 22 for line in lines)

    leading_punct_case = "这是一段长度刚好超过二十二个字但是标点非常靠后的句子。结尾短语"
    wrapped_punct = wrap_chinese_subtitle(leading_punct_case)
    punct_lines = wrapped_punct.splitlines()
    assert len(punct_lines) == 2
    assert punct_lines[1][0] not in "，。！？；：、…,.!?;:"
    assert all(len(line) <= 22 for line in punct_lines)


def test_wrap_chinese_subtitle_handles_extreme_long_text_in_two_lines_without_dropping() -> None:
    """验证极端超过 44 字的译文仍控制在最多 2 行且绝不丢失字符。"""
    extreme = (
        "这是一句非常非常长的电影台词用于测试极端情况下的字幕断行逻辑，"
        "确保系统不会生成第三行并且完整保留全部汉字内容。"
    )
    assert len(extreme) > 44

    wrapped = wrap_chinese_subtitle(extreme)
    lines = wrapped.splitlines()

    assert len(lines) == 2
    assert "".join(lines) == extreme


def test_format_srt_timestamp_matches_standard_format() -> None:
    """验证毫秒时间戳格式化为标准 HH:MM:SS,mmm。"""
    assert format_srt_timestamp(0) == "00:00:00,000"
    assert format_srt_timestamp(3_661_234) == "01:01:01,234"


def test_export_chinese_srt_writes_valid_utf8_without_source_text(tmp_path: Path) -> None:
    """验证导出合法 UTF-8 纯中文 .srt（自动建父目录、标准序号与时间戳、无意大利语原文）。"""
    output_path = tmp_path / "nested" / "roma.zh.srt"
    segments = [
        SubtitleSegment(
            seq=1,
            start_ms=500,
            end_ms=3_200,
            source_text="Buonasera a tutti, benvenuti a Roma.",
            translated_text="大家晚上好，欢迎来到罗马。",
        ),
        SubtitleSegment(
            seq=2,
            start_ms=3_600,
            end_ms=7_850,
            source_text="Non possiamo aspettare ancora a lungo.",
            translated_text="我们不能再等太久了，现在就必须立刻出发赶往火车站。",
        ),
    ]

    result_path = export_chinese_srt(segments, output_path)

    assert result_path == output_path
    raw_bytes = output_path.read_bytes()
    assert not raw_bytes.startswith(b"\xef\xbb\xbf")
    content = raw_bytes.decode("utf-8")

    assert "Buonasera" not in content
    assert "aspettare" not in content
    assert content == (
        "1\n"
        "00:00:00,500 --> 00:00:03,200\n"
        "大家晚上好，欢迎来到罗马。\n"
        "\n"
        "2\n"
        "00:00:03,600 --> 00:00:07,850\n"
        "我们不能再等太久了，\n"
        "现在就必须立刻出发赶往火车站。\n"
    )


def test_export_chinese_srt_rejects_untranslated_segment(tmp_path: Path) -> None:
    """验证存在未翻译分句时拒绝导出残缺字幕并抛出 SubtitleExportError。"""
    segments = [
        SubtitleSegment(
            seq=1,
            start_ms=0,
            end_ms=1000,
            source_text="Ciao.",
            translated_text="   ",
        )
    ]

    with pytest.raises(SubtitleExportError, match="seq=1"):
        export_chinese_srt(segments, tmp_path / "out.srt")
