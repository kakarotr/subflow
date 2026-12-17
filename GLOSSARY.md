# SubFlow

本地单机运行的个人电影字幕生成上下文：识别意大利语电影语音并生成中文字幕（目标语言恒定为中文）。

## Language

**Task（任务）**:
用户针对单个本地电影文件及所选音轨发起的一次字幕生成任务，覆盖从音轨提取、语音识别、中文翻译到字幕导出的完整生命周期。
_Avoid_: Job、Mission、任务实例

**Audio Track（音轨）**:
电影容器文件内可单独选择的一路音频流，例如意大利语原声、其他语言配音或导演评论音轨。
_Avoid_: Channel、声道、音频流

**Transcript（原始转录）**:
由语音识别产出并持久化的带时间戳意大利语分句集合，隶属于某个 Task，可在不重跑语音识别的前提下被多次重新翻译。
_Avoid_: Raw subtitles、ASR 结果、草稿字幕

**Subtitle Segment（字幕分句）**:
Transcript 与译文的基本时间单元，包含顺序编号、起止时间戳、意大利语原文及对应的中文译文。
_Avoid_: Cue、Line、字幕行

**Movie Context（影片上下文）**:
用户在创建或重译 Task 时可选补充的影片背景信息（片名、简介、人名与地名译法词表），用于在翻译阶段保持人称、口吻与专有名词一致。
_Avoid_: Prompt、翻译备注

**Subtitle（字幕产物）**:
基于已翻译的 Subtitle Segment 最终导出的纯中文 `.srt` 字幕文件。
_Avoid_: Caption、Transcript、双语字幕
