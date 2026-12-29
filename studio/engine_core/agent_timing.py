"""Measure headless model response and tool windows without retaining tool data."""
import math
import threading


def phase_intervals(marks, started, *, finished=None, live=None):
    agent_start = marks.get("agent_started")
    agent_end = marks.get("agent_finished")
    all_pages = marks.get("all_slides_ready")
    intervals = {
        "preparation": (started, agent_start or finished or live),
        "agent": (agent_start, agent_end or live),
        "firstDraftPage": (agent_start, marks.get("draft_received")),
        "firstPreview": (agent_start, marks.get("slide_ready")),
        "allPagesPreview": (agent_start, all_pages),
        "afterAllPages": (all_pages, agent_end or live),
        "repair": (marks.get("repair_started"), marks.get("repair_finished") or live),
        "anchorAuthoring": (agent_start, marks.get("anchors_ready")),
        "parallelAuthoring": (marks.get("parallel_started"), marks.get("parallel_finished") or live),
        "compiledRender": (marks.get("compiled_render_started"), marks.get("compiled_render_finished") or live),
        "compiledReview": (marks.get("compiled_review_started"), marks.get("compiled_review_finished") or live),
        "delivery": (agent_end, finished or live),
    }
    return {name:round(end - start, 3) for name, (start, end) in intervals.items()
            if all(type(value) in (int, float) and math.isfinite(value) for value in (start, end)) and end >= start}


class AgentTiming:
    def __init__(self):
        self.lock = threading.Lock()
        self.steps = 0
        self.model_started = None
        self.thinking_started = None
        self.model_seconds = 0.0
        self.calls = {}
        self.tool_calls = self.tool_errors = 0
        self.tools_started = self.wait_started = None
        self.tool_seconds = self.wait_seconds = 0.0
        self.waits = 0

    def observe(self, event, at):
        kind = event.get("type")
        phase = event.get("phase") if kind == "status" else None
        if kind not in {"text", "thinking", "tool_call", "tool_result"} and phase not in {"step_start", "step_end"}:
            return
        with self.lock:
            if phase == "step_start":
                self.steps += 1
                self.model_started = self.thinking_started = at
                return
            if phase == "step_end" or kind in {"text", "tool_call"}:
                self.thinking_started = None
            elif kind == "thinking" and self.thinking_started is None:
                self.thinking_started = at
            if phase == "step_end" or kind in {"text", "thinking", "tool_call"}:
                if self.model_started is not None:
                    self.model_seconds += at - self.model_started
                    self.model_started = None
            call = event.get("callId")
            if not isinstance(call, str) or not call:
                return
            if kind == "tool_call" and call not in self.calls:
                waiting = event.get("tool") == "wait_agent"
                self.calls[call] = waiting
                self.tool_calls += 1
                if self.tools_started is None:
                    self.tools_started = at
                if waiting:
                    self.waits += 1
                    if self.wait_started is None:
                        self.wait_started = at
            elif kind == "tool_result" and call in self.calls:
                waiting = self.calls.pop(call)
                self.tool_errors += event.get("status") == "error"
                if not self.calls:
                    self.tool_seconds += at - self.tools_started
                    self.tools_started = None
                if waiting:
                    self.waits -= 1
                    if not self.waits:
                        self.wait_seconds += at - self.wait_started
                        self.wait_started = None

    def snapshot(self, at, *, finished=False):
        with self.lock:
            if not self.steps and not self.tool_calls:
                return {}

            def seconds(accumulated, start):
                return round(accumulated + (max(0, at - start) if start is not None else 0), 3)

            return {
                "steps": self.steps,
                "modelResponse": seconds(self.model_seconds, self.model_started),
                "toolWall": seconds(self.tool_seconds, self.tools_started),
                "delegationWait": seconds(self.wait_seconds, self.wait_started),
                "toolCalls": self.tool_calls,
                "toolErrors": self.tool_errors,
                "waitingForDelegate": bool(self.waits) and not finished,
                "thinkingSeconds": seconds(0, self.thinking_started)
                    if not finished and self.thinking_started is not None else None,
            }

    def end_run(self, at):
        """Close open windows before a later headless process reuses these counters."""
        with self.lock:
            if self.model_started is not None:
                self.model_seconds += at - self.model_started
            if self.tools_started is not None:
                self.tool_seconds += at - self.tools_started
            if self.wait_started is not None:
                self.wait_seconds += at - self.wait_started
            self.model_started = self.thinking_started = self.tools_started = self.wait_started = None
            self.calls.clear()
            self.waits = 0
