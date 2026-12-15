"""Operator tooling for the payment outbox. Usage (from backend/):

  python -m scripts.outbox_admin status            counts by status
  python -m scripts.outbox_admin dead              list dead events with last error
  python -m scripts.outbox_admin replay <webhook_event_id>
  python -m scripts.outbox_admin dispatch          publish due events to Celery now
"""

import sys
from uuid import UUID

from sqlalchemy import func, select

from app.db.session import get_session_factory, new_session
from app.models import OutboxEvent, WebhookEvent
from app.services.outbox import dispatch_pending, replay_webhook_event


def main() -> int:
    command = sys.argv[1] if len(sys.argv) > 1 else "status"
    with new_session() as session:
        if command == "status":
            for status, count in session.execute(select(OutboxEvent.status, func.count())
                                                 .group_by(OutboxEvent.status)):
                print(f"outbox {status}: {count}")
            for status, count in session.execute(select(WebhookEvent.status, func.count())
                                                 .group_by(WebhookEvent.status)):
                print(f"webhook {status}: {count}")
        elif command == "dead":
            for event in session.scalars(select(OutboxEvent).where(OutboxEvent.status == "dead")
                                         .order_by(OutboxEvent.created_at)):
                print(f"{event.id} topic={event.topic} aggregate={event.aggregate_id} "
                      f"attempts={event.attempts} error={event.last_error}")
        elif command == "replay":
            outbox = replay_webhook_event(session, UUID(sys.argv[2]))
            session.commit()
            print(f"queued outbox {outbox.id} for webhook event {sys.argv[2]}")
        elif command == "dispatch":
            from app.tasks import celery_publisher
            print(dispatch_pending(get_session_factory(), celery_publisher))
        else:
            print(__doc__)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
