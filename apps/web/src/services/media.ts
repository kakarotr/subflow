import type { MediaBrowseResult, MediaProbeResult } from '@subflow/shared'

import { request } from '@/libs/api'

/**
 * 浏览服务端 MEDIA_ROOT_DIR 预设目录下的子目录与视频文件
 */
export function browseMedia(path?: string, signal?: AbortSignal): Promise<MediaBrowseResult> {
  const query = path ? `?path=${encodeURIComponent(path)}` : ''
  return request<MediaBrowseResult>(`/media/browse${query}`, { signal })
}

/**
 * 探测指定本地电影文件容器内的全部 Audio Track 与推荐默认选项
 */
export function probeMedia(sourcePath: string, signal?: AbortSignal): Promise<MediaProbeResult> {
  return request<MediaProbeResult>('/media/probe', {
    method: 'POST',
    body: JSON.stringify({ sourcePath }),
    signal
  })
}
