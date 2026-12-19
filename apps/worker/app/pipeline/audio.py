import json
import subprocess
import threading
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from typing import Any, Protocol

from app.pipeline.cancellation import TaskCancellationToken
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


class AudioExtractor(Protocol):
    """音轨提取执行器协议，供核心流水线与 CLI 注入替换。"""

    def __call__(
        self,
        source_path: Path,
        output_path: Path,
        track_index: int | None = None,
        cancel_token: TaskCancellationToken | None = None,
        on_progress: Callable[[float], None] | None = None,
    ) -> Path: ...


class AudioExtractionError(Exception):
    """ffmpeg 提取音轨失败时抛出的基类异常。"""


class FfmpegNotFoundError(AudioExtractionError):
    """当前环境未安装或找不到 ffmpeg 可执行文件。"""


def probe_media_duration_ms(source_path: Path, timeout: float = 10.0) -> int | None:
    """调用 ffprobe 获取媒体总时长（毫秒），无法解析时返回 None。"""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(source_path),
    ]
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
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None

    if completed.returncode != 0:
        return None

    try:
        seconds = float(completed.stdout.strip())
    except ValueError:
        return None

    return int(seconds * 1000) if seconds > 0 else None


def extract_audio_track(
    source_path: Path,
    output_path: Path,
    track_index: int | None = None,
    cancel_token: TaskCancellationToken | None = None,
    on_progress: Callable[[float], None] | None = None,
) -> Path:
    """调用 ffmpeg 提取指定音轨为 16kHz 单声道 WAV，并支持进度回调与取消中止。"""
    if cancel_token is not None:
        cancel_token.check_cancelled()

    if not source_path.is_file():
        raise AudioExtractionError(f"视频文件不存在或不是有效文件: {source_path}")

    # 仅在需要上报进度时探测总时长，探测失败不影响正常提取
    total_duration_ms = probe_media_duration_ms(source_path) if on_progress is not None else None

    output_path.parent.mkdir(parents=True, exist_ok=True)
    map_spec = f"0:{track_index}" if track_index is not None else "0:a:0"
    cmd = [
        "ffmpeg",
        "-y",
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(source_path),
        "-map",
        map_spec,
        "-vn",
        "-sn",
        "-dn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        "-progress",
        "pipe:1",
        str(output_path),
    ]

    try:
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError as exc:
        raise FfmpegNotFoundError("未检测到 ffmpeg，请确认已安装 FFmpeg 并加入 PATH") from exc

    # 后台排空 stderr，防止子进程错误日志填满管道导致死锁
    stderr_chunks: list[str] = []

    def _drain_stderr() -> None:
        if process.stderr is not None:
            stderr_chunks.append(process.stderr.read())

    stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
    track_ctx = cancel_token.track_process(process) if cancel_token is not None else nullcontext()
    last_reported_pct = -1
    returncode = 0

    with process:
        stderr_thread.start()
        try:
            with track_ctx:
                if process.stdout is not None:
                    for raw_line in process.stdout:
                        if cancel_token is not None and cancel_token.is_cancelled:
                            break
                        if on_progress is None or not total_duration_ms:
                            continue
                        if raw_line.startswith("out_time_us="):
                            value = raw_line.split("=", 1)[1].strip()
                            if value.isdigit():
                                ratio = min(max((int(value) // 1000) / total_duration_ms, 0.0), 1.0)
                                pct = int(ratio * 100)
                                if pct > last_reported_pct:
                                    last_reported_pct = pct
                                    on_progress(ratio)
                        elif raw_line.strip() == "progress=end" and last_reported_pct < 100:
                            last_reported_pct = 100
                            on_progress(1.0)
                returncode = process.wait()
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=2.0)
            stderr_thread.join(timeout=2.0)

    # 必须在判断非零退出码之前检查取消，避免被中止的子进程误报为失败
    if cancel_token is not None:
        cancel_token.check_cancelled()

    if returncode != 0:
        detail = "".join(stderr_chunks).strip()[:300] or f"exit code {returncode}"
        raise AudioExtractionError(f"ffmpeg 提取音轨失败: {detail}")

    if not output_path.is_file() or output_path.stat().st_size == 0:
        raise AudioExtractionError(f"ffmpeg 未生成有效音频文件: {output_path}")

    return output_path
