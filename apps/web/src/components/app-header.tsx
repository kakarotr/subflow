import type { HealthStatus, ServiceConnectionStatus } from '@subflow/shared'

import { Breadcrumbs, BreadcrumbsItem, Chip, Popover, PopoverContent } from '@heroui/react'
import { useEffect, useState } from 'react'

import type { AppView } from '@/App'

import { getHealth } from '@/services/health'

type HealthState =
  { kind: 'checking' } | { kind: 'ready'; data: HealthStatus } | { kind: 'unreachable' }

type OverallHealthMeta = {
  pillLabel: string
  badgeLabel: string
  color: 'default' | 'success' | 'danger'
  hint: string | null
}

function deriveOverallMeta(health: HealthState): OverallHealthMeta {
  if (health.kind === 'checking') {
    return { pillLabel: '连接中...', badgeLabel: '检测中', color: 'default', hint: null }
  }

  if (health.kind === 'unreachable') {
    return {
      pillLabel: '服务未连接',
      badgeLabel: '服务端离线',
      color: 'danger',
      hint: '本地服务端（Server）未启动或无法访问，暂时无法读取历史任务或发起新任务。'
    }
  }

  const { db, worker } = health.data
  if (db === 'connected' && worker === 'connected') {
    return { pillLabel: '服务已连接', badgeLabel: '双端就绪', color: 'success', hint: null }
  }

  if (db === 'disconnected') {
    return {
      pillLabel: '数据库异常',
      badgeLabel: '部分离线',
      color: 'danger',
      hint: '服务端 SQLite 数据库连接异常，请检查本地数据目录权限或服务日志。'
    }
  }

  // db === 'connected' && worker === 'disconnected'（最常见的部分离线场景）
  return {
    pillLabel: '任务端未连接',
    badgeLabel: '部分离线',
    color: 'danger',
    hint: '任务端离线时仍可查看历史任务与导出已生成字幕，但无法探测音轨或发起新任务。'
  }
}

type ItemStatus = ServiceConnectionStatus | 'checking' | 'unknown'

const ITEM_META: Record<ItemStatus, { label: string; className: string }> = {
  checking: { label: '检测中', className: 'text-muted' },
  connected: { label: '已连接', className: 'text-success' },
  disconnected: { label: '未连接', className: 'text-danger' },
  unknown: { label: '未连接', className: 'text-danger' }
}

/**
 * 解析单个子服务（数据库或任务端）的展示状态
 */
function resolveItemMeta(health: HealthState, key: 'db' | 'worker') {
  if (health.kind === 'checking') {
    return ITEM_META.checking
  }
  if (health.kind === 'unreachable') {
    return ITEM_META.unknown
  }
  return ITEM_META[health.data[key]]
}

function ServerStatus({
  name,
  status
}: {
  name: string
  status: { label: string; className: string }
}) {
  return (
    <div className="flex items-center justify-between">
      <span className="text-muted">{name}</span>
      <Chip size="sm" className={status.className} variant="tertiary">
        {status.label}
      </Chip>
    </div>
  )
}

interface AppHeaderProps {
  appView: AppView
  onBack: () => void
}

export function AppHeader({ appView, onBack }: AppHeaderProps) {
  const [health, setHealth] = useState<HealthState>({ kind: 'checking' })

  useEffect(() => {
    const controller = new AbortController()

    getHealth(controller.signal)
      .then((data) => setHealth({ kind: 'ready', data }))
      .catch(() => {
        if (!controller.signal.aborted) {
          setHealth({ kind: 'unreachable' })
        }
      })

    return () => controller.abort()
  }, [])

  const overall = deriveOverallMeta(health)
  const dbMeta = resolveItemMeta(health, 'db')
  const workerMeta = resolveItemMeta(health, 'worker')
  const workerUrl = health.kind === 'ready' ? health.data.workerUrl : '-'

  return (
    <header className="sticky top-0 z-20 border-b border-black/10">
      <div className="mx-auto flex max-w-5xl items-center justify-between gap-3 px-4 py-3.5 sm:px-6">
        <div className="flex items-center gap-3">
          {appView.kind !== 'tasks' ? (
            <Breadcrumbs>
              <BreadcrumbsItem onPress={onBack}>任务列表</BreadcrumbsItem>
              <BreadcrumbsItem>
                {appView.kind === 'create' ? '新建字幕任务' : appView.title}
              </BreadcrumbsItem>
            </Breadcrumbs>
          ) : (
            <>
              <h1 className="text-lg font-semibold tracking-tight">SubFlow</h1>
              <Chip color="accent" variant="soft">
                意大利语 → 中文
              </Chip>
            </>
          )}
        </div>
        <Popover>
          <Popover.Trigger>
            <Chip color={overall.color}>{overall.pillLabel}</Chip>
          </Popover.Trigger>
          <PopoverContent className="w-64">
            <Popover.Dialog>
              <Popover.Heading>
                <div className="mb-2.5 flex items-center justify-between border-b pb-2">
                  <span className="text-xs font-medium">本地运行环境状态</span>
                  <Chip size="sm" variant="soft" color={overall.color}>
                    {overall.badgeLabel}
                  </Chip>
                </div>
              </Popover.Heading>
              <div className="space-y-2 text-xs">
                <ServerStatus name="数据库（SQLite）" status={dbMeta} />
                <ServerStatus name="任务端（Worker）" status={workerMeta} />
                <div className="flex items-center justify-between">
                  <span className="text-muted">任务端地址</span>
                  <span>{workerUrl}</span>
                </div>
              </div>
            </Popover.Dialog>
          </PopoverContent>
        </Popover>
      </div>
    </header>
  )
}
