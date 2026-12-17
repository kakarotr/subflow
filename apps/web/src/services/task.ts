import type { CreateTaskInput, DeleteTaskResult, TaskDto, TaskSseEvent } from '@subflow/shared'

import { request } from '@/libs/api'

const TASK_SSE_EVENT_NAMES: readonly TaskSseEvent['type'][] = [
  'task.progress',
  'task.completed',
  'task.failed',
  'task.cancelled'
]

/**
 * 获取全部字幕任务列表快照
 */
export function listTasks(signal?: AbortSignal): Promise<TaskDto[]> {
  return request<TaskDto[]>('/tasks', {
    signal
  })
}

/**
 * 提交本地影片路径创建并启动字幕任务
 */
export function createTask(input: CreateTaskInput): Promise<TaskDto> {
  return request('/tasks', {
    method: 'POST',
    body: JSON.stringify(input)
  })
}

/**
 * 请求取消指定运行中的字幕任务
 */
export function cancelTask(taskId: string): Promise<TaskDto> {
  return request<TaskDto>(`/tasks/${encodeURIComponent(taskId)}/cancel`, {
    method: 'POST'
  })
}

/**
 * 删除非运行中的字幕任务及其关联分句和本地临时产物
 */
export function deleteTask(taskId: string): Promise<DeleteTaskResult> {
  return request<DeleteTaskResult>(`/tasks/${encodeURIComponent(taskId)}`, {
    method: 'DELETE'
  })
}

/**
 * 订阅服务端任务 SSE 事件流，返回用于取消订阅与关闭连接的清理函数
 */
export function subscribeTaskEvents(
  onEvent: (event: TaskSseEvent) => void,
  onReconnect?: () => void
) {
  const source = new EventSource('/api/tasks/events')
  let hasOpened = false

  // 解析具名事件帧的 JSON 载荷，忽略异常数据避免中断监听
  const handleEvent = (rawEvent: Event) => {
    if (!(rawEvent instanceof MessageEvent) || typeof rawEvent.data !== 'string') {
      return
    }

    try {
      const payload = JSON.parse(rawEvent.data) as TaskSseEvent
      onEvent(payload)
    } catch {
      // 忽略无法解析的异常事件帧
    }
  }

  // 注册服务端推送的全部具名 SSE 事件监听
  for (const eventName of TASK_SSE_EVENT_NAMES) {
    source.addEventListener(eventName, handleEvent)
  }

  // 仅在断线重连后触发快照同步，避免首次建立连接时与初始 listTasks 重复请求
  source.onopen = () => {
    if (hasOpened) {
      onReconnect?.()
    } else {
      hasOpened = true
    }
  }

  return () => {
    for (const eventName of TASK_SSE_EVENT_NAMES) {
      source.removeEventListener(eventName, handleEvent)
    }
    source.close()
  }
}
