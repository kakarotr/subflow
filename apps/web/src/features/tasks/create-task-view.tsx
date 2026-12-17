import type { AudioTrack, MediaEntry, TaskDto } from '@subflow/shared'

import { Button, Card, Input, Tabs } from '@heroui/react'
import { useEffect, useRef, useState } from 'react'

import { ApiError } from '@/libs/api'
import { probeMedia } from '@/services/media'
import { createTask } from '@/services/task'

import type { ProbeState } from './audio-track-selector-card'

import { AudioTrackSelectorCard } from './audio-track-selector-card'
import { MediaBrowserPanel } from './media-browser-panel'

type SourceTab = 'browse' | 'manual'

interface CreateTaskViewProps {
  onCreated: (task: TaskDto) => void
  onBack: () => void
}

/**
 * 生成单条 Audio Track 的简要展示文本
 */
function formatTrackSummary(track: AudioTrack): string {
  const language = track.language || '未标注'
  return track.title
    ? `音轨 #${track.index} (${language} · ${track.title})`
    : `音轨 #${track.index} (${language})`
}

/**
 * 新建字幕任务视图：支持目录浏览或手输路径、自动探测音轨并确认后创建任务
 */
export function CreateTaskView({ onCreated, onBack }: CreateTaskViewProps) {
  const [sourceTab, setSourceTab] = useState<SourceTab>('browse')
  const [sourcePath, setSourcePath] = useState('')
  const [probeState, setProbeState] = useState<ProbeState>({ kind: 'idle' })
  const [selectedTrackIndex, setSelectedTrackIndex] = useState<number | null>(null)
  const [isSubmitting, setSubmitting] = useState(false)
  const [conflictMessage, setConflictMessage] = useState<string | null>(null)
  const [submitError, setSubmitError] = useState<string | null>(null)

  const probeAbortRef = useRef<AbortController | null>(null)

  // 组件卸载时中止尚未完成的音轨探测请求
  useEffect(() => {
    return () => {
      probeAbortRef.current?.abort()
    }
  }, [])

  /**
   * 调用服务端探测本地电影音轨，自动预选推荐音轨并取消前序并发请求
   */
  const runProbe = async (rawPath: string) => {
    const trimmed = rawPath.trim()
    if (!trimmed) {
      setProbeState({ kind: 'error', sourcePath: '', message: '请先输入本地电影文件路径' })
      setSelectedTrackIndex(null)
      return
    }

    probeAbortRef.current?.abort()
    const controller = new AbortController()
    probeAbortRef.current = controller

    setSubmitError(null)
    setConflictMessage(null)
    setSelectedTrackIndex(null)
    setProbeState({ kind: 'loading', sourcePath: trimmed })

    try {
      const result = await probeMedia(trimmed, controller.signal)
      if (controller.signal.aborted) return
      setProbeState({ kind: 'ready', result })
      setSelectedTrackIndex(result.recommendedTrackIndex)
    } catch (err) {
      if (controller.signal.aborted) return
      const message =
        err instanceof Error ? err.message : '音轨探测失败，请检查文件路径与任务端状态'
      setProbeState({ kind: 'error', sourcePath: trimmed, message })
    }
  }

  const handleSelectVideo = (entry: MediaEntry) => {
    setSourcePath(entry.path)
    void runProbe(entry.path)
  }

  const handleManualPathChange = (nextValue: string) => {
    setSourcePath(nextValue)
    setSubmitError(null)
    // 修改路径后清空与旧文件绑定的探测结果，避免错配音轨元数据
    if (probeState.kind !== 'idle') {
      probeAbortRef.current?.abort()
      setProbeState({ kind: 'idle' })
      setSelectedTrackIndex(null)
    }
  }

  const selectedTrack =
    probeState.kind === 'ready' && selectedTrackIndex !== null
      ? (probeState.result.tracks.find((track) => track.index === selectedTrackIndex) ?? null)
      : null

  const onStart = async () => {
    if (probeState.kind !== 'ready' || !selectedTrack) {
      setSubmitError('请先选择影片并确认识别音轨')
      return
    }

    setSubmitting(true)
    setConflictMessage(null)
    setSubmitError(null)

    try {
      const task = await createTask({
        sourcePath: probeState.result.sourcePath,
        audioTrackIndex: selectedTrack.index,
        audioTrackMeta: selectedTrack
      })
      onCreated(task)
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setConflictMessage(err.message)
      } else {
        setSubmitError(err instanceof Error ? err.message : '创建任务失败，请重试')
      }
    } finally {
      setSubmitting(false)
    }
  }

  const selectedBrowserPath =
    probeState.kind === 'ready'
      ? probeState.result.sourcePath
      : probeState.kind === 'loading'
        ? probeState.sourcePath
        : null

  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h2 className="text-xl font-semibold tracking-tight">新建字幕任务</h2>
        <p className="text-xs text-muted">直读本地影片路径，不上传视频文件</p>
      </div>

      {conflictMessage && (
        <div
          role="alert"
          className="flex flex-col justify-between gap-3 rounded border border-danger/40 bg-danger/10 p-4 text-xs sm:flex-row sm:items-center"
        >
          <div>
            <p className="font-semibold text-danger">无法启动新任务（409 Conflict）</p>
            <p className="mt-1">{conflictMessage}</p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <Button size="sm" variant="secondary" onPress={onBack}>
              返回查看运行中任务
            </Button>
            <Button size="sm" variant="ghost" onPress={() => setConflictMessage(null)}>
              关闭
            </Button>
          </div>
        </div>
      )}

      {/* 卡片 1：选择本地影片 */}
      <Card className="gap-0 overflow-hidden border border-border p-0 shadow-none">
        <Tabs
          className="gap-0"
          selectedKey={sourceTab}
          onSelectionChange={(key) => {
            if (key === 'browse' || key === 'manual') {
              setSourceTab(key)
            }
          }}
        >
          <Card.Header className="flex-row flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-3.5">
            <h3 className="text-sm font-semibold">选择本地影片</h3>
            <Tabs.ListContainer className="w-fit shrink-0">
              <Tabs.List>
                <Tabs.Tab
                  id="browse"
                  className="whitespace-nowrap data-[selected=true]:text-accent-foreground"
                >
                  浏览电影目录
                  <Tabs.Indicator className="bg-accent shadow-none" />
                </Tabs.Tab>
                <Tabs.Tab
                  id="manual"
                  className="whitespace-nowrap data-[selected=true]:text-accent-foreground"
                >
                  输入文件路径
                  <Tabs.Indicator className="bg-accent shadow-none" />
                </Tabs.Tab>
              </Tabs.List>
            </Tabs.ListContainer>
          </Card.Header>
          <Card.Content className="p-5">
            <Tabs.Panel id="browse" className="mt-0 p-0">
              <MediaBrowserPanel
                selectedPath={selectedBrowserPath}
                onSelectVideo={handleSelectVideo}
                onSwitchToManual={() => setSourceTab('manual')}
              />
            </Tabs.Panel>
            <Tabs.Panel id="manual" className="mt-0 p-0">
              <div className="flex flex-col gap-4 sm:flex-row">
                <Input
                  aria-label="本地电影绝对路径"
                  className="min-w-0 flex-1 font-mono text-xs"
                  value={sourcePath}
                  onChange={(e) => handleManualPathChange(e.currentTarget.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault()
                      void runProbe(sourcePath)
                    }
                  }}
                  placeholder="输入本地电影绝对路径，例如 D:\Movies\La.Grande.Bellezza.2013.mkv"
                />
                <Button
                  className="shrink-0"
                  isDisabled={probeState.kind === 'loading'}
                  onPress={() => void runProbe(sourcePath)}
                >
                  {probeState.kind === 'loading' ? '探测中...' : '探测音轨'}
                </Button>
              </div>
            </Tabs.Panel>
          </Card.Content>
        </Tabs>
      </Card>

      {/* 卡片 2：确认识别音轨（Audio Track） */}
      <AudioTrackSelectorCard
        probeState={probeState}
        selectedTrackIndex={selectedTrackIndex}
        onSelectTrack={setSelectedTrackIndex}
        onRetryProbe={(path) => void runProbe(path)}
      />

      {submitError && (
        <div
          role="alert"
          className="rounded border border-danger/35 bg-danger/10 px-3.5 py-2.5 text-xs text-danger"
        >
          {submitError}
        </div>
      )}

      <div className="flex flex-col justify-between gap-3 pt-1 sm:flex-row sm:items-center">
        <div className="text-xs text-muted">
          {selectedTrack ? `已选 ${formatTrackSummary(selectedTrack)}` : '尚未选择影片与音轨'}
        </div>
        <div className="flex items-center justify-end gap-2">
          <Button variant="secondary" isDisabled={isSubmitting} onPress={onBack}>
            取消
          </Button>
          <Button isDisabled={isSubmitting || !selectedTrack} onPress={onStart}>
            {isSubmitting ? '正在启动...' : '开始生成字幕'}
          </Button>
        </div>
      </div>
    </div>
  )
}
