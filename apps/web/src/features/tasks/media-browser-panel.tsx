import type { MediaBrowseResult, MediaEntry } from '@subflow/shared'

import { Button, Input, Spinner } from '@heroui/react'
import { ArrowUp, Check, Film, Folder, RefreshCw } from 'lucide-react'
import { useEffect, useState } from 'react'

import { ApiError } from '@/libs/api'
import { browseMedia } from '@/services/media'

type BrowseState =
  | { kind: 'loading' }
  | { kind: 'ready'; data: MediaBrowseResult }
  | { kind: 'error'; message: string; isUnconfigured: boolean }

interface MediaBrowserPanelProps {
  selectedPath: string | null
  onSelectVideo: (entry: MediaEntry) => void
  onSwitchToManual: () => void
}

/**
 * 将字节数格式化为易读的文件体积文本
 */
function formatFileSize(bytes?: number): string {
  if (bytes === undefined || bytes < 0) return ''
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB', 'TB']
  let size = bytes / 1024
  let unitIndex = 0
  while (size >= 1024 && unitIndex < units.length - 1) {
    size /= 1024
    unitIndex += 1
  }
  return `${size.toFixed(size >= 10 ? 1 : 2)} ${units[unitIndex]}`
}

/**
 * 本地媒体根目录浏览面板，支持子目录导航、关键字筛选与点击选片
 */
export function MediaBrowserPanel({
  selectedPath,
  onSelectVideo,
  onSwitchToManual
}: MediaBrowserPanelProps) {
  const [targetDir, setTargetDir] = useState<string | undefined>(undefined)
  const [reloadToken, setReloadToken] = useState(0)
  const [keyword, setKeyword] = useState('')
  const [browseState, setBrowseState] = useState<BrowseState>({ kind: 'loading' })

  useEffect(() => {
    const controller = new AbortController()

    browseMedia(targetDir, controller.signal)
      .then((data) => {
        setBrowseState({ kind: 'ready', data })
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return
        const message = err instanceof Error ? err.message : '读取媒体目录失败'
        const isUnconfigured =
          err instanceof ApiError && err.status === 400 && message.includes('MEDIA_ROOT_DIR')
        setBrowseState({ kind: 'error', message, isUnconfigured })
      })

    return () => controller.abort()
  }, [targetDir, reloadToken])

  const normalizedKeyword = keyword.trim().toLowerCase()
  const entries =
    browseState.kind === 'ready'
      ? browseState.data.entries.filter((entry) =>
          normalizedKeyword ? entry.name.toLowerCase().includes(normalizedKeyword) : true
        )
      : []

  const navigateTo = (nextDir: string | undefined) => {
    setBrowseState({ kind: 'loading' })
    setKeyword('')
    setTargetDir(nextDir)
  }

  const refresh = () => {
    setBrowseState({ kind: 'loading' })
    setReloadToken((prev) => prev + 1)
  }

  if (browseState.kind === 'error') {
    return (
      <div className="space-y-3 rounded border border-border bg-surface-secondary p-4 text-xs">
        <p className="text-danger">{browseState.message}</p>
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant="secondary" onPress={onSwitchToManual}>
            改为输入文件路径
          </Button>
          {!browseState.isUnconfigured && (
            <Button size="sm" variant="ghost" onPress={refresh}>
              重试
            </Button>
          )}
        </div>
      </div>
    )
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-col justify-between gap-2 sm:flex-row sm:items-center">
        <div className="flex min-w-0 items-center gap-2 text-xs text-muted">
          <Folder className="size-4 shrink-0" />
          <span className="truncate font-mono">
            {browseState.kind === 'ready' ? browseState.data.currentPath : '正在读取目录...'}
          </span>
        </div>

        <div className="flex items-center gap-2">
          {browseState.kind === 'ready' && browseState.data.parentPath && (
            <Button
              size="sm"
              variant="secondary"
              onPress={() => navigateTo(browseState.data.parentPath ?? undefined)}
            >
              <ArrowUp className="size-3.5" />
              返回上级
            </Button>
          )}
          <Input
            aria-label="筛选片名"
            className="w-full text-xs sm:w-44"
            placeholder="筛选片名..."
            value={keyword}
            onChange={(e) => setKeyword(e.currentTarget.value)}
          />
          <Button
            size="sm"
            variant="secondary"
            isDisabled={browseState.kind === 'loading'}
            onPress={refresh}
          >
            <RefreshCw className="size-3.5" />
            刷新
          </Button>
        </div>
      </div>

      <div className="overflow-hidden rounded border border-border bg-background">
        {browseState.kind === 'loading' ? (
          <div className="flex items-center justify-center gap-2 px-4 py-8 text-xs text-muted">
            <Spinner size="sm" />
            <span>正在加载媒体目录...</span>
          </div>
        ) : entries.length === 0 ? (
          <div className="px-4 py-8 text-center text-xs text-muted">
            {normalizedKeyword ? '当前目录下没有匹配的文件夹或视频文件' : '当前目录下暂无视频文件'}
          </div>
        ) : (
          <div className="max-h-72 divide-y divide-border overflow-y-auto">
            {entries.map((entry) => {
              const isSelected = entry.kind === 'video' && selectedPath === entry.path

              return (
                <button
                  key={entry.path}
                  type="button"
                  onClick={() => {
                    if (entry.kind === 'directory') {
                      navigateTo(entry.path)
                    } else {
                      onSelectVideo(entry)
                    }
                  }}
                  className={`flex w-full cursor-pointer items-center justify-between gap-3 px-4 py-2.5 text-left text-xs transition-colors ${
                    isSelected ? 'bg-accent/10 text-foreground' : 'hover:bg-surface-secondary'
                  }`}
                >
                  <div className="flex min-w-0 items-center gap-2.5">
                    {entry.kind === 'directory' ? (
                      <Folder className="size-4 shrink-0 text-muted" />
                    ) : (
                      <Film
                        className={`size-4 shrink-0 ${isSelected ? 'text-accent' : 'text-muted'}`}
                      />
                    )}
                    <span className="truncate font-mono">{entry.name}</span>
                  </div>
                  <div className="flex shrink-0 items-center gap-2 text-muted">
                    {entry.kind === 'directory' ? (
                      <span>文件夹</span>
                    ) : (
                      <>
                        {entry.size !== undefined && (
                          <span className="font-mono tabular-nums">
                            {formatFileSize(entry.size)}
                          </span>
                        )}
                        {isSelected && <Check className="size-3.5 text-accent" />}
                      </>
                    )}
                  </div>
                </button>
              )
            })}
          </div>
        )}
      </div>
    </div>
  )
}
