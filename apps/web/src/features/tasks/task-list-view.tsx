import type { TaskDto, TaskStatus } from '@subflow/shared'

import {
  AlertDialog,
  Button,
  Card,
  Chip,
  type ChipVariants,
  Link,
  Tag,
  TagGroup
} from '@heroui/react'
import { Plus } from 'lucide-react'
import { useState } from 'react'

import { cancelTask, deleteTask } from '@/services/task'

interface TaskListViewProps {
  tasks: TaskDto[]
  isLoading: boolean
  errorMessage: string | null
  onRetry: () => void
  onCreate: () => void
  onTaskUpdated: (task: TaskDto) => void
  onTaskDeleted: (taskId: string) => void
}

type TaskActionType = 'cancel' | 'delete'

export type TaskFilter = 'all' | 'running' | 'completed' | 'failed' | 'cancelled'
// eslint-disable-next-line react-refresh/only-export-components
export const FILTER_OPTIONS: ReadonlyArray<{ key: TaskFilter; label: string }> = [
  { key: 'all', label: '全部' },
  { key: 'running', label: '运行中' },
  { key: 'completed', label: '已完成' },
  { key: 'failed', label: '失败' },
  { key: 'cancelled', label: '已取消' }
]

const RUNNING_STATUSES: ReadonlySet<TaskStatus> = new Set([
  'pending',
  'extracting',
  'transcribing',
  'translating'
])

const TASK_STATUS_META: Record<TaskStatus, { color: ChipVariants['color']; label: string }> = {
  pending: { color: 'default', label: '等待中' },
  extracting: { color: 'accent', label: '提取音轨' },
  transcribing: { color: 'accent', label: '语音识别' },
  translating: { color: 'accent', label: '中文翻译' },
  completed: { color: 'success', label: '已完成' },
  failed: { color: 'danger', label: '失败' },
  cancelled: { color: 'warning', label: '已取消' }
}

/**
 * 判断任务是否匹配指定状态筛选项
 */
function matchesTaskFilter(task: TaskDto, filter: TaskFilter): boolean {
  if (filter === 'all') return true
  if (filter === 'running') return RUNNING_STATUSES.has(task.status)
  return task.status === filter
}

/**
 * 统计各状态筛选项下的任务数量
 */
function countTasksByFilter(tasks: TaskDto[]): Record<TaskFilter, number> {
  const counts: Record<TaskFilter, number> = {
    all: tasks.length,
    running: 0,
    completed: 0,
    failed: 0,
    cancelled: 0
  }

  for (const task of tasks) {
    if (RUNNING_STATUSES.has(task.status)) {
      counts.running += 1
    } else if (task.status === 'completed') {
      counts.completed += 1
    } else if (task.status === 'failed') {
      counts.failed += 1
    } else if (task.status === 'cancelled') {
      counts.cancelled += 1
    }
  }

  return counts
}

/**
 * 将 ISO 时间戳格式化为本地 YYYY-MM-DD HH:mm 文本
 */
function formatDateTime(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) {
    return iso
  }

  const pad = (value: number) => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

/**
 * 格式化任务持久化的 Audio Track 展示文本
 */
function formatTaskAudioTrack(task: TaskDto): string | null {
  if (task.audioTrackMeta) {
    return `音轨 #${task.audioTrackMeta.index} (${task.audioTrackMeta.language || '未标注'})`
  }
  if (task.audioTrackIndex !== null) {
    return `音轨 #${task.audioTrackIndex}`
  }
  return null
}

interface TaskItemProps {
  task: TaskDto
  pendingAction: TaskActionType | null
  onCancel: (task: TaskDto) => void
  onDelete: (task: TaskDto) => void
}

function TaskItem({ task, pendingAction, onCancel, onDelete }: TaskItemProps) {
  const isActiveRunning = task.isActive
  const isInterrupted = !isActiveRunning && RUNNING_STATUSES.has(task.status)
  const status = isInterrupted
    ? { color: 'warning' as const, label: '已中断' }
    : TASK_STATUS_META[task.status]
  const clampedProgress = Math.max(0, Math.min(100, task.progress))
  const audioTrackLabel = formatTaskAudioTrack(task)
  const isBusy = pendingAction !== null

  return (
    <div className="flex flex-col justify-between gap-3.5 px-5 py-4 md:flex-row md:items-center">
      {/* 左侧：状态、标题、元信息、进度或异常说明 */}
      <div className="min-w-0 flex-1 space-y-2">
        <div className="flex items-center gap-2">
          <Chip variant="soft" color={status.color} size="sm">
            {status.label}
          </Chip>
          <Link className="truncate text-sm font-medium text-foreground no-underline">
            {task.title}
          </Link>
          <span className="shrink-0 font-mono text-xs text-muted tabular-nums">
            {clampedProgress}%
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted">
          <span className="truncate font-mono">{task.sourcePath}</span>
          {audioTrackLabel && <span className="shrink-0 font-mono">{audioTrackLabel}</span>}
          <span className="shrink-0 tabular-nums">{formatDateTime(task.createdAt)}</span>
        </div>

        {/* 仅真正在运行时展示实时进度条 */}
        {isActiveRunning && (
          <div className="space-y-1.5 pt-0.5">
            <div
              role="progressbar"
              aria-label={`${task.title} 处理进度`}
              aria-valuenow={clampedProgress}
              aria-valuemin={0}
              aria-valuemax={100}
              className="h-1.5 w-full overflow-hidden rounded bg-default"
            >
              <div
                className="h-full rounded bg-accent transition-[width] duration-200"
                style={{ width: `${clampedProgress}%` }}
              />
            </div>
            {task.stageMessage && <p className="text-xs text-muted">{task.stageMessage}</p>}
          </div>
        )}

        {/* 历史强杀残留提示 */}
        {isInterrupted && (
          <p className="text-xs text-warning">服务曾异常中断，该任务已停止，可直接删除清理</p>
        )}

        {/* 失败态展示错误详情 */}
        {task.status === 'failed' && task.errorMessage && (
          <p className="rounded border border-danger/30 bg-danger/10 px-2.5 py-1.5 text-xs text-danger">
            {task.errorMessage}
          </p>
        )}
      </div>

      {/* 右侧：按 isActive 二选一渲染操作按钮 */}
      <div className="flex shrink-0 items-center gap-2">
        {isActiveRunning ? (
          <Button
            variant="danger"
            className="button--danger-outline h-7 gap-1.5 px-2.5 text-xs"
            isDisabled={isBusy}
            onPress={() => onCancel(task)}
          >
            {pendingAction === 'cancel' ? '取消中...' : '取消'}
          </Button>
        ) : (
          <Button
            variant="danger"
            className="button--danger-outline h-7 gap-1.5 px-2.5 text-xs"
            isDisabled={isBusy}
            onPress={() => onDelete(task)}
          >
            {pendingAction === 'delete' ? '删除中...' : '删除'}
          </Button>
        )}
      </div>
    </div>
  )
}

export function TaskListView({
  tasks,
  isLoading,
  errorMessage,
  onRetry,
  onCreate,
  onTaskUpdated,
  onTaskDeleted
}: TaskListViewProps) {
  const [filter, setFilter] = useState<TaskFilter>('all')
  const [pendingAction, setPendingAction] = useState<{
    taskId: string
    type: TaskActionType
  } | null>(null)
  const [confirmDialog, setConfirmDialog] = useState<{
    isOpen: boolean
    task: TaskDto
    type: TaskActionType
  } | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const counts = countTasksByFilter(tasks)
  const visibleTasks = tasks.filter((task) => matchesTaskFilter(task, filter))
  const isConfirming = pendingAction !== null

  /**
   * 关闭二次确认弹窗（提交中禁止关闭）
   */
  const closeConfirmDialog = () => {
    if (isConfirming) return
    setConfirmDialog((prev) => (prev ? { ...prev, isOpen: false } : null))
  }

  /**
   * 确认执行当前弹窗对应的取消或删除操作并同步父级列表
   */
  const handleConfirmAction = async () => {
    if (!confirmDialog || isConfirming) return
    const { task, type } = confirmDialog

    setPendingAction({ taskId: task.id, type })
    setActionError(null)
    try {
      if (type === 'cancel') {
        const updated = await cancelTask(task.id)
        onTaskUpdated(updated)
      } else {
        await deleteTask(task.id)
        onTaskDeleted(task.id)
      }
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : type === 'cancel' ? '取消任务失败' : '删除任务失败'
      )
    } finally {
      setPendingAction(null)
      setConfirmDialog((prev) => (prev ? { ...prev, isOpen: false } : null))
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-xl font-semibold tracking-tight">任务列表</h2>
          <span className="text-xs text-muted">
            查看进度、预览字幕分句并导出纯中文 .srt 字幕产物
          </span>
        </div>
        <Button onPress={() => onCreate()}>
          <Plus />
          新建字幕任务
        </Button>
      </div>

      {errorMessage && (
        <div
          role="alert"
          className="flex items-center justify-between gap-3 rounded border border-danger/35 bg-danger/10 px-4 py-3 text-xs text-danger"
        >
          <span>{errorMessage}</span>
          <Button size="sm" variant="secondary" onPress={onRetry}>
            重试
          </Button>
        </div>
      )}

      {actionError && (
        <div
          role="alert"
          className="flex items-center justify-between gap-3 rounded border border-danger/35 bg-danger/10 px-4 py-3 text-xs text-danger"
        >
          <span>{actionError}</span>
          <Button size="sm" variant="ghost" onPress={() => setActionError(null)}>
            关闭
          </Button>
        </div>
      )}

      <Card className="gap-0 overflow-hidden border border-border p-0 shadow-none">
        <Card.Header className="flex-row items-center justify-between gap-3 border-b border-border px-5 py-3.5">
          <TagGroup
            aria-label="按状态筛选任务"
            selectionMode="single"
            disallowEmptySelection
            escapeKeyBehavior="none"
            selectedKeys={[filter]}
            onSelectionChange={(keys) => {
              if (keys === 'all') return
              const next = Array.from(keys)[0] as TaskFilter | undefined
              if (next) {
                setFilter(next)
              }
            }}
          >
            <TagGroup.List>
              {FILTER_OPTIONS.map((item) => (
                <Tag id={item.key} key={item.key} textValue={item.label}>
                  <span>{item.label}</span>
                  <span className="tabular-nums opacity-75">{counts[item.key]}</span>
                </Tag>
              ))}
            </TagGroup.List>
          </TagGroup>
          <span className="font-mono text-xs text-muted tabular-nums">
            显示 {visibleTasks.length} 条
          </span>
        </Card.Header>
        <Card.Content className="gap-0 divide-y divide-border p-0">
          {isLoading ? (
            <div className="px-5 py-10 text-center text-xs text-muted">正在加载任务列表...</div>
          ) : visibleTasks.length === 0 ? (
            <div className="px-5 py-10 text-center text-xs text-muted">
              {tasks.length === 0
                ? '暂无字幕任务，点击右上角「新建字幕任务」开始'
                : '当前筛选下暂无任务'}
            </div>
          ) : (
            visibleTasks.map((task) => (
              <TaskItem
                key={task.id}
                task={task}
                pendingAction={pendingAction?.taskId === task.id ? pendingAction.type : null}
                onCancel={(item) => setConfirmDialog({ isOpen: true, task: item, type: 'cancel' })}
                onDelete={(item) => setConfirmDialog({ isOpen: true, task: item, type: 'delete' })}
              />
            ))
          )}
        </Card.Content>
      </Card>

      {/* 取消 / 删除任务二次确认弹窗 */}
      <AlertDialog.Backdrop
        isOpen={confirmDialog?.isOpen ?? false}
        isKeyboardDismissDisabled={isConfirming}
        onOpenChange={(open) => {
          if (!open) closeConfirmDialog()
        }}
      >
        <AlertDialog.Container>
          <AlertDialog.Dialog className="sm:max-w-[420px]">
            <AlertDialog.Header>
              <AlertDialog.Icon status={confirmDialog?.type === 'cancel' ? 'warning' : 'danger'} />
              <AlertDialog.Heading>
                {confirmDialog?.type === 'cancel' ? '确认取消任务' : '确认删除任务'}
              </AlertDialog.Heading>
            </AlertDialog.Header>
            <AlertDialog.Body>
              {confirmDialog?.type === 'cancel' ? (
                <p className="text-xs leading-relaxed text-muted">
                  确定要中止{' '}
                  <span className="font-medium text-foreground">{confirmDialog.task.title}</span>{' '}
                  的当前流水线吗？任务端将立即停止音轨处理或翻译批次，并释放单任务执行锁。
                </p>
              ) : (
                <p className="text-xs leading-relaxed text-muted">
                  将永久删除{' '}
                  <span className="font-medium text-foreground">{confirmDialog?.task.title}</span>{' '}
                  的任务记录、已保存的字幕分句以及对应的本地临时工作目录（不会删除原电影文件与已导出的{' '}
                  <span className="font-mono">.zh.srt</span>）。
                </p>
              )}
            </AlertDialog.Body>
            <AlertDialog.Footer>
              <Button variant="secondary" isDisabled={isConfirming} onPress={closeConfirmDialog}>
                {confirmDialog?.type === 'cancel' ? '继续运行' : '取消'}
              </Button>
              <Button
                variant="danger"
                isDisabled={isConfirming}
                onPress={() => void handleConfirmAction()}
              >
                {confirmDialog?.type === 'cancel'
                  ? isConfirming
                    ? '取消中...'
                    : '确认取消任务'
                  : isConfirming
                    ? '删除中...'
                    : '确认删除'}
              </Button>
            </AlertDialog.Footer>
          </AlertDialog.Dialog>
        </AlertDialog.Container>
      </AlertDialog.Backdrop>
    </div>
  )
}
