"""Collect safe, ordered execution events for one run."""
from datetime import datetime, timezone


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class EventPublisher:
    def __init__(self, session_id: str, run_id: str):
        self.session_id = session_id
        self.run_id = run_id
        self.events = []
        self.subscribers = []

    def subscribe(self, subscriber) -> None:
        self.subscribers.append(subscriber)

    def publish(self, event_type: str, **payload) -> None:
        event = {
            "session_id": self.session_id, "run_id": self.run_id,
            "sequence": len(self.events) + 1, "occurred_at": utc_now(),
            "type": event_type, "payload": payload,
        }
        self.events.append(event)
        for subscriber in self.subscribers:
            subscriber(event)
