import type { MediaProbeResult } from '@subflow/shared'

import { Button, Card, Chip, Radio, RadioGroup, Spinner } from '@heroui/react'
import { Music } from 'lucide-react'

export type ProbeState =
  | { kind: 'idle' }
  | { kind: 'loading'; sourcePath: string }
  | { kind: 'error'; sourcePath: string; message: string }
  | { kind: 'ready'; result: MediaProbeResult }

interface AudioTrackSelectorCardProps {
  probeState: ProbeState
  selectedTrackIndex: number | null
  onSelectTrack: (trackIndex: number) => void
  onRetryProbe: (sourcePath: string) => void
}

/**
 * 判断音轨语言标签是否为意大利语（与任务端预选规则一致）
 */
function isItalianLanguage(language: string | null): boolean {
  if (!language) return false
  const normalized = language.trim().toLowerCase()
  return (
    normalized === 'ita' ||
    normalized === 'it' ||
    normalized.startsWith('it-') ||
    normalized.startsWith('it_')
  )
}

/**
 * 将声道数格式化为易读的观影声道标签
 */
function formatChannels(channels: number | null): string | null {
  if (channels === null) return null
  if (channels === 1) return '单声道'
  if (channels === 2) return '2.0 声道'
  if (channels === 6) return '5.1 声道'
  if (channels === 8) return '7.1 声道'
  return `${channels} 声道`
}

/**
 * 音轨探测与确认卡片：展示探测状态、自动预选提示并支持手动切换识别音轨
 */
export function AudioTrackSelectorCard({
  probeState,
  selectedTrackIndex,
  onSelectTrack,
  onRetryProbe
}: AudioTrackSelectorCardProps) {
  const probedTracks = probeState.kind === 'ready' ? probeState.result.tracks : []
  const recommendedTrack =
    probeState.kind === 'ready' && probeState.result.recommendedTrackIndex !== null
      ? (probedTracks.find((track) => track.index === probeState.result.recommendedTrackIndex) ??
        null)
      : null

  // 根据探测结果派生顶部预选徽标状态
  const preselectBadge =
    probeState.kind !== 'ready'
      ? null
      : probedTracks.length === 0
        ? { color: 'danger' as const, label: '未检测到音轨' }
        : recommendedTrack && isItalianLanguage(recommendedTrack.language)
          ? { color: 'success' as const, label: '已自动预选意大利语轨' }
          : { color: 'warning' as const, label: '无意语标签，已默认首条' }

  return (
    <Card className="gap-0 overflow-hidden border border-border p-0 shadow-none">
      <Card.Header className="flex-row flex-wrap items-center justify-between gap-2 border-b border-border px-5 py-3.5">
        <h3 className="text-sm font-semibold">确认识别音轨（Audio Track）</h3>
        {preselectBadge && (
          <Chip size="sm" variant="soft" color={preselectBadge.color}>
            {preselectBadge.label}
          </Chip>
        )}
      </Card.Header>
      <Card.Content className="p-5">
        {probeState.kind === 'idle' && (
          <div className="flex items-center gap-2.5 py-2 text-xs text-muted">
            <Music className="size-4 shrink-0" />
            <span>请在上方选择电影或输入本地路径，系统将自动探测容器内的全部音轨。</span>
          </div>
        )}

        {probeState.kind === 'loading' && (
          <div className="flex items-center gap-2.5 py-2 text-xs text-foreground">
            <Spinner size="sm" />
            <span>正在调用 ffprobe 探测本地视频音轨...</span>
          </div>
        )}

        {probeState.kind === 'error' && (
          <div
            role="alert"
            className="flex flex-col justify-between gap-3 rounded border border-danger/35 bg-danger/10 px-3.5 py-3 text-xs text-danger sm:flex-row sm:items-center"
          >
            <span>{probeState.message}</span>
            {probeState.sourcePath && (
              <Button
                size="sm"
                variant="secondary"
                className="shrink-0"
                onPress={() => onRetryProbe(probeState.sourcePath)}
              >
                重新探测
              </Button>
            )}
          </div>
        )}

        {probeState.kind === 'ready' && (
          <div className="space-y-3">
            <p className="font-mono text-xs break-all text-muted">{probeState.result.sourcePath}</p>

            {probedTracks.length === 0 ? (
              <div className="rounded border border-danger/35 bg-danger/10 px-3.5 py-3 text-xs text-danger">
                该视频文件未检测到可用的音频流，请换选其他影片文件。
              </div>
            ) : (
              <RadioGroup
                aria-label="选择识别音轨"
                className="gap-2"
                value={selectedTrackIndex !== null ? String(selectedTrackIndex) : ''}
                onChange={(value) => {
                  const parsed = Number(value)
                  if (Number.isInteger(parsed)) {
                    onSelectTrack(parsed)
                  }
                }}
              >
                {probedTracks.map((track) => {
                  const isSelected = track.index === selectedTrackIndex
                  const isRecommended = track.index === probeState.result.recommendedTrackIndex
                  const channelsLabel = formatChannels(track.channels)

                  return (
                    <Radio
                      key={track.index}
                      value={String(track.index)}
                      className={`m-0 flex cursor-pointer items-start gap-3 rounded border px-3.5 py-3 transition-colors ${
                        isSelected
                          ? 'border-accent bg-accent/5'
                          : 'border-border bg-surface-secondary hover:bg-default/50'
                      }`}
                    >
                      <Radio.Control className="mt-0.5">
                        <Radio.Indicator />
                      </Radio.Control>
                      <Radio.Content className="min-w-0 flex-1 gap-1">
                        <div className="flex flex-wrap items-center gap-2 text-xs">
                          <span className="font-mono font-semibold text-foreground">
                            音轨 #{track.index}
                          </span>
                          <Chip
                            size="sm"
                            variant="soft"
                            color={isItalianLanguage(track.language) ? 'success' : 'default'}
                          >
                            {track.language || '未标注语言'}
                          </Chip>
                          {isRecommended && (
                            <Chip size="sm" variant="soft" color="accent">
                              推荐
                            </Chip>
                          )}
                          {track.isDefault && (
                            <Chip size="sm" variant="tertiary">
                              容器默认
                            </Chip>
                          )}
                        </div>
                        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
                          {track.title && <span className="text-foreground">{track.title}</span>}
                          <span className="font-mono uppercase">{track.codec}</span>
                          {channelsLabel && <span>{channelsLabel}</span>}
                        </div>
                      </Radio.Content>
                    </Radio>
                  )
                })}
              </RadioGroup>
            )}
          </div>
        )}
      </Card.Content>
    </Card>
  )
}
