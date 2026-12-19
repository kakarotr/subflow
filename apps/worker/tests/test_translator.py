import json
from types import SimpleNamespace
from typing import Any

import pytest

from app.pipeline.cancellation import TaskCancellationToken, TaskCancelledError
from app.pipeline.translator import (
    DEFAULT_BATCH_SIZE,
    OpenAISubtitleTranslator,
    TranslationError,
    translate_segments,
)
from app.schemas import MovieContext, MovieGlossaryEntry, SubtitleSegment


def _make_segments(count: int) -> list[SubtitleSegment]:
    """构造指定数量的意大利语测试分句。"""
    return [
        SubtitleSegment(
            seq=i,
            start_ms=(i - 1) * 1000,
            end_ms=i * 1000,
            source_text=f"Frase numero {i}.",
        )
        for i in range(1, count + 1)
    ]


def _make_fake_openai_client(handler: Any) -> Any:
    """构造仅暴露 chat.completions.create 的轻量假 OpenAI 客户端。"""

    class _FakeCompletions:
        def create(self, **kwargs: Any) -> Any:
            content = handler(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
            )

    return SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions()))


def test_openai_translator_fails_fast_when_llm_config_missing() -> None:
    """验证未注入 client 且缺少 LLM 必要配置时立即报错。"""
    with pytest.raises(ValueError, match="LLM_BASE_URL"):
        OpenAISubtitleTranslator(base_url="", api_key="k", model="m")
    with pytest.raises(ValueError, match="LLM_API_KEY"):
        OpenAISubtitleTranslator(base_url="https://example.com/v1", api_key="", model="m")
    with pytest.raises(ValueError, match="LLM_MODEL"):
        OpenAISubtitleTranslator(base_url="https://example.com/v1", api_key="k", model="")


def test_translate_segments_batches_with_movie_context_and_five_item_sliding_window() -> None:
    """验证 45 条分句按 40+5 分批，首批含 Movie Context，次批含前 5 条已译对照。"""
    assert 30 <= DEFAULT_BATCH_SIZE <= 50
    captured_requests: list[dict[str, Any]] = []

    def handler(kwargs: dict[str, Any]) -> str:
        captured_requests.append(kwargs)
        user_payload = json.loads(kwargs["messages"][1]["content"])
        items = user_payload["segments"]
        return json.dumps(
            {
                "translations": [
                    {"seq": item["seq"], "translatedText": f"第{item['seq']}句译文"}
                    for item in items
                ]
            },
            ensure_ascii=False,
        )

    translator = OpenAISubtitleTranslator(
        model="fake-llm",
        client=_make_fake_openai_client(handler),
    )
    context = MovieContext(
        title="绝美之城",
        synopsis="罗马晚年回忆",
        glossary=[MovieGlossaryEntry(source="Jep", target="杰普")],
    )
    batch_callbacks: list[tuple[int, int, int]] = []

    translated = translate_segments(
        _make_segments(45),
        translator,
        movie_context=context,
        on_batch_translated=lambda batch_map, done, total: batch_callbacks.append(
            (len(batch_map), done, total)
        ),
    )

    assert len(captured_requests) == 2
    first_payload = json.loads(captured_requests[0]["messages"][1]["content"])
    second_payload = json.loads(captured_requests[1]["messages"][1]["content"])

    assert first_payload["movieContext"] == {
        "title": "绝美之城",
        "synopsis": "罗马晚年回忆",
        "glossary": [{"source": "Jep", "target": "杰普"}],
    }
    assert first_payload["previousTranslations"] == []
    assert len(first_payload["segments"]) == 40

    assert len(second_payload["segments"]) == 5
    assert [item["seq"] for item in second_payload["previousTranslations"]] == [36, 37, 38, 39, 40]
    assert second_payload["previousTranslations"][0]["translatedText"] == "第36句译文"

    assert batch_callbacks == [(40, 40, 45), (5, 45, 45)]
    assert len(translated) == 45
    assert translated[0].translated_text == "第1句译文"
    assert translated[44].translated_text == "第45句译文"


def test_translate_segments_retries_on_bad_json_missing_extra_bool_seq_and_blank_text() -> None:
    """验证非法 JSON、缺失/多余/布尔 seq 与空译文都会触发自动重试，第 4 次成功即通过。"""
    responses = [
        "```json\nnot-valid-json\n```",
        json.dumps({"translations": [{"seq": 1, "translatedText": "只有一条"}]}),
        json.dumps(
            {
                "translations": [
                    {"seq": 1, "translatedText": "   "},
                    {"seq": 2, "translatedText": "第二句"},
                ]
            }
        ),
        json.dumps(
            {
                "translations": [
                    {"seq": True, "translatedText": "布尔序号"},
                    {"seq": 2, "translatedText": "第二句"},
                ]
            }
        ),
    ]
    # 前 3 次失败后第 4 次（最后一次允许重试）返回合法结果
    responses[-1] = json.dumps(
        {
            "translations": [
                {"seq": 1, "translatedText": "  第一句  "},
                {"seq": 2, "translatedText": "第二句"},
            ]
        },
        ensure_ascii=False,
    )

    translator = OpenAISubtitleTranslator(
        model="fake-llm",
        client=_make_fake_openai_client(lambda _kw: responses.pop(0)),
    )

    result = translate_segments(_make_segments(2), translator, batch_size=2, max_retries=3)

    assert [seg.translated_text for seg in result] == ["第一句", "第二句"]
    assert responses == []


def test_translate_segments_rejects_extra_or_bool_seq_and_preserves_prior_batch_on_exhaustion() -> (
    None
):
    """验证第 2 批连续 4 次失败（3 次重试耗尽）抛出 TranslationError 且第 1 批已触发落盘回调。"""
    calls = 0

    def handler(kwargs: dict[str, Any]) -> str:
        nonlocal calls
        calls += 1
        user_payload = json.loads(kwargs["messages"][1]["content"])
        if calls == 1:
            return json.dumps(
                {
                    "translations": [
                        {"seq": item["seq"], "translatedText": f"好{item['seq']}"}
                        for item in user_payload["segments"]
                    ]
                }
            )
        if calls == 2:
            # 多余 seq
            return json.dumps(
                {
                    "translations": [
                        {"seq": 3, "translatedText": "三"},
                        {"seq": 4, "translatedText": "四"},
                        {"seq": 99, "translatedText": "多余"},
                    ]
                }
            )
        if calls == 3:
            # 布尔 seq
            return json.dumps(
                {
                    "translations": [
                        {"seq": True, "translatedText": "错"},
                        {"seq": 4, "translatedText": "四"},
                    ]
                }
            )
        raise RuntimeError("llm network down")

    translator = OpenAISubtitleTranslator(
        model="fake-llm",
        client=_make_fake_openai_client(handler),
    )
    saved_batches: list[dict[int, str]] = []

    with pytest.raises(TranslationError, match="重试 3 次"):
        translate_segments(
            _make_segments(4),
            translator,
            batch_size=2,
            max_retries=3,
            on_batch_translated=lambda batch_map, _done, _total: saved_batches.append(
                dict(batch_map)
            ),
        )

    assert calls == 5  # 第 1 批 1 次 + 第 2 批首次与 3 次重试
    assert saved_batches == [{1: "好1", 2: "好2"}]


def test_translate_segments_stops_at_batch_boundary_when_cancelled() -> None:
    """验证批次间触发取消信号时立即抛出 TaskCancelledError 且不发起下一批请求。"""
    token = TaskCancellationToken("translate-cancel")
    calls = 0

    def handler(kwargs: dict[str, Any]) -> str:
        nonlocal calls
        calls += 1
        user_payload = json.loads(kwargs["messages"][1]["content"])
        return json.dumps(
            {
                "translations": [
                    {"seq": item["seq"], "translatedText": f"译{item['seq']}"}
                    for item in user_payload["segments"]
                ]
            }
        )

    translator = OpenAISubtitleTranslator(
        model="fake-llm",
        client=_make_fake_openai_client(handler),
    )
    saved_batches: list[dict[int, str]] = []

    def on_batch(batch_map: dict[int, str], _done: int, _total: int) -> None:
        saved_batches.append(dict(batch_map))
        token.cancel()

    with pytest.raises(TaskCancelledError):
        translate_segments(
            _make_segments(4),
            translator,
            batch_size=2,
            cancel_token=token,
            on_batch_translated=on_batch,
        )

    assert calls == 1
    assert saved_batches == [{1: "译1", 2: "译2"}]
