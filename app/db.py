"""Thin data-access layer. Traffic here is tiny (a handful of friends,
one scrape every few hours per flight) so a fresh connection per call is
simpler and safer than managing a pool across three separate processes."""

from contextlib import contextmanager
from datetime import date

import psycopg
from psycopg.rows import dict_row

from . import config


@contextmanager
def get_conn():
    conn = psycopg.connect(config.DATABASE_URL, row_factory=dict_row)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---- users ----------------------------------------------------------------

def get_or_create_user(telegram_chat_id: int, token_factory) -> dict:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, api_token FROM users WHERE telegram_chat_id = %s",
            (telegram_chat_id,),
        )
        row = cur.fetchone()
        if row:
            return row
        token = token_factory()
        cur.execute(
            """INSERT INTO users (telegram_chat_id, api_token)
               VALUES (%s, %s) RETURNING id, api_token""",
            (telegram_chat_id, token),
        )
        return cur.fetchone()


def get_user_by_token(token: str) -> dict | None:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, telegram_chat_id FROM users WHERE api_token = %s", (token,))
        return cur.fetchone()


# ---- tracked flights --------------------------------------------------------

def add_tracked_flight(
    user_id: int,
    from_airport: str,
    to_airport: str,
    depart_date: date,
    return_date: date | None,
    threshold_price: float,
    buy_by_date: date | None = None,
) -> int:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO tracked_flights
                   (user_id, from_airport, to_airport, depart_date, return_date, threshold_price, buy_by_date)
               VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (user_id, from_airport, to_airport, depart_date, return_date, threshold_price, buy_by_date),
        )
        return cur.fetchone()["id"]


def list_tracked_flights(user_id: int) -> list[dict]:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT id, from_airport, to_airport, depart_date, return_date,
                      threshold_price, buy_by_date, active, last_checked_at
               FROM tracked_flights
               WHERE user_id = %s
               ORDER BY created_at DESC""",
            (user_id,),
        )
        return cur.fetchall()


def stop_tracking(user_id: int, flight_id: int) -> bool:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE tracked_flights SET active = FALSE
               WHERE id = %s AND user_id = %s""",
            (flight_id, user_id),
        )
        return cur.rowcount > 0


def due_flights(interval_minutes: int) -> list[dict]:
    """Active flights never checked, or last checked more than the interval ago.
    Excludes flights past their buy-by deadline - expire_flights() retires those."""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT tf.id, tf.from_airport, tf.to_airport, tf.depart_date,
                      tf.return_date, tf.threshold_price, u.telegram_chat_id
               FROM tracked_flights tf
               JOIN users u ON u.id = tf.user_id
               WHERE tf.active = TRUE
                 AND (tf.buy_by_date IS NULL OR tf.buy_by_date >= CURRENT_DATE)
                 AND (tf.last_checked_at IS NULL
                      OR tf.last_checked_at < now() - (%s || ' minutes')::interval)""",
            (interval_minutes,),
        )
        return cur.fetchall()


def expire_flights() -> list[dict]:
    """Deactivate active flights whose buy-by deadline has passed; returns the
    ones just stopped so the caller can notify their owner."""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE tracked_flights tf SET active = FALSE
               FROM users u
               WHERE tf.user_id = u.id
                 AND tf.active = TRUE
                 AND tf.buy_by_date IS NOT NULL
                 AND tf.buy_by_date < CURRENT_DATE
               RETURNING tf.id, tf.from_airport, tf.to_airport, tf.depart_date, u.telegram_chat_id"""
        )
        return cur.fetchall()


def mark_checked(tracked_flight_id: int) -> None:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE tracked_flights SET last_checked_at = now() WHERE id = %s",
            (tracked_flight_id,),
        )


# ---- observations & alerts -------------------------------------------------

def record_observation(tracked_flight_id: int, price: float | None, airline: str | None, status: str) -> None:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO price_observations (tracked_flight_id, price, airline, status)
               VALUES (%s, %s, %s, %s)""",
            (tracked_flight_id, price, airline, status),
        )


def price_history(tracked_flight_id: int, limit: int = 200) -> list[dict]:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT price, airline, status, observed_at
               FROM price_observations
               WHERE tracked_flight_id = %s AND status = 'ok'
               ORDER BY observed_at DESC LIMIT %s""",
            (tracked_flight_id, limit),
        )
        return cur.fetchall()


def should_alert(tracked_flight_id: int, cooldown_hours: int) -> bool:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT 1 FROM alerts_sent
               WHERE tracked_flight_id = %s
                 AND sent_at > now() - (%s || ' hours')::interval""",
            (tracked_flight_id, cooldown_hours),
        )
        return cur.fetchone() is None


def record_alert(tracked_flight_id: int, price: float) -> None:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO alerts_sent (tracked_flight_id, price) VALUES (%s, %s)",
            (tracked_flight_id, price),
        )
