"""Deterministic replay tests for the Durable Functions `jira_messenger` Actor."""

from __future__ import annotations

import unittest
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from blueprints.jira_messenger import run_jira_messenger_orchestration


@dataclass
class _FakeTask:
    kind: str
    detail: Any
    cancelled: bool = False

    def cancel(self) -> None:
        self.cancelled = True


class _FakeDurableContext:
    """Minimal deterministic test double for `df.DurableOrchestrationContext`."""

    def __init__(self, user_object_id: str) -> None:
        self._input = {"user_object_id": user_object_id}
        self.current_utc_datetime = datetime(2025, 5, 1, 12, 0, 0, tzinfo=timezone.utc)
        self.created_timers: list[_FakeTask] = []
        self.activity_calls: list[tuple[str, dict[str, Any]]] = []

    def get_input(self) -> dict[str, Any]:
        return self._input

    def create_timer(self, fire_at: datetime) -> _FakeTask:
        t = _FakeTask(kind="timer", detail=fire_at)
        self.created_timers.append(t)
        return t

    def wait_for_external_event(self, name: str) -> _FakeTask:
        return _FakeTask(kind="external_event", detail=name)

    def task_any(self, tasks: list[_FakeTask]) -> tuple[str, list[_FakeTask]]:
        return ("task_any", tasks)

    def call_activity(self, name: str, payload: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
        self.activity_calls.append((name, payload))
        return ("activity", name, payload)


class TestDurableActorOrchestration(unittest.TestCase):
    def test_coalesces_burst_signals_cancels_timers_and_dispatches_activity(self) -> None:
        ctx = _FakeDurableContext("oid-actor-1")
        gen = run_jira_messenger_orchestration(
            ctx,
            consume_window_seconds=10,
            pause_window_seconds=2,
        )

        # Iteration 1: external event arrives after 3s -> timer must be cancelled.
        op1 = next(gen)
        self.assertEqual(op1[0], "task_any")
        event_task_1, timer_task_1 = op1[1]
        ctx.current_utc_datetime += timedelta(seconds=3)
        op2 = gen.send(event_task_1)
        self.assertTrue(timer_task_1.cancelled)

        # Iteration 2: deadline timer fires at +10s -> exits consume loop into pause timer.
        self.assertEqual(op2[0], "task_any")
        _, timer_task_2 = op2[1]
        ctx.current_utc_datetime += timedelta(seconds=7)
        pause_op = gen.send(timer_task_2)
        self.assertEqual(pause_op.kind, "timer")

        # Pause timer completes -> invokes deliver_events_activity with non-secret payload.
        ctx.current_utc_datetime += timedelta(seconds=2)
        activity_op = gen.send(None)
        self.assertEqual(activity_op[0], "activity")
        self.assertEqual(activity_op[1], "deliver_events_activity")
        self.assertEqual(
            activity_op[2],
            {"user_object_id": "oid-actor-1", "signals_coalesced": 1},
        )

        # Activity returns result -> orchestration finishes cleanly.
        with self.assertRaises(StopIteration) as stop:
            gen.send({"user_object_id": "oid-actor-1", "deliveries": {"ITSD-1": ["evt-1"]}})
        self.assertEqual(stop.exception.value["deliveries"], {"ITSD-1": ["evt-1"]})


if __name__ == "__main__":
    unittest.main()
