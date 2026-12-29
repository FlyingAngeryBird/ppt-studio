import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent_timing import AgentTiming, phase_intervals


class AgentTimingTest(unittest.TestCase):
    def test_thinking_clock_remains_active_during_reasoning_stream(self):
        timing = AgentTiming()
        timing.observe({"type":"status", "phase":"step_start"}, 10)
        timing.observe({"type":"thinking"}, 13)
        timing.observe({"type":"thinking"}, 40)
        self.assertEqual(timing.snapshot(43)["thinkingSeconds"], 33)
        self.assertEqual(timing.snapshot(43)["modelResponse"], 3)
        timing.observe({"type":"tool_call", "callId":"first"}, 44)
        self.assertIsNone(timing.snapshot(45)["thinkingSeconds"])

    def test_release_intervals_have_independent_start_and_first_page_marks(self):
        marks = {"agent_started":10, "slide_ready":20, "all_slides_ready":40,
                 "agent_finished":50, "repair_started":52, "repair_finished":55}
        self.assertEqual(phase_intervals(marks, 7, finished=60), {
            "preparation":3, "agent":40, "firstPreview":10, "allPagesPreview":30,
            "afterAllPages":10, "repair":3, "delivery":10,
        })
        self.assertEqual(phase_intervals({"agent_started":10}, 7, live=12), {"preparation":3, "agent":2})

    def test_response_window_closes_once_and_overlapping_tools_share_wall_time(self):
        trace = AgentTiming()
        events = [
            (1, {"type":"status", "phase":"step_start"}),
            (3, {"type":"thinking", "text":"private"}),
            (4, {"type":"text", "text":"private"}),
            (4, {"type":"tool_call", "tool":"wait_agent", "callId":"a"}),
            (5, {"type":"tool_call", "tool":"read", "callId":"b"}),
            (6, {"type":"tool_call", "tool":"wait_agent", "callId":"c"}),
            (6, {"type":"tool_result", "callId":"b", "status":"error", "result":"private"}),
            (7, {"type":"tool_result", "callId":"a"}),
            (9, {"type":"tool_result", "callId":"c"}),
            (9, {"type":"tool_result", "callId":"a", "status":"error"}),
            (9, {"type":"status", "phase":"step_end"}),
            (10, {"type":"status", "phase":"step_start"}),
            (14, {"type":"status", "phase":"step_end"}),
        ]
        for at, event in events:
            trace.observe(event, at)
        self.assertEqual(trace.snapshot(15), {
            "steps":2, "modelResponse":6.0, "toolWall":5.0, "delegationWait":5.0,
            "toolCalls":3, "toolErrors":1, "waitingForDelegate":False, "thinkingSeconds":None,
        })

    def test_live_window_updates_before_tool_result(self):
        trace = AgentTiming()
        trace.observe({"type":"session"}, 0)
        self.assertEqual(trace.snapshot(1), {})
        trace.observe({"type":"status", "phase":"step_start"}, 1)
        self.assertEqual(trace.snapshot(3)["modelResponse"], 2)
        self.assertEqual(trace.snapshot(3)["thinkingSeconds"], 2)
        trace.observe({"type":"tool_call", "tool":"wait_agent", "callId":"a"}, 5)
        snapshot = trace.snapshot(8)
        self.assertEqual((snapshot["modelResponse"], snapshot["delegationWait"]), (4, 3))
        self.assertTrue(snapshot["waitingForDelegate"])
        self.assertFalse(trace.snapshot(8, finished=True)["waitingForDelegate"])

    def test_repair_run_does_not_count_the_preflight_gap(self):
        trace = AgentTiming()
        trace.observe({"type":"status", "phase":"step_start"}, 1)
        trace.end_run(3)
        trace.observe({"type":"status", "phase":"step_start"}, 10)
        trace.observe({"type":"text"}, 11)
        trace.end_run(15)
        self.assertEqual(trace.snapshot(20)["modelResponse"], 3)
