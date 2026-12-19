import { get, post, stream, type StreamOptions } from '@/utils/request'

export type GenerationStatus = 'running' | 'completed' | 'cancelled' | 'error'

export interface GenerationSnapshot {
  generation_id: string
  conversation_id: number
  status: GenerationStatus
  content: string
  message_id: number | null
  event_count: number
  cancel_reason: string | null
  resumable: boolean
  created_at: string
  updated_at: string
}

export interface GenerationCancelResult {
  generation_id: string
  conversation_id: number
  status: string
}

export function getGeneration(generationId: string) {
  return get<GenerationSnapshot>(`/generations/${encodeURIComponent(generationId)}`)
}

export function cancelGeneration(generationId: string) {
  return post<GenerationCancelResult>(
    `/generations/${encodeURIComponent(generationId)}/cancel`,
  )
}

export async function* resumeGenerationStream(
  generationId: string,
  offset = 0,
  options: StreamOptions = {},
) {
  const path =
    `/generations/${encodeURIComponent(generationId)}/resume` +
    `?offset=${Math.max(0, Math.floor(offset))}`
  yield* stream(path, {}, options)
}
