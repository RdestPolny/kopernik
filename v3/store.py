"""Small transactional store. Firestore writes are buffered until all reads finish."""

import json, os, sqlite3, time
from contextlib import closing
from datetime import datetime, timezone

project = os.getenv("KOPERNIK_FIRESTORE")
dsn = os.getenv("DATABASE_URL")
db = os.getenv("DB_PATH", "kopernik.sqlite")
collection = "kopernik_v3_preview"
if project:
    from google.cloud import firestore

    client = firestore.Client(project=project)
    docs = client.collection(collection)


class Records:
    def __init__(self, read):
        self.now = int(time.time())
        self.read = read
        self.writes = {}

    def get(self, key):
        row = self.writes[key] if key in self.writes else self.read(key)
        if row and row["expires"] > self.now:
            return row["value"]

    def set(self, key, value, seconds):
        self.writes[key] = dict(value=value, expires=self.now + seconds)

    def delete(self, key):
        self.writes[key] = None


def atomic(fn):
    if project:

        @firestore.transactional
        def apply(transaction):
            def read(key):
                return docs.document(key).get(transaction=transaction).to_dict()

            records = Records(read)
            result = fn(records)
            for key, row in records.writes.items():
                ref = docs.document(key)
                if row:
                    row["deleteAt"] = datetime.fromtimestamp(
                        row["expires"], timezone.utc
                    )
                    transaction.set(ref, row)
                else:
                    transaction.delete(ref)
            return result

        return apply(client.transaction())
    if dsn:
        import psycopg

        conn = psycopg.connect(dsn, connect_timeout=5)
    else:
        conn = sqlite3.connect(db, timeout=5)
    with closing(conn) as c:

        def execute(sql, *args):
            return c.execute(sql.replace("?", "%s") if dsn else sql, args)

        execute("SELECT pg_advisory_xact_lock(32715656)" if dsn else "BEGIN IMMEDIATE")
        execute(
            "CREATE TABLE IF NOT EXISTS v3_records(id TEXT PRIMARY KEY, payload TEXT, expires BIGINT)"
        )

        def read(key):
            row = execute(
                "SELECT payload,expires FROM v3_records WHERE id=?", key
            ).fetchone()
            if row:
                return dict(value=json.loads(row[0]), expires=row[1])

        records = Records(read)
        result = fn(records)
        execute("DELETE FROM v3_records WHERE expires<=?", records.now)
        for key, row in records.writes.items():
            if row:
                execute(
                    "INSERT INTO v3_records VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,expires=excluded.expires",
                    key,
                    json.dumps(row["value"]),
                    row["expires"],
                )
            else:
                execute("DELETE FROM v3_records WHERE id=?", key)
        c.commit()
        return result
