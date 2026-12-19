"""PostgreSQL repository: first outcome per input and append-only request history.

Requests run on a small pool of connections, several at a time, and the application
locks nothing. A number that is already recorded is only read about. A new number
is checked and recorded by one statement: with two requests for the same number the
primary key lets the first insert through and skips the other, which reads no
outcome and is answered as a duplicate.
"""
import os
import queue
import threading

import pg8000.dbapi

SCHEMA = """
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
# Longest wait for a free connection of the pool while a burst is being processed.
QUEUE_TIMEOUT=60
# Requests processed at the same time; every thread holds one connection.
POOL_SIZE=max(1,int(os.getenv('DB_POOL_SIZE','4')))


class NumberRepository:
    def __init__(self):
        # Idle connections; requests wait for one in the order they arrived.
        self.free=queue.Queue();self.created=0;self.create_lock=threading.Lock()
        self.health_lock=threading.Lock()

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

    def acquire(self):
        """An idle connection, a new one, or a wait for the next one released."""
        try:return self.free.get_nowait()
        except queue.Empty:pass
        # Connections are opened one at a time and never more than POOL_SIZE.
        if not self.create_lock.acquire(timeout=QUEUE_TIMEOUT):
            raise TimeoutError('Database pool is busy')
        try:
            if self.created<POOL_SIZE:
                self.created+=1
                try:return self.connect()
                except Exception:
                    self.created-=1
                    raise
        finally:
            self.create_lock.release()
        try:return self.free.get(timeout=QUEUE_TIMEOUT)
        except queue.Empty:raise TimeoutError('No free database connection in time')

    def discard(self,conn):
        with self.create_lock:self.created-=1
        try:conn.rollback()
        except Exception:pass
        try:conn.close()
        except Exception:pass

    def drain(self):
        """Drop the idle connections; the one that just broke was idle too."""
        while True:
            try:conn=self.free.get_nowait()
            except queue.Empty:break
            self.discard(conn)

    def run(self,work):
        """Run one transaction on a connection of the pool."""
        for attempt in (1,2):
            conn=self.acquire();keep=False
            try:
                result=work(conn);keep=True
                return result
            except Exception as exc:
                if attempt>1 or not isinstance(exc,(pg8000.dbapi.InterfaceError,OSError)):raise
                # The connection broke, most likely together with the other idle
                # ones (a database restart): drop them and try once more on a new one.
                self.drain()
            finally:
                # The failed transaction is rolled back and its connection
                # dropped; the next request opens a fresh one.
                if keep:self.free.put(conn)
                else:self.discard(conn)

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
            cur.execute('SELECT number FROM number_state LIMIT 0')
            cur.execute('SELECT request_id FROM request_history LIMIT 0')
            conn.commit()
        finally:
            if conn is not None:
                try:conn.close()
                except Exception:pass
            self.health_lock.release()

    def process(self, number, request_id):
        # A recorded number is only read about: nothing is written to number_state
        # for it and no write lock is taken on the table. A new number is checked
        # and recorded by one statement, so no other request can come in between
        # the two. With the same new number arriving twice, the primary key lets
        # the first insert through and skips the other, which then has no row to
        # read its outcome from.
        def work(conn):
            cur=conn.cursor()
            cur.execute('SELECT 1 FROM number_state WHERE number=%s',(number,))
            if cur.fetchone() is not None:
                cur.execute(
                    "INSERT INTO request_history(request_id,number,outcome) VALUES(%s,%s,'DUPLICATE_NUMBER')",
                    (request_id,number),
                )
                conn.commit()
                return 'DUPLICATE_NUMBER'
            cur.execute(
                """
                WITH first_request AS (
                    INSERT INTO number_state(number,accepted)
                    VALUES(%s,NOT EXISTS(SELECT 1 FROM number_state WHERE number=%s AND accepted))
                    ON CONFLICT(number) DO NOTHING
                    RETURNING accepted
                )
                INSERT INTO request_history(request_id,number,outcome)
                SELECT %s,%s,COALESCE(
                    (SELECT CASE WHEN accepted THEN 'OK' ELSE 'PREDECESSOR_OF_PROCESSED' END
                     FROM first_request),
                    'DUPLICATE_NUMBER')
                RETURNING outcome
                """,
                (number, number + 1, request_id, number),
            )
            outcome=cur.fetchone()[0]
            conn.commit()
            return outcome
        return self.run(work)


repository = NumberRepository()
