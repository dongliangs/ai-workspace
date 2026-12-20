"""One record per producer, independent of SSE subscribers and reconnects."""
from services import evaluation_store
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from time import perf_counter


@dataclass
class RunMetrics:
    mode: str
    started: float = field(default_factory=perf_counter)
    first_call: float | None = None
    model_first_ms: float | None = None
    first_text_ms: float | None = None
    text_frames: int = 0
    kb_id: int | None = None
    retrieval_start: float | None = None
    retrieval_ms: float | None = None
    tool_start: float | None = None
    tool_ms: float = 0
    retries: int = 0
    violations: int = 0
    limit_hit: bool = False
    usages: list[tuple[int, int] | None] = field(default_factory=list)

    def start_call(self, attempt: int):
        if self.first_call is None:
            self.first_call = perf_counter()
        self.retries += int(attempt > 0)
        self.usages.append(None)

    def first_output(self):
        if self.model_first_ms is None and self.first_call is not None:
            self.model_first_ms = round((perf_counter() - self.first_call) * 1000, 2)

    def observe_usage(self, chunk):
        # Responses carries cumulative usage on completion. Chat has a final usage-only chunk.
        usage = getattr(getattr(chunk, "response", chunk), "usage", None)
        if not usage or not self.usages:
            return
        inp = getattr(usage, "input_tokens", getattr(usage, "prompt_tokens", None))
        out = getattr(usage, "output_tokens", getattr(usage, "completion_tokens", None))
        if isinstance(inp, int) and isinstance(out, int) and min(inp, out) >= 0:
            self.usages[-1] = (inp, out)

    def event(self, payload):
        kind = payload.get("type")
        now = perf_counter()
        if kind in ("delta", "text") and payload.get("content"):
            self.text_frames += 1
            if self.first_text_ms is None and str(payload["content"]).strip():
                self.first_text_ms = round((now - self.started) * 1000, 2)
        elif kind == "retrieval_start":
            self.kb_id = payload.get("kb_id")
            self.retrieval_start = now
        elif kind == "retrieval_result" and self.retrieval_start is not None:
            self.retrieval_ms = round((now - self.retrieval_start) * 1000, 2)
        elif kind == "tool_start":
            self.tool_start = now
        elif kind == "tool_result" and self.tool_start is not None:
            self.tool_ms += (now - self.tool_start) * 1000
            self.tool_start = None

    async def finish(self, handle):
        usage = [item for item in self.usages if item is not None]
        await evaluation_store.append(handle.user_id, "run", handle.generation_id, datetime.now(timezone.utc), {
            "conversation_id": handle.conversation_id, "message_id": handle.message_id,
            "mode": self.mode, "status": handle.status,
            "duration_ms": round((perf_counter() - self.started) * 1000, 2),
            "first_text_ms": self.first_text_ms, "text_frames": self.text_frames,
            "model_first_ms": self.model_first_ms, "retrieval_ms": self.retrieval_ms,
            "tools": [{"name": result["tool"], "ok": result["status"] == "success"}
                      for result in handle.tool_results],
            "tool_ms": round(self.tool_ms, 2), "retries": self.retries,
            "limit_hit": self.limit_hit, "violations": self.violations,
            "chunks": [f"{s['document_id']}:{s['chunk_index']}" for s in handle.sources
                       if "document_id" in s and "chunk_index" in s],
            "calls": len(self.usages), "reported_calls": len(usage),
            "input_tokens": sum(pair[0] for pair in usage) if usage else None,
            "output_tokens": sum(pair[1] for pair in usage) if usage else None,
            "kb_id": self.kb_id,
        })


current_metrics: ContextVar[RunMetrics | None] = ContextVar("run_metrics", default=None)
