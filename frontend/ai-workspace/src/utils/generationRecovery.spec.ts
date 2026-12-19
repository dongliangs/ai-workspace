import { beforeEach, describe, expect, it } from 'vitest'
import {
  clearPendingGeneration,
  listPendingGenerations,
  loadPendingGeneration,
  markPendingCancellation,
  savePendingGeneration,
  updatePendingConversation,
  updatePendingProgress,
} from './generationRecovery'

describe('generationRecovery', () => {
  beforeEach(() => {
    sessionStorage.clear()
  })

  it('keeps multiple pending generations for the same mode', () => {
    savePendingGeneration({
      generationId: 'gen-a',
      conversationId: 11,
      mode: 'chat',
      startedAt: Date.now() - 1000,
      eventOffset: 1,
    })
    savePendingGeneration({
      generationId: 'gen-b',
      conversationId: 12,
      mode: 'chat',
      startedAt: Date.now(),
      eventOffset: 2,
    })

    expect(listPendingGenerations('chat')).toHaveLength(2)
    expect(loadPendingGeneration('chat')?.generationId).toBe('gen-b')
    expect(loadPendingGeneration('chat', 11)?.generationId).toBe('gen-a')
  })

  it('updates only the targeted generation', () => {
    const startedAt = Date.now()
    savePendingGeneration({
      generationId: 'gen-a',
      conversationId: null,
      mode: 'chat',
      startedAt,
      eventOffset: 0,
    })
    savePendingGeneration({
      generationId: 'gen-b',
      conversationId: 2,
      mode: 'chat',
      startedAt,
      eventOffset: 1,
    })

    updatePendingConversation('chat', 'gen-a', 23)
    updatePendingProgress('chat', 'gen-a', 7)

    expect(loadPendingGeneration('chat', 23)).toMatchObject({
      generationId: 'gen-a',
      conversationId: 23,
      eventOffset: 7,
    })
    expect(loadPendingGeneration('chat', 2)).toMatchObject({
      generationId: 'gen-b',
      conversationId: 2,
      eventOffset: 1,
    })
  })

  it('marks cancellation without resuming the generation', () => {
    savePendingGeneration({
      generationId: 'gen-cancel',
      conversationId: 8,
      mode: 'agent',
      startedAt: Date.now(),
      eventOffset: 3,
    })

    markPendingCancellation('agent', 'gen-cancel')

    expect(loadPendingGeneration('agent', 8)).toMatchObject({
      generationId: 'gen-cancel',
      cancelRequestedAt: expect.any(Number),
    })
  })

  it('does not let a stale generation overwrite the newer record', () => {
    savePendingGeneration({
      generationId: 'gen-new',
      conversationId: 2,
      mode: 'chat',
      startedAt: Date.now(),
      eventOffset: 1,
    })

    updatePendingConversation('chat', 'gen-old', 99)
    updatePendingProgress('chat', 'gen-old', 99)

    expect(loadPendingGeneration('chat')).toMatchObject({
      generationId: 'gen-new',
      conversationId: 2,
      eventOffset: 1,
    })
  })

  it('removes expired recovery records on read', () => {
    savePendingGeneration({
      generationId: 'gen-expired',
      conversationId: 5,
      mode: 'agent',
      startedAt: Date.now() - 31 * 60 * 1000,
      eventOffset: 3,
    })

    expect(loadPendingGeneration('agent')).toBeNull()
  })

  it('clears one generation without deleting parallel tasks', () => {
    savePendingGeneration({
      generationId: 'gen-current',
      conversationId: 7,
      mode: 'knowledge',
      startedAt: Date.now() - 1000,
      eventOffset: 2,
    })
    savePendingGeneration({
      generationId: 'gen-parallel',
      conversationId: 9,
      mode: 'knowledge',
      startedAt: Date.now(),
      eventOffset: 1,
    })

    clearPendingGeneration('knowledge', 'gen-old')
    clearPendingGeneration('knowledge', 'gen-current')

    expect(loadPendingGeneration('knowledge', 7)).toBeNull()
    expect(loadPendingGeneration('knowledge', 9)?.generationId).toBe(
      'gen-parallel',
    )
  })

  it('migrates the legacy one-record-per-mode storage', () => {
    sessionStorage.setItem(
      'aws_generation_recovery_v1',
      JSON.stringify({
        chat: {
          generationId: 'gen-legacy',
          conversationId: 31,
          mode: 'chat',
          startedAt: Date.now(),
          eventOffset: 4,
        },
      }),
    )

    expect(loadPendingGeneration('chat', 31)).toMatchObject({
      generationId: 'gen-legacy',
      eventOffset: 4,
    })
    expect(sessionStorage.getItem('aws_generation_recovery_v1')).toBeNull()
  })
})
