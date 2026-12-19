import os
import re
from pathlib import Path

from app.schemas import SubtitleSegment

MAX_LINE_CHARS = 22
MAX_LINES = 2
_BREAK_PUNCTUATION = set("，。！？；：、…,.!?;:")
_WHITESPACE_RE = re.compile(r"\s+")


class SubtitleExportError(ValueError):
    """字幕渲染或导出前检测到未翻译分句等异常时抛出。"""


def wrap_chinese_subtitle(
    text: str,
    *,
    max_chars_per_line: int = MAX_LINE_CHARS,
    max_lines: int = MAX_LINES,
) -> str:
    """将单条中文译文按每行不超过 22 字、最多 2 行自然断行。"""
    normalized = _WHITESPACE_RE.sub(" ", text).strip()
    if not normalized or max_lines <= 1 or len(normalized) <= max_chars_per_line:
        return normalized

    length = len(normalized)
    midpoint = length / 2.0

    # 计算在满足两行均不超限前提下的可行切分范围；超过 44 字时退化为全长中点均分
    low = max(1, length - max_chars_per_line)
    high = min(length - 1, max_chars_per_line)
    candidate_positions = range(low, high + 1) if low <= high else range(1, length)

    def _is_clean_head(pos: int) -> bool:
        return normalized[pos] not in _BREAK_PUNCTUATION

    # 优先选择靠近中点的标点后或空格处作为断行点，避免拆碎词组与行首孤立标点
    punct_or_space = [
        pos
        for pos in candidate_positions
        if (normalized[pos - 1] in _BREAK_PUNCTUATION or normalized[pos - 1] == " ")
        and _is_clean_head(pos)
    ]
    if punct_or_space:
        split_at = min(punct_or_space, key=lambda pos: abs(pos - midpoint))
    else:
        clean_positions = [pos for pos in candidate_positions if _is_clean_head(pos)]
        pool = clean_positions or list(candidate_positions)
        split_at = min(pool, key=lambda pos: abs(pos - midpoint))

    first = normalized[:split_at].rstrip()
    second = normalized[split_at:].lstrip()
    return f"{first}\n{second}" if second else first


def format_srt_timestamp(ms: int) -> str:
    """将毫秒时间戳格式化为标准 SRT 时间戳（HH:MM:SS,mmm）。"""
    safe_ms = max(0, int(ms))
    hours, rem = divmod(safe_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def render_chinese_srt(segments: list[SubtitleSegment]) -> str:
    """将已翻译的 Subtitle Segment 渲染为纯中文 SRT 文本（严格不含原文）。"""
    blocks: list[str] = []
    for index, segment in enumerate(segments, start=1):
        translated = (segment.translated_text or "").strip()
        if not translated:
            raise SubtitleExportError(f"分句 seq={segment.seq} 缺少中文译文，无法导出完整字幕")

        wrapped = wrap_chinese_subtitle(translated)
        start_ts = format_srt_timestamp(segment.start_ms)
        end_ts = format_srt_timestamp(max(segment.end_ms, segment.start_ms))
        blocks.append(f"{index}\n{start_ts} --> {end_ts}\n{wrapped}\n")

    return "\n".join(blocks)


def export_chinese_srt(segments: list[SubtitleSegment], output_path: Path) -> Path:
    """将纯中文 SRT 内容以 UTF-8（无 BOM）原子写入目标路径。"""
    content = render_chinese_srt(segments)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # 先写入同目录临时文件再原子替换，避免中断写出残缺字幕文件
    tmp_path = output_path.with_name(f".{output_path.name}.tmp")
    tmp_path.write_text(content, encoding="utf-8")
    os.replace(tmp_path, output_path)
    return output_path
