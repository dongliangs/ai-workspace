import type { ChatMode } from '@/composables/chat/useChatMode'

const STORAGE_KEY = 'aws_generation_recovery_v2'
const LEGACY_STORAGE_KEY = 'aws_generation_recovery_v1'
const MAX_AGE_MS = 30 * 60 * 1000
const MAX_RECORDS = 20
const CHAT_MODES: ChatMode[] = ['chat', 'agent', 'knowledge']

export interface PendingGeneration {
  generationId: string
  conversationId: number | null
  mode: ChatMode
  startedAt: number
  /** 已消费的原始 SSE 事件数；同页重连时从这里续传，页面刷新时仍从 0 重建。 */
  eventOffset: number
  /** 用户已请求停止；网络恢复后应重试取消，而不是继续恢复回答。 */
  cancelRequestedAt?: number | null
}

type RecoveryMap = Record<string, PendingGeneration | undefined>
type LegacyRecoveryMap = Partial<Record<ChatMode, PendingGeneration>>

function normalizeRecord(record: PendingGeneration): PendingGeneration {
  return {
    ...record,
    eventOffset:
      Number.isInteger(record.eventOffset) && record.eventOffset > 0
        ? record.eventOffset
        : 0,
    cancelRequestedAt:
      typeof record.cancelRequestedAt === 'number'
        ? record.cancelRequestedAt
        : null,
  }
}

function isPendingGeneration(value: unknown): value is PendingGeneration {
  if (typeof value !== 'object' || value == null) return false
  const record = value as Partial<PendingGeneration>
  return (
    typeof record.generationId === 'string' &&
    record.generationId.length > 0 &&
    (record.conversationId == null ||
      (typeof record.conversationId === 'number' &&
        Number.isFinite(record.conversationId))) &&
    CHAT_MODES.includes(record.mode as ChatMode) &&
    typeof record.startedAt === 'number' &&
    Number.isFinite(record.startedAt)
  )
}

function pruneRecords(map: RecoveryMap): RecoveryMap {
  const now = Date.now()
  const records = Object.values(map)
    .filter((record): record is PendingGeneration => Boolean(record))
    .filter((record) => now - record.startedAt <= MAX_AGE_MS)
    .sort((a, b) => b.startedAt - a.startedAt)
    .slice(0, MAX_RECORDS)

  return Object.fromEntries(
    records.map((record) => [record.generationId, normalizeRecord(record)]),
  )
}

function writeMap(value: RecoveryMap) {
  try {
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(pruneRecords(value)))
  } catch {
    // 隐私模式或存储配额异常时，恢复能力降级，但不影响正在进行的对话。
  }
}

function readLegacyMap(): RecoveryMap {
  try {
    const raw = sessionStorage.getItem(LEGACY_STORAGE_KEY)
    if (!raw) return {}
    const legacy = JSON.parse(raw) as LegacyRecoveryMap
    const records = Object.values(legacy).filter(isPendingGeneration)
    if (!records.length) return {}
    const migrated = Object.fromEntries(
      records.map((record) => [record.generationId, normalizeRecord(record)]),
    )
    writeMap(migrated)
    sessionStorage.removeItem(LEGACY_STORAGE_KEY)
    return migrated
  } catch {
    return {}
  }
}

function readMap(): RecoveryMap {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY)
    if (!raw) return pruneRecords(readLegacyMap())
    const parsed = JSON.parse(raw) as Record<string, unknown>
    if (typeof parsed !== 'object' || parsed == null || Array.isArray(parsed)) {
      return {}
    }
    return pruneRecords(
      Object.fromEntries(
        Object.entries(parsed)
          .filter((entry): entry is [string, PendingGeneration] =>
            isPendingGeneration(entry[1]),
          )
          .map(([generationId, record]) => [
            generationId,
            normalizeRecord(record),
          ]),
      ),
    )
  } catch {
    return {}
  }
}

export function savePendingGeneration(record: PendingGeneration) {
  const map = readMap()
  map[record.generationId] = normalizeRecord(record)
  writeMap(map)
}

export function updatePendingConversation(
  mode: ChatMode,
  generationId: string,
  conversationId: number,
) {
  const map = readMap()
  const current = map[generationId]
  if (current?.mode !== mode) return
  map[generationId] = { ...current, conversationId }
  writeMap(map)
}

export function updatePendingProgress(
  mode: ChatMode,
  generationId: string,
  eventOffset: number,
) {
  const map = readMap()
  const current = map[generationId]
  if (current?.mode !== mode) return
  map[generationId] = {
    ...current,
    eventOffset: Math.max(0, Math.floor(eventOffset)),
  }
  writeMap(map)
}

export function markPendingCancellation(mode: ChatMode, generationId: string) {
  const map = readMap()
  const current = map[generationId]
  if (current?.mode !== mode) return
  map[generationId] = {
    ...current,
    cancelRequestedAt: current.cancelRequestedAt ?? Date.now(),
  }
  writeMap(map)
}

export function listPendingGenerations(
  mode: ChatMode,
  conversationId?: number | null,
): PendingGeneration[] {
  return Object.values(readMap())
    .filter((record): record is PendingGeneration => Boolean(record))
    .filter((record) => record.mode === mode)
    .filter(
      (record) =>
        conversationId == null || record.conversationId === conversationId,
    )
    .sort((a, b) => b.startedAt - a.startedAt)
}

export function loadPendingGeneration(
  mode: ChatMode,
  conversationId?: number | null,
): PendingGeneration | null {
  return listPendingGenerations(mode, conversationId)[0] ?? null
}

export function clearPendingGeneration(mode: ChatMode, generationId?: string) {
  const map = readMap()
  if (generationId) {
    if (map[generationId]?.mode === mode) map[generationId] = undefined
  } else {
    for (const [id, record] of Object.entries(map)) {
      if (record?.mode === mode) map[id] = undefined
    }
  }
  writeMap(map)
}
