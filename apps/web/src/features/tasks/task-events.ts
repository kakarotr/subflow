import type { TaskDto, TaskSseEvent } from '@subflow/shared'

/**
 * 将单条 SSE 任务事件不可变地合并到任务列表中；未命中对应任务时返回原数组引用
 */
export function applyTaskSseEvent(tasks: TaskDto[], event: TaskSseEvent): TaskDto[] {
  const index = tasks.findIndex((item) => item.id === event.taskId)
  if (index === -1) {
    return tasks
  }

  const target = tasks[index]
  const now = new Date().toISOString()

  let updated: TaskDto
  switch (event.type) {
    case 'task.progress':
      updated = {
        ...target,
        status: event.status,
        isActive: true,
        progress: event.progress,
        stageMessage: event.stageMessage,
        errorMessage: null,
        updatedAt: now
      }
      break
    case 'task.completed':
      updated = {
        ...target,
        status: 'completed',
        isActive: false,
        progress: 100,
        outputPath: event.outputPath,
        stageMessage: '任务已完成',
        errorMessage: null,
        updatedAt: now
      }
      break
    case 'task.failed':
      updated = {
        ...target,
        status: 'failed',
        isActive: false,
        errorMessage: event.errorMessage,
        updatedAt: now
      }
      break
    case 'task.cancelled':
      updated = {
        ...target,
        status: 'cancelled',
        isActive: false,
        stageMessage: '用户手动取消任务',
        updatedAt: now
      }
      break
  }

  const next = [...tasks]
  next[index] = updated
  return next
}

/**
 * 将新创建的任务置顶写入列表；若同 ID 记录已通过 SSE 或刷新先一步写入则保留较新状态，避免回退进度
 */
export function upsertTask(tasks: TaskDto[], incoming: TaskDto): TaskDto[] {
  const exists = tasks.some((item) => item.id === incoming.id)
  if (exists) {
    return tasks
  }
  return [incoming, ...tasks]
}
