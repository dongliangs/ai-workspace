// sendBeacon cannot attach the Bearer header required for per-account records.
export function sendTelemetry(url: string, payload: object) {
  try {
    const token = localStorage.getItem('aws_auth_state')
    if (!token) return
    void fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify(payload),
      keepalive: true,
    }).catch(() => undefined)
  } catch {
    // Storage and network failures must not interrupt the conversation.
  }
}
