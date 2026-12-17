export interface ApiResponse<T = null> {
  code: number
  message: string
  data: T
}

export type ServiceConnectionStatus = "connected" | "disconnected"

export interface HealthStatus {
  db: ServiceConnectionStatus
  workerUrl: string
  worker: ServiceConnectionStatus
}
