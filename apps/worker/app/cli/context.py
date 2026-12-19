import json
from pathlib import Path

from pydantic import ValidationError

from app.schemas import MovieContext

SUPPORTED_TEXT_EXTENSIONS = {".txt", ".md"}


class MovieContextError(ValueError):
    """Movie Context 文件读取、扩展名或结构校验失败时抛出的异常。"""


def load_movie_context(
    context_path: Path | None = None,
    *,
    title: str | None = None,
) -> MovieContext | None:
    """加载并校验 Movie Context（支持 .json / .txt / .md），并按需合并覆盖片名。"""
    normalized_title = title.strip() or None if title is not None else None
    parsed: MovieContext | None = None

    if context_path is not None:
        resolved = context_path.expanduser().resolve()
        if not resolved.exists() or not resolved.is_file():
            raise MovieContextError(f"上下文文件不存在或不是有效文件：{resolved}")

        try:
            raw_text = resolved.read_text(encoding="utf-8")
        except OSError as exc:
            raise MovieContextError(f"无法读取上下文文件：{resolved}（{exc}）") from exc

        suffix = resolved.suffix.lower()
        # 按扩展名分支：.json 执行严格契约校验，.txt/.md 视作纯文本剧情简介
        if suffix == ".json":
            try:
                data = json.loads(raw_text)
            except json.JSONDecodeError as exc:
                raise MovieContextError(f"上下文 JSON 解析失败：{exc.msg}") from exc

            if not isinstance(data, dict):
                raise MovieContextError(
                    "上下文 JSON 根节点必须是对象（{ title, synopsis, glossary }）"
                )

            try:
                parsed = MovieContext.model_validate(data)
            except ValidationError as exc:
                raise MovieContextError(f"上下文 JSON 结构校验失败：{exc}") from exc
        elif suffix in SUPPORTED_TEXT_EXTENSIONS:
            synopsis = raw_text.strip() or None
            parsed = MovieContext(synopsis=synopsis) if synopsis is not None else None
        else:
            ext = resolved.suffix or "无扩展名"
            raise MovieContextError(f"不支持的上下文文件格式：{ext}（仅支持 .json、.txt、.md）")

    if normalized_title is not None:
        if parsed is None:
            return MovieContext(title=normalized_title)
        return parsed.model_copy(update={"title": normalized_title})

    if parsed is not None and not (parsed.title or parsed.synopsis or parsed.glossary):
        return None
    return parsed
