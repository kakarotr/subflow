import type { TaskDto, TaskSseEvent, TaskStatus } from '@subflow/shared'

import { useCallback, useEffect, useRef, useState } from 'react'

import type { AppView } from '@/App'

import { listTasks, subscribeTaskEvents } from '@/services/task'

import { CreateTaskView } from './create-task-view'
import { applyTaskSseEvent, upsertTask } from './task-events'
import { TaskListView } from './task-list-view'

const TERMINAL_STATUSES: ReadonlySet<TaskStatus> = new Set(['completed', 'failed', 'cancelled'])

interface TasksWorkspaceProps {
  appView: AppView
  onNavigate: (view: AppView) => void
}

export function TasksWorkspace({ appView, onNavigate }: TasksWorkspaceProps) {
  const [tasks, setTasks] = useState<TaskDto[]>([])
  const [isLoading, setLoading] = useState(true)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const tasksRef = useRef<TaskDto[]>(tasks)

  const reloadTasks = useCallback(async (signal?: AbortSignal) => {
    try {
      const items = await listTasks(signal)
      setTasks(items)
      setErrorMessage(null)
    } catch (err) {
      if (signal?.aborted) return
      setErrorMessage(err instanceof Error ? err.message : '加载任务列表失败')
    } finally {
      if (!signal?.aborted) {
        setLoading(false)
      }
    }
  }, [])

  useEffect(() => {
    tasksRef.current = tasks
  }, [tasks])

  // 挂载时拉取一次完整快照，确保刷新页面后自动恢复任务状态
  useEffect(() => {
    const controller = new AbortController()

    listTasks(controller.signal)
      .then((items) => {
        setTasks(items)
        setErrorMessage(null)
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return
        setErrorMessage(err instanceof Error ? err.message : '加载任务列表失败')
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false)
        }
      })

    return () => controller.abort()
  }, [])

  // 挂载时建立 SSE 长连接，实时推进进度并在重连或遇到未知任务时补拉快照
  useEffect(() => {
    const handleEvent = (event: TaskSseEvent) => {
      const exists = tasksRef.current.some((item) => item.id === event.taskId)
      if (!exists) {
        void reloadTasks()
        return
      }
      setTasks((prev) => applyTaskSseEvent(prev, event))
    }
    return subscribeTaskEvents(handleEvent, () => void reloadTasks())
  }, [reloadTasks])

  /**
   * 任务创建成功后置顶写入本地列表，并跳回任务列表页观察实时进度
   */
  const handleCreated = (task: TaskDto) => {
    setTasks((prev) => upsertTask(prev, task))
    onNavigate({ kind: 'tasks' })
  }

  /**
   * 任务在列表操作后状态变更时同步更新本地快照；若本地已进入终态则忽略滞后的非终态响应
   */
  const handleTaskUpdated = (updated: TaskDto) => {
    setTasks((prev) =>
      prev.map((item) => {
        if (item.id !== updated.id) return item
        if (TERMINAL_STATUSES.has(item.status) && !TERMINAL_STATUSES.has(updated.status)) {
          return item
        }
        return updated
      })
    )
  }

  /**
   * 任务删除成功后从本地列表中移除对应记录
   */
  const handleTaskDeleted = (taskId: string) => {
    setTasks((prev) => prev.filter((item) => item.id !== taskId))
  }

  if (appView.kind === 'create') {
    return <CreateTaskView onCreated={handleCreated} onBack={() => onNavigate({ kind: 'tasks' })} />
  }

  return (
    <TaskListView
      tasks={tasks}
      isLoading={isLoading}
      errorMessage={errorMessage}
      onRetry={() => {
        setLoading(true)
        void reloadTasks()
      }}
      onCreate={() => onNavigate({ kind: 'create' })}
      onTaskUpdated={handleTaskUpdated}
      onTaskDeleted={handleTaskDeleted}
    />
  )
}
