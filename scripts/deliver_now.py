"""One-shot delivery test: fire a digest right now, ignoring time slots."""
import sys
sys.path.insert(0, ".")

from db import SessionLocal, init_db          # noqa: E402
from models import User                       # noqa: E402
from worker import deliver_digest             # noqa: E402


def main() -> None:
    init_db()
    with SessionLocal() as s:
        user = s.query(User).filter_by(status="ACTIVE").first()
        if not user:
            print("no active user found")
            return
        d, t = deliver_digest(s, user, user.profile)
        print(f"delivered={d} tailored={t} -> telegram {user.telegram_id}")


if __name__ == "__main__":
    main()
