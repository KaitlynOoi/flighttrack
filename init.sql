CREATE TABLE IF NOT EXISTS users (
    id                SERIAL PRIMARY KEY,
    telegram_chat_id  BIGINT UNIQUE NOT NULL,
    api_token         TEXT UNIQUE NOT NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS tracked_flights (
    id               SERIAL PRIMARY KEY,
    user_id          INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    from_airport     TEXT NOT NULL,
    to_airport       TEXT NOT NULL,
    depart_date      DATE NOT NULL,
    return_date      DATE,
    threshold_price  NUMERIC NOT NULL,
    buy_by_date      DATE,
    active           BOOLEAN NOT NULL DEFAULT TRUE,
    last_checked_at  TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_tracked_flights_active
    ON tracked_flights (active, last_checked_at);

CREATE TABLE IF NOT EXISTS price_observations (
    id                 SERIAL PRIMARY KEY,
    tracked_flight_id  INTEGER NOT NULL REFERENCES tracked_flights(id) ON DELETE CASCADE,
    price              NUMERIC,
    airline            TEXT,
    status             TEXT NOT NULL DEFAULT 'ok',  -- ok | empty | blocked | error
    observed_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_price_observations_flight
    ON price_observations (tracked_flight_id, observed_at);

CREATE TABLE IF NOT EXISTS alerts_sent (
    id                 SERIAL PRIMARY KEY,
    tracked_flight_id  INTEGER NOT NULL REFERENCES tracked_flights(id) ON DELETE CASCADE,
    price              NUMERIC,
    sent_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);
