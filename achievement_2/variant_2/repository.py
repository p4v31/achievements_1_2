"""PostgreSQL repository: first outcome per input and append-only request history.

Every request is served through one shared PostgreSQL connection. A lock hands
that connection to one request at a time, so transactions never overlap and the
database never sees more than one client per application process. The guard row
is still locked FOR UPDATE, so independent application processes serialize too.
"""
import os
import threading

import pg8000.dbapi

SCHEMA = """
CREATE TABLE IF NOT EXISTS processing_guard(
    id integer PRIMARY KEY CHECK(id=1)
);
INSERT INTO processing_guard VALUES(1) ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS number_state(
    number bigint PRIMARY KEY CHECK(number>=0),
    accepted boolean NOT NULL
);
CREATE TABLE IF NOT EXISTS request_history(
    request_id uuid PRIMARY KEY,
    number bigint NOT NULL CHECK(number>=0),
    outcome text NOT NULL CHECK(
        outcome IN ('OK','DUPLICATE_NUMBER','PREDECESSOR_OF_PROCESSED')
    ),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE OR REPLACE VIEW processed_numbers AS
    SELECT number FROM number_state WHERE accepted;
"""

CONNECT_TIMEOUT=5
# Longest wait for the shared connection while a burst is being processed.
QUEUE_TIMEOUT=60


class NumberRepository:
    def __init__(self):
        self.lock=threading.Lock();self.conn=None;self.health_lock=threading.Lock()

    def connect(self):
        conn=pg8000.dbapi.connect(
            host=os.getenv('DB_HOST', '127.0.0.1'),
            port=int(os.getenv('DB_PORT', '54329')),
            database=os.getenv('DB_NAME', 'postgres'),
            user=os.getenv('DB_USER', 'student'),
            password=os.getenv('DB_PASSWORD', ''),
            timeout=CONNECT_TIMEOUT,
        )
        cur=conn.cursor()
        cur.execute("SET lock_timeout = '30s'")
        cur.execute("SET statement_timeout = '30s'")
        conn.commit()
        return conn

    def run(self,work):
        """Run one transaction on the shared connection, one caller at a time."""
        if not self.lock.acquire(timeout=QUEUE_TIMEOUT):
            raise TimeoutError('Database queue did not drain in time')
        try:
            if self.conn is None:self.conn=self.connect()
            return work(self.conn)
        except Exception:
            # The failed transaction is rolled back and the shared connection
            # dropped; the next request opens a fresh one.
            self.close()
            raise
        finally:
            self.lock.release()

    def close(self):
        if self.conn is not None:
            try:self.conn.rollback()
            except Exception:pass
            try:self.conn.close()
            except Exception:pass
            self.conn=None

    def initialize(self):
        def work(conn):
            cur=conn.cursor()
            for statement in SCHEMA.split(';'):
                if statement.strip():
                    cur.execute(statement)
            conn.commit()
        self.run(work)

    def health(self):
        # Its own short-lived connection: a burst of queued requests must never
        # delay the readiness probe, or kube-proxy drops the pod from the Service.
        if not self.health_lock.acquire(timeout=CONNECT_TIMEOUT):
            raise TimeoutError('Previous health check did not finish')
        conn=None
        try:
            conn=self.connect()
            cur=conn.cursor()
            cur.execute('SELECT id FROM processing_guard WHERE id=1')
            if cur.fetchone() is None:
                raise RuntimeError('Missing processing guard')
            cur.execute('SELECT number FROM number_state LIMIT 0')
            cur.execute('SELECT request_id FROM request_history LIMIT 0')
            conn.commit()
        finally:
            if conn is not None:
                try:conn.close()
                except Exception:pass
            self.health_lock.release()

    def process(self, number, request_id):
        def work(conn):
            cur=conn.cursor()
            cur.execute('SELECT id FROM processing_guard WHERE id=1 FOR UPDATE')
            if cur.fetchone() is None:
                raise RuntimeError('Missing processing guard')
            cur.execute(
                'SELECT number,accepted FROM number_state WHERE number IN (%s,%s)',
                (number, number + 1),
            )
            state=dict(cur.fetchall())
            if number in state:
                outcome='DUPLICATE_NUMBER';accepted=False
            else:
                accepted=not state.get(number + 1, False)
                outcome='OK' if accepted else 'PREDECESSOR_OF_PROCESSED'
            # One statement records the request and, for a first occurrence,
            # the number's state.
            cur.execute(
                """
                WITH first_request AS (
                    INSERT INTO number_state(number,accepted)
                    SELECT %s,%s
                    WHERE NOT EXISTS(SELECT 1 FROM number_state WHERE number=%s)
                )
                INSERT INTO request_history(request_id,number,outcome)
                VALUES(%s,%s,%s)
                """,
                (number, accepted, number, request_id, number, outcome),
            )
            conn.commit()
            return outcome
        return self.run(work)


repository = NumberRepository()
