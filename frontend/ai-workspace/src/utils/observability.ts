import type { App, ComponentPublicInstance } from 'vue'
import type { Router } from 'vue-router'

export type TelemetryLevel = 'info' | 'warn' | 'error'

export interface TelemetryEventPayload {
  event_id: string
  event: string
  level: TelemetryLevel
  occurred_at: string
  release: string
  route: string
  session_id: string
  user_id_hash: string | null
  trace_id: string | null
  properties: Record<string, unknown>
}

const BASE_URL =
  (import.meta.env.VITE_APP_API_BASE_URL as string | undefined) ?? 'http://127.0.0.1:8000'
const API_PREFIX = (import.meta.env.VITE_GLOB_API_URL as string | undefined) ?? '/api'
const EVENT_URL = `${BASE_URL}${API_PREFIX}/telemetry/events`
const RELEASE = (import.meta.env.VITE_APP_RELEASE as string | undefined) ?? 'dev'
const SESSION_KEY = 'aws_observability_session'
const ERROR_DEDUPE_MS = 1500
const MAX_EVENTS_PER_MINUTE = 300
const SENSITIVE_KEYS = new Set([
  'password',
  'confirm_password',
  'token',
  'access_token',
  'authorization',
  'cookie',
  'secret',
  'prompt',
  'content',
  'email',
  'filename',
])

let eventCount = 0
let eventWindowStartedAt = Date.now()
let installed = false
const recentErrors = new Map<string, number>()

function randomId(prefix: string): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2)}`
}

function hashString(value: string): string {
  let hash = 2166136261
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index)
    hash = Math.imul(hash, 16777619)
  }
  return (hash >>> 0).toString(36)
}

function sessionId(): string {
  try {
    const existing = sessionStorage.getItem(SESSION_KEY)
    if (existing) return existing
    const value = randomId('session')
    sessionStorage.setItem(SESSION_KEY, value)
    return value
  } catch {
    return randomId('session')
  }
}

function currentUserIdHash(): string | null {
  try {
    const raw = localStorage.getItem('auth_user')
    if (!raw) return null
    const user = JSON.parse(raw) as { id?: number; email?: string }
    if (typeof user.id === 'number') return hashString(String(user.id))
    // 兼容没有 id 的历史用户缓存，但绝不把邮箱原文上报。
    return user.email ? hashString(user.email) : null
  } catch {
    return null
  }
}

function sanitizeValue(value: unknown, depth = 0): unknown {
  if (depth > 3) return '[truncated]'
  if (value == null || typeof value === 'number' || typeof value === 'boolean') return value
  if (typeof value === 'string') return value.length > 500 ? `${value.slice(0, 500)}...` : value
  if (Array.isArray(value)) return value.slice(0, 30).map((item) => sanitizeValue(item, depth + 1))
  if (typeof value === 'object') {
    const output: Record<string, unknown> = {}
    for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
      if (SENSITIVE_KEYS.has(key.toLowerCase())) continue
      output[key] = sanitizeValue(item, depth + 1)
    }
    return output
  }
  return String(value)
}

export function sanitizeTelemetryProperties(
  properties: Record<string, unknown> = {},
): Record<string, unknown> {
  return sanitizeValue(properties) as Record<string, unknown>
}

function underRateLimit(): boolean {
  const now = Date.now()
  if (now - eventWindowStartedAt >= 60_000) {
    eventWindowStartedAt = now
    eventCount = 0
  }
  eventCount += 1
  return eventCount <= MAX_EVENTS_PER_MINUTE
}

function send(payload: TelemetryEventPayload) {
  if (typeof window === 'undefined' || !underRateLimit()) return
  const body = JSON.stringify(payload)

  try {
    if (typeof navigator.sendBeacon === 'function') {
      const sent = navigator.sendBeacon(
        EVENT_URL,
        new Blob([body], { type: 'application/json' }),
      )
      if (sent) return
    }
  } catch {
    // sendBeacon 不可用时降级为 keepalive fetch。
  }

  void fetch(EVENT_URL, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body,
    keepalive: true,
  }).catch(() => {
    // 观测失败不能反向影响业务。
  })
}

export function trackEvent(
  event: string,
  properties: Record<string, unknown> = {},
  options: {
    level?: TelemetryLevel
    traceId?: string | null
  } = {},
) {
  if (typeof window === 'undefined') return
  send({
    event_id: randomId('event'),
    event,
    level: options.level ?? 'info',
    occurred_at: new Date().toISOString(),
    release: RELEASE,
    route: window.location.pathname,
    session_id: sessionId(),
    user_id_hash: currentUserIdHash(),
    trace_id: options.traceId ?? null,
    properties: sanitizeTelemetryProperties(properties),
  })
}

function normalizeError(error: unknown): { name: string; message: string; stack: string | null } {
  if (error instanceof Error) {
    return {
      name: error.name,
      message: error.message.slice(0, 1000),
      stack: error.stack?.slice(0, 8000) ?? null,
    }
  }
  return {
    name: typeof error,
    message: String(error).slice(0, 1000),
    stack: null,
  }
}

export function trackError(error: unknown, context: Record<string, unknown> = {}) {
  const normalized = normalizeError(error)
  const fingerprint = `${context.source ?? 'unknown'}:${normalized.name}:${normalized.message}`
  const now = Date.now()
  const previous = recentErrors.get(fingerprint) ?? 0
  if (now - previous < ERROR_DEDUPE_MS) return
  recentErrors.set(fingerprint, now)
  if (recentErrors.size > 100) {
    for (const [key, timestamp] of recentErrors) {
      if (now - timestamp > 60_000) recentErrors.delete(key)
    }
  }

  trackEvent(
    'frontend_error',
    {
      ...context,
      error_name: normalized.name,
      error_message: normalized.message,
      error_stack: normalized.stack,
    },
    { level: 'error' },
  )
}

function componentName(instance: ComponentPublicInstance | null): string | null {
  return instance?.$options.name ?? null
}

export function installObservability(app: App, router: Router) {
  if (installed) return
  installed = true

  app.config.errorHandler = (error, instance, info) => {
    trackError(error, {
      source: 'vue',
      component: componentName(instance),
      info,
    })
    if (import.meta.env.DEV) console.error('[vue error]', error, info)
  }

  window.addEventListener('error', (event) => {
    trackError(event.error ?? event.message, {
      source: 'window',
      filename: event.filename || null,
      line: event.lineno || null,
      column: event.colno || null,
    })
  })

  window.addEventListener('unhandledrejection', (event) => {
    trackError(event.reason, { source: 'unhandledrejection' })
  })

  router.onError((error, to) => {
    trackError(error, {
      source: 'router',
      target_route: to.fullPath,
    })
  })

  router.afterEach((to, from, failure) => {
    trackEvent('page_view', {
      path: to.path,
      route_name: String(to.name ?? ''),
      from_path: from.path,
      navigation_failed: Boolean(failure),
    })
  })
}
