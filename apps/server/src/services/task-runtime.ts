import type { TaskSseEvent } from "@subflow/shared"

export type TaskEventListener = (event: TaskSseEvent) => void

export class TaskRuntime {
  private activeTaskId: string | null = null
  private readonly listeners = new Set<TaskEventListener>()

  acquire(taskId: string): boolean {
    if (this.activeTaskId !== null) {
      return false
    }
    this.activeTaskId = taskId
    return true
  }

  release(taskId: string): void {
    if (this.activeTaskId === taskId) {
      this.activeTaskId = null
    }
  }

  getActiveTaskId(): string | null {
    return this.activeTaskId
  }

  subscribe(listener: TaskEventListener): () => void {
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }

  publish(event: TaskSseEvent): void {
    for (const listener of this.listeners) {
      listener(event)
    }
  }

  reset(): void {
    this.activeTaskId = null
    this.listeners.clear()
  }
}

export const taskRuntime = new TaskRuntime()
