from pathlib import Path

import pytest

from app.cli.context import MovieContextError, load_movie_context
from app.schemas import MovieContext, MovieGlossaryEntry


def test_load_movie_context_parses_structured_json_and_strips_whitespace(tmp_path: Path) -> None:
    """验证结构化 .json 上下文可正确解析并自动去除字段首尾空白。"""
    ctx_file = tmp_path / "context.json"
    ctx_file.write_text(
        '{"title": "  绝美之城  ", "synopsis": "  罗马社交名流的晚年生活。  ", '
        '"glossary": [{"source": "  Jep Gambardella  ", "target": "  杰普·甘巴德拉  "}]}',
        encoding="utf-8",
    )

    result = load_movie_context(ctx_file)

    assert result == MovieContext(
        title="绝美之城",
        synopsis="罗马社交名流的晚年生活。",
        glossary=[MovieGlossaryEntry(source="Jep Gambardella", target="杰普·甘巴德拉")],
    )


def test_load_movie_context_reads_text_and_markdown_as_synopsis(tmp_path: Path) -> None:
    """验证 .txt 与 .md 纯文本文件作为 synopsis 读入。"""
    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("  这是一部关于西西里少年的电影。 \n", encoding="utf-8")
    md_file = tmp_path / "notes.md"
    md_file.write_text("  # 背景\n  战后罗马的普通家庭。  ", encoding="utf-8")

    assert load_movie_context(txt_file) == MovieContext(synopsis="这是一部关于西西里少年的电影。")
    assert load_movie_context(md_file) == MovieContext(synopsis="# 背景\n  战后罗马的普通家庭。")


def test_load_movie_context_title_standalone_and_overrides_file_title(tmp_path: Path) -> None:
    """验证 --title 可独立使用，也可覆盖上下文文件中的 title 字段。"""
    assert load_movie_context() is None
    assert load_movie_context(title="   ") is None
    assert load_movie_context(title="  天堂电影院  ") == MovieContext(title="天堂电影院")

    ctx_file = tmp_path / "context.json"
    ctx_file.write_text('{"title": "旧片名", "synopsis": "简介"}', encoding="utf-8")

    assert load_movie_context(ctx_file, title="  新片名  ") == MovieContext(
        title="新片名",
        synopsis="简介",
    )


@pytest.mark.parametrize(
    ("filename", "content", "match"),
    [
        ("bad.json", "{not-json", "JSON"),
        ("list.json", '["a", "b"]', "对象"),
        ("extra.json", '{"title": "罗马", "unknown": 1}', "校验失败"),
        (
            "blank_glossary.json",
            '{"glossary": [{"source": "   ", "target": "罗马"}]}',
            "校验失败",
        ),
        ("notes.yaml", "title: roma", "不支持"),
    ],
)
def test_load_movie_context_rejects_invalid_files(
    tmp_path: Path,
    filename: str,
    content: str,
    match: str,
) -> None:
    """验证非法扩展名、损坏 JSON、未知字段或空白词条均快速抛出 MovieContextError。"""
    ctx_file = tmp_path / filename
    ctx_file.write_text(content, encoding="utf-8")

    with pytest.raises(MovieContextError, match=match):
        load_movie_context(ctx_file)


def test_load_movie_context_rejects_missing_file(tmp_path: Path) -> None:
    """验证上下文文件不存在时抛出清晰的 MovieContextError。"""
    with pytest.raises(MovieContextError, match="不存在"):
        load_movie_context(tmp_path / "missing.json")
