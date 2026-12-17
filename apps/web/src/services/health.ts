import type { HealthStatus } from '@subflow/shared'

import { request } from '@/libs/api'

export function getHealth(signal?: AbortSignal) {
  return request<HealthStatus>('/health', { signal })
}
