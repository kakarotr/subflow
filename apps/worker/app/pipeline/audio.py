import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.schemas import AudioTrack, MediaProbeResponse

FfprobeRunner = Callable[[Path], dict[str, Any]]


class MediaProbeError(Exception):
    """ffprobe 探测媒体文件失败时抛出的基类异常。"""


class MediaFileNotFoundError(MediaProbeError):
    """目标电影文件不存在或不是普通文件。"""


class FfprobeNotFoundError(MediaProbeError):
    """当前环境未安装或找不到 ffprobe 可执行文件。"""


class FfprobeTimeoutError(MediaProbeError):
    """ffprobe 执行超时。"""


def run_ffprobe(source_path: Path, timeout: float = 10.0) -> dict[str, Any]:
    """调用系统 ffprobe 探测视频文件的音频流元数据并返回解析后的 JSON 对象。"""
    # 先校验目标路径，避免与下方找不到 ffprobe 命令抛出的 FileNotFoundError 混淆
    if not source_path.is_file():
        raise MediaFileNotFoundError(f"电影文件不存在或不是有效文件: {source_path}")

    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "a",
        "-show_entries",
        "stream=index,codec_name,channels:stream_disposition=default:stream_tags=language,title",
        "-of",
        "json",
        str(source_path),
    ]

    # 以参数列表执行外部命令，显式使用 UTF-8 兼容 Windows 与非 ASCII 元数据
    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )

    except FileNotFoundError as exc:
        raise FfprobeNotFoundError("未检测到 ffprobe，请确认已安装 FFmpeg 并加入 PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise FfprobeTimeoutError(f"ffprobe 探测超时（>{timeout:g}s）") from exc

    if completed.returncode != 0:
        detail = completed.stderr.strip()[:300] or f"exit code {completed.returncode}"
        raise MediaProbeError(f"ffprobe 探测失败: {detail}")

    # 解析 ffprobe 标准输出并确保顶层结构为 JSON 对象
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise MediaProbeError("ffprobe 返回了无效的 JSON 输出") from exc

    if not isinstance(payload, dict):
        raise MediaProbeError("ffprobe 输出格式异常，缺少顶层对象")

    return payload


def _normalize_text(value: Any) -> str | None:
    """将空白字符串归一化为 None"""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _is_italian_language(language: str | None) -> bool:
    """判断语言标签是否为意大利语（兼容 ita / it / it-IT 等写法）。"""
    if not language:
        return False

    normalized = language.strip().lower()
    return normalized in {"ita", "it"} or normalized.startswith(("it-", "it_"))


def _parse_audio_track(stream: dict[str, Any]) -> AudioTrack | None:
    """将单条 ffprobe 音频流字典转换为 AudioTrack 模型。"""
    raw_index = stream.get("index")
    if not isinstance(raw_index, int) or isinstance(raw_index, bool) or raw_index < 0:
        return None

    # 统一将 tags 键转小写，兼容部分容器输出大写标签键
    raw_tags = stream.get("tags")
    tags = (
        {str(key).lower(): value for key, value in raw_tags.items()}
        if isinstance(raw_tags, dict)
        else {}
    )

    language = _normalize_text(tags.get("language"))
    if language and language.lower() == "und":
        language = None

    raw_channels = stream.get("channels")
    channels = (
        raw_channels
        if isinstance(raw_channels, int) and not isinstance(raw_channels, bool) and raw_channels > 0
        else None
    )

    disposition = stream.get("disposition")
    is_default = isinstance(disposition, dict) and disposition.get("default") == 1

    return AudioTrack(
        index=raw_index,
        codec=_normalize_text(stream.get("codec_name")) or "unknown",
        language=language,
        title=_normalize_text(tags.get("title")),
        channels=channels,
        is_default=is_default,
    )


def select_recommended_track_index(tracks: list[AudioTrack]) -> int | None:
    """按意大利语优先（多条时优先容器默认轨）、无标签兜底第一条的规则计算推荐音轨。"""
    if not tracks:
        return None

    italian_tracks = [track for track in tracks if _is_italian_language(track.language)]
    if italian_tracks:
        for track in italian_tracks:
            if track.is_default:
                return track.index
        return italian_tracks[0].index

    return tracks[0].index


def probe_audio_tracks(
    source_path: Path, runner: FfprobeRunner = run_ffprobe
) -> MediaProbeResponse:
    """探测视频容器内的全部 Audio Track 元数据并返回推荐默认选项。"""
    payload = runner(source_path)
    raw_streams = payload.get("streams")
    streams = raw_streams if isinstance(raw_streams, list) else []

    tracks = [
        track
        for item in streams
        if isinstance(item, dict) and (track := _parse_audio_track(item)) is not None
    ]

    return MediaProbeResponse(
        source_path=str(source_path),
        tracks=tracks,
        recommended_track_index=select_recommended_track_index(tracks),
    )
