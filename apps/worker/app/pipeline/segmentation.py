from app.schemas import SubtitleSegment, WordTimestamp

DEFAULT_MAX_DURATION_MS = 7_000
DEFAULT_MAX_CHARS = 84
DEFAULT_PAUSE_THRESHOLD_MS = 400

_STRONG_PUNCTUATION = (".", "?", "!", "…")
_SOFT_PUNCTUATION = (",", ";", ":", "—")
_CLOSING_CHARS = "\"'”’»)]}"


def _ends_with_punctuation(token: str, punctuation: tuple[str, ...]) -> bool:
    """判断词尾（忽略右引号或括号）是否以指定标点结尾。"""
    trimmed = token.rstrip(_CLOSING_CHARS)
    return trimmed.endswith(punctuation)


def _join_words(words: list[WordTimestamp]) -> str:
    """将词序列拼接为自然文本，避免标点与意大利语省音撇号周围出现多余空格。"""
    parts: list[str] = []
    for item in words:
        token = item.word.strip()
        if not token:
            continue
        if not parts:
            parts.append(token)
        elif token[0] in ",.?!;:…)]}" or parts[-1].endswith(("'", "’", "(", "[")):
            parts[-1] += token
        else:
            parts.append(token)
    return " ".join(parts)


def _needs_split(
    start_ms: int,
    end_ms: int,
    text: str,
    max_duration_ms: int,
    max_chars: int,
) -> bool:
    """判断单条字幕片段是否超过单屏时长或字符数上限。"""
    return (end_ms - start_ms) > max_duration_ms or len(text) > max_chars


def _pick_word_split_index(
    words: list[WordTimestamp],
    limit: int,
    pause_threshold_ms: int,
) -> int:
    """在允许前缀范围内按「句末标点 > 长停顿 > 分句标点 > 边界词」优先级选择切分位置。"""
    for idx in range(limit, 0, -1):
        if _ends_with_punctuation(words[idx - 1].word, _STRONG_PUNCTUATION):
            return idx

    for idx in range(limit, 0, -1):
        if idx < len(words) and (words[idx].start_ms - words[idx - 1].end_ms) >= pause_threshold_ms:
            return idx

    for idx in range(limit, 0, -1):
        if _ends_with_punctuation(words[idx - 1].word, _SOFT_PUNCTUATION):
            return idx

    return limit


def _split_by_words(
    words: list[WordTimestamp],
    max_duration_ms: int,
    max_chars: int,
    pause_threshold_ms: int,
) -> list[SubtitleSegment]:
    """按词级时间戳将超长片段在标点或停顿处切分为多个 SubtitleSegment。"""
    remaining = [item for item in words if item.word.strip()]
    results: list[SubtitleSegment] = []

    while remaining:
        full_text = _join_words(remaining)
        full_start = remaining[0].start_ms
        full_end = max(full_start, remaining[-1].end_ms)
        if len(remaining) == 1 or not _needs_split(
            full_start, full_end, full_text, max_duration_ms, max_chars
        ):
            results.append(
                SubtitleSegment(
                    seq=0,
                    start_ms=full_start,
                    end_ms=full_end,
                    source_text=full_text,
                )
            )
            break

        # 找出同时满足时长与字符上限的最长词前缀（至少保留 1 个词避免死循环）
        limit = 1
        for candidate in range(1, len(remaining)):
            prefix = remaining[:candidate]
            prefix_text = _join_words(prefix)
            prefix_duration = max(0, prefix[-1].end_ms - prefix[0].start_ms)
            if prefix_duration <= max_duration_ms and len(prefix_text) <= max_chars:
                limit = candidate
            else:
                break

        split_idx = _pick_word_split_index(remaining, limit, pause_threshold_ms)
        chunk = remaining[:split_idx]
        chunk_start = chunk[0].start_ms
        chunk_end = max(chunk_start, chunk[-1].end_ms)
        results.append(
            SubtitleSegment(
                seq=0,
                start_ms=chunk_start,
                end_ms=chunk_end,
                source_text=_join_words(chunk),
            )
        )
        remaining = remaining[split_idx:]

    return results


def _split_by_sentence(
    segment: SubtitleSegment,
    max_duration_ms: int,
    max_chars: int,
) -> list[SubtitleSegment]:
    """在仅有句级时间戳时按标点或词边界切分超长文本，并按字符比例线性插值时间戳。"""
    text = segment.source_text.strip()
    tokens = text.split()
    if len(tokens) <= 1:
        return [
            SubtitleSegment(
                seq=0,
                start_ms=segment.start_ms,
                end_ms=max(segment.start_ms, segment.end_ms),
                source_text=text,
            )
        ]

    duration = max(0, segment.end_ms - segment.start_ms)
    effective_max_chars = max_chars
    if duration > max_duration_ms:
        # 结合时长比例收紧单片字符上限，保证线性插值后的每段时长不超过 max_duration_ms
        max_chars_by_duration = max(1, int(len(text) * max_duration_ms / duration))
        effective_max_chars = min(max_chars, max_chars_by_duration)

    pieces: list[str] = []
    remaining = tokens
    while remaining:
        joined_all = " ".join(remaining)
        if len(remaining) == 1 or len(joined_all) <= effective_max_chars:
            pieces.append(joined_all)
            break

        limit = 1
        for candidate in range(1, len(remaining)):
            if len(" ".join(remaining[:candidate])) <= effective_max_chars:
                limit = candidate
            else:
                break

        split_idx = limit
        for idx in range(limit, 0, -1):
            if _ends_with_punctuation(remaining[idx - 1], _STRONG_PUNCTUATION):
                split_idx = idx
                break
        else:
            for idx in range(limit, 0, -1):
                if _ends_with_punctuation(remaining[idx - 1], _SOFT_PUNCTUATION):
                    split_idx = idx
                    break

        pieces.append(" ".join(remaining[:split_idx]))
        remaining = remaining[split_idx:]

    total_chars = sum(len(piece) for piece in pieces)
    results: list[SubtitleSegment] = []
    cursor_ms = segment.start_ms
    consumed_chars = 0
    for idx, piece in enumerate(pieces):
        consumed_chars += len(piece)
        if idx == len(pieces) - 1 or total_chars == 0:
            piece_end = max(cursor_ms, segment.end_ms)
        else:
            piece_end = max(
                cursor_ms,
                segment.start_ms + round(duration * consumed_chars / total_chars),
            )
        results.append(
            SubtitleSegment(
                seq=0,
                start_ms=cursor_ms,
                end_ms=piece_end,
                source_text=piece,
            )
        )
        cursor_ms = piece_end

    return results


def split_long_segments(
    segments: list[SubtitleSegment],
    *,
    max_duration_ms: int = DEFAULT_MAX_DURATION_MS,
    max_chars: int = DEFAULT_MAX_CHARS,
    pause_threshold_ms: int = DEFAULT_PAUSE_THRESHOLD_MS,
) -> list[SubtitleSegment]:
    """统一对所有 ASR 识别结果执行长句切分，返回适合单屏观影且序号连续的 SubtitleSegment 列表。"""
    normalized: list[SubtitleSegment] = []

    for segment in segments:
        text = segment.source_text.strip()
        if not text:
            continue

        start_ms = max(0, segment.start_ms)
        end_ms = max(start_ms, segment.end_ms)

        if not _needs_split(start_ms, end_ms, text, max_duration_ms, max_chars):
            normalized.append(
                SubtitleSegment(
                    seq=0,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    source_text=text,
                    translated_text=segment.translated_text,
                )
            )
            continue

        if segment.words:
            normalized.extend(
                _split_by_words(
                    segment.words,
                    max_duration_ms=max_duration_ms,
                    max_chars=max_chars,
                    pause_threshold_ms=pause_threshold_ms,
                )
            )
        else:
            normalized.extend(
                _split_by_sentence(
                    SubtitleSegment(
                        seq=0,
                        start_ms=start_ms,
                        end_ms=end_ms,
                        source_text=text,
                    ),
                    max_duration_ms=max_duration_ms,
                    max_chars=max_chars,
                )
            )

    return [seg.model_copy(update={"seq": idx}) for idx, seg in enumerate(normalized, start=1)]
