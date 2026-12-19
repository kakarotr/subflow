import hashlib
import logging
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from app.config import settings
from app.schemas import CliTaskState

logger = logging.getLogger(__name__)

CLI_TASKS_DIR_NAME = "cli-tasks"
STATE_FILE_NAME = "state.json"
TMP_DIR_NAME = "tmp"


class TaskStateError(ValueError):
    """任务状态定位、读取或前置条件校验失败时抛出的异常。"""


@dataclass(frozen=True)
class CliTaskPaths:
    """单个影片在本地 CLI 状态目录下的路径集合。"""

    task_dir: Path
    state_path: Path
    tmp_dir: Path


@dataclass(frozen=True)
class CliTaskRecord:
    """本地已保存任务的摘要记录，供 list 展示状态与文件路径。"""

    state_path: Path
    state: CliTaskState


def get_cli_tasks_dir(base_dir: Path | None = None) -> Path:
    """返回本地 CLI 任务存储根目录，未指定时回退至数据目录下的 cli-tasks"""
    if base_dir is not None:
        return base_dir
    return settings.resolved_data_dir / CLI_TASKS_DIR_NAME


def _slugify_movie_name(source_path: Path, max_length: int = 48) -> str:
    """将电影名规范化为跨平台安全的短目录前缀"""
    # 拆解重音字符（如意大利语 è/à）后再过滤非法字符，保证 Windows/macOS 路径安全
    normalized = unicodedata.normalize("NFKD", source_path.stem)
    ascii_stem = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_stem).strip("-")
    slug = slug[:max_length].rstrip("-")
    return slug or "movie"


def resolve_task_paths(source_path: Path, base_dir: Path | None = None) -> CliTaskPaths:
    """按规范化电影名与源视频绝对路径短哈希计算单影片工作目录及状态文件路径。"""
    resolved_source = source_path.expanduser().resolve()
    slug = _slugify_movie_name(resolved_source)
    path_hash = hashlib.sha256(str(resolved_source).encode("utf-8")).hexdigest()[:8]

    task_dir = get_cli_tasks_dir(base_dir) / f"{slug}-{path_hash}"
    return CliTaskPaths(
        task_dir=task_dir,
        state_path=task_dir / STATE_FILE_NAME,
        tmp_dir=task_dir / TMP_DIR_NAME,
    )


def load_task_state(state_path: Path) -> CliTaskState | None:
    """从指定路径读取并反序列化 CLI 任务状态 JSON；不存在时返回 None。"""
    if not state_path.is_file():
        return None
    return CliTaskState.model_validate_json(state_path.read_text(encoding="utf-8"))


def save_task_state(state_path: Path, state: CliTaskState) -> None:
    """刷新更新时间并以原子替换方式持久化 CLI 任务状态 JSON。"""
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state.updated_at = datetime.now(UTC).isoformat()

    # 先写同目录临时文件再原子替换，避免中断导致状态文件写残
    tmp_path = state_path.with_suffix(".json.tmp")
    tmp_path.write_text(state.model_dump_json(by_alias=True, indent=2), encoding="utf-8")
    os.replace(tmp_path, state_path)


def resolve_target_task_state(target: Path, base_dir: Path | None = None) -> CliTaskRecord:
    """支持通过原视频路径或状态 JSON 路径定位任务，并校验已产出 Transcript。"""
    resolved = target.expanduser().resolve()

    # 状态 JSON 路径直接加载，不强校验 state.source_path 对应的原视频是否仍存在
    if resolved.suffix.lower() == ".json":
        if resolved.is_dir():
            raise TaskStateError(f"指定状态路径是目录而非 JSON 文件：{resolved}")
        if not resolved.exists():
            raise TaskStateError(f"任务状态文件不存在：{resolved}")
        state_path = resolved
    else:
        if resolved.is_dir():
            raise TaskStateError(f"指定路径是目录而非有效文件：{resolved}")
        state_path = resolve_task_paths(resolved, base_dir=base_dir).state_path
        if not state_path.is_file():
            raise TaskStateError(
                f"未找到该视频对应的本地任务状态：{state_path}（请先执行 subflow run）"
            )

    try:
        state = load_task_state(state_path)
    except (OSError, ValidationError) as exc:
        raise TaskStateError(f"无法解析任务状态文件 {state_path}：{exc}") from exc

    if state is None:
        raise TaskStateError(f"任务状态文件不存在：{state_path}")
    if not state.segments:
        raise TaskStateError(
            f"任务尚未产出 Transcript（原始转录分句），请先执行 subflow run：{state_path}"
        )

    return CliTaskRecord(state_path=state_path, state=state)


def list_task_states(base_dir: Path | None = None) -> list[CliTaskRecord]:
    """扫描本地 CLI 状态目录并返回按最近更新时间倒序排列的任务记录列表。"""
    tasks_dir = get_cli_tasks_dir(base_dir)
    if not tasks_dir.is_dir():
        return []

    records: list[CliTaskRecord] = []
    for entry in tasks_dir.iterdir():
        if not entry.is_dir():
            continue

        state_path = entry / STATE_FILE_NAME
        if not state_path.is_file():
            continue

        try:
            state = load_task_state(state_path)
        except (OSError, ValidationError) as exc:
            logger.warning("跳过无法解析的任务状态文件 %s: %s", state_path, exc)
            continue

        if state is not None:
            records.append(CliTaskRecord(state_path=state_path, state=state))

    records.sort(key=lambda item: item.state.updated_at, reverse=True)
    return records
