import json
import re
from collections.abc import Callable
from typing import Any, Protocol

from openai import OpenAI

from app.config import settings
from app.pipeline.cancellation import TaskCancellationToken, TaskCancelledError
from app.schemas import MovieContext, SubtitleSegment

DEFAULT_BATCH_SIZE = 40
SLIDING_WINDOW_SIZE = 5
MAX_BATCH_RETRIES = 3

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)
_SYSTEM_PROMPT = (
    "你是资深意大利语电影中文字幕翻译专家。请将输入 segments 中的意大利语台词翻译为"
    "自然、口语化、符合电影语境的简体中文。\n"
    "要求：\n"
    "1. 严格参考 movieContext 中的片名、简介和专有名词译法词表（如有）。\n"
    "2. 参考 previousTranslations 中的前序已译对照以保持人称、称谓与语气连贯（如有）。\n"
    "3. 必须且仅返回一个 JSON 对象，格式为 "
    '{"translations": [{"seq": <整数序号>, "translatedText": "<中文译文>"}]}。\n'
    "4. 输出中的 seq 必须与输入 segments 完全一一对应（不得缺失、重复或新增），"
    "translatedText 必须为非空纯中文译文，不要保留意大利语原文，也不要输出解释性文字。"
)


class TranslationError(RuntimeError):
    """分批翻译或译文结构校验失败时抛出的异常。"""


class SubtitleTranslator(Protocol):
    """单批意→中字幕翻译器契约，供 OpenAI 实现与测试替身共用。"""

    def translate_batch(
        self,
        batch: list[SubtitleSegment],
        *,
        movie_context: MovieContext | None = None,
        previous_translations: list[SubtitleSegment] | None = None,
    ) -> dict[int, str]: ...


def _strip_code_fence(text: str) -> str:
    """去除模型偶发包裹在 JSON 外层的 markdown 代码块标记。"""
    stripped = text.strip()
    match = _CODE_FENCE_RE.match(stripped)
    return match.group(1).strip() if match else stripped


def _parse_translation_response(raw_content: str) -> dict[int, str]:
    """解析 LLM 返回的 JSON 译文对象并校验字段类型与非空性。"""
    cleaned = _strip_code_fence(raw_content)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise TranslationError(f"翻译结果不是合法 JSON：{exc.msg}") from exc

    if not isinstance(data, dict) or not isinstance(data.get("translations"), list):
        raise TranslationError('翻译结果 JSON 必须包含列表字段 "translations"')

    result: dict[int, str] = {}
    for entry in data["translations"]:
        if not isinstance(entry, dict):
            raise TranslationError("翻译条目必须是 JSON 对象")

        seq = entry.get("seq")
        # Python 中 bool 是 int 子类，必须显式排除布尔值
        if not isinstance(seq, int) or isinstance(seq, bool):
            raise TranslationError(f"翻译条目 seq 必须是整数，收到：{seq!r}")

        if seq in result:
            raise TranslationError(f"翻译结果中存在重复 seq={seq}")

        text = entry.get("translatedText")
        if not isinstance(text, str) or not text.strip():
            raise TranslationError(f"分句 seq={seq} 的译文为空")

        result[seq] = text.strip()

    return result


def _validate_batch_translations(
    batch: list[SubtitleSegment],
    translated_map: dict[int, str],
) -> dict[int, str]:
    """严格校验单批译文 seq 与输入完全一一对应且全部非空。"""
    expected_seqs = {seg.seq for seg in batch}
    actual_seqs = set(translated_map.keys())
    if actual_seqs != expected_seqs:
        missing = sorted(expected_seqs - actual_seqs)
        extra = sorted(actual_seqs - expected_seqs)
        raise TranslationError(f"翻译结果 seq 与本批输入不一致（缺失：{missing}，多余：{extra}）")

    cleaned: dict[int, str] = {}
    for seg in batch:
        value = translated_map[seg.seq]
        if not isinstance(value, str) or not value.strip():
            raise TranslationError(f"分句 seq={seg.seq} 的译文为空")
        cleaned[seg.seq] = value.strip()
    return cleaned


class OpenAISubtitleTranslator:
    """基于 OpenAI 兼容 Chat Completions 协议的意→中分批翻译器。"""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        client: Any | None = None,
    ) -> None:
        """初始化 LLM 翻译配置与客户端；未注入外部客户端时执行 Fail-fast 校验。"""
        self.base_url = (settings.llm_base_url if base_url is None else base_url).strip()
        self.api_key = (settings.llm_api_key if api_key is None else api_key).strip()
        self.model = (settings.llm_model if model is None else model).strip()

        if client is not None:
            self._client = client
            return

        if not self.base_url:
            raise ValueError("执行翻译前请配置 LLM_BASE_URL")
        if not self.api_key:
            raise ValueError("执行翻译前请配置 LLM_API_KEY")
        if not self.model:
            raise ValueError("执行翻译前请配置 LLM_MODEL")

        self._client = OpenAI(base_url=self.base_url, api_key=self.api_key)

    def translate_batch(
        self,
        batch: list[SubtitleSegment],
        *,
        movie_context: MovieContext | None = None,
        previous_translations: list[SubtitleSegment] | None = None,
    ) -> dict[int, str]:
        """构造包含影片背景与滑动上下文的提示词，调用 LLM 并解析校验单批译文。"""
        payload = {
            "movieContext": (
                movie_context.model_dump(by_alias=True, exclude_none=True)
                if movie_context is not None
                else None
            ),
            "previousTranslations": [
                {
                    "seq": seg.seq,
                    "sourceText": seg.source_text,
                    "translatedText": seg.translated_text,
                }
                for seg in (previous_translations or [])
            ],
            "segments": [{"seq": seg.seq, "sourceText": seg.source_text} for seg in batch],
        }

        response = self._client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            response_format={"type": "json_object"},
        )

        choices = getattr(response, "choices", None) or []
        content = (
            getattr(getattr(choices[0], "message", None), "content", None) if choices else None
        )
        if not isinstance(content, str) or not content.strip():
            raise TranslationError("LLM 返回了空翻译内容")

        return _parse_translation_response(content)


def translate_segments(
    segments: list[SubtitleSegment],
    translator: SubtitleTranslator,
    *,
    movie_context: MovieContext | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    sliding_window: int = SLIDING_WINDOW_SIZE,
    max_retries: int = MAX_BATCH_RETRIES,
    cancel_token: TaskCancellationToken | None = None,
    on_batch_translated: Callable[[dict[int, str], int, int], None] | None = None,
) -> list[SubtitleSegment]:
    """按批执行上下文感知意→中翻译，支持单批最多重试 3 次与批次边界取消。"""
    if batch_size <= 0:
        raise ValueError("batch_size 必须为正整数")

    working = [seg.model_copy() for seg in segments]
    total = len(working)
    if total == 0:
        return working

    pending_indices = [
        idx
        for idx, seg in enumerate(working)
        if not (seg.translated_text and seg.translated_text.strip())
    ]

    for start in range(0, len(pending_indices), batch_size):
        if cancel_token is not None:
            cancel_token.check_cancelled()

        batch_indices = pending_indices[start : start + batch_size]
        batch = [working[idx] for idx in batch_indices]

        # 从紧邻当前批次之前的分句中抽取最多 sliding_window 条已译对照作为滑动上下文
        first_idx = batch_indices[0]
        previous_translated = (
            [
                seg
                for seg in working[:first_idx]
                if seg.translated_text and seg.translated_text.strip()
            ][-sliding_window:]
            if sliding_window > 0
            else []
        )

        last_error: Exception | None = None
        validated: dict[int, str] | None = None
        for attempt in range(max_retries + 1):
            if cancel_token is not None:
                cancel_token.check_cancelled()
            try:
                raw_map = translator.translate_batch(
                    batch,
                    movie_context=movie_context,
                    previous_translations=previous_translated,
                )
                validated = _validate_batch_translations(batch, raw_map)
                break
            except TaskCancelledError:
                raise
            except Exception as exc:
                last_error = exc
                if attempt >= max_retries:
                    break

        if validated is None:
            detail = str(last_error) if last_error is not None else "未知错误"
            seq_range = f"{batch[0].seq}–{batch[-1].seq}"
            raise TranslationError(
                f"翻译批次（seq {seq_range}）重试 {max_retries} 次后仍失败：{detail}"
            ) from last_error

        # 每批成功后立刻写回内存并回调落盘，确保后续失败或中断保留已有译文
        for idx in batch_indices:
            seg = working[idx]
            seg.translated_text = validated[seg.seq]

        translated_count = sum(
            1 for seg in working if seg.translated_text and seg.translated_text.strip()
        )
        if on_batch_translated is not None:
            on_batch_translated(validated, translated_count, total)

    return working
