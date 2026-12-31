"""SQLite store. Every method is synchronous, so each one is atomic on the event loop."""
import hashlib
import secrets
import sqlite3
import time

import config

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def digest(code):
    return hashlib.sha256(code.strip().upper().encode()).hexdigest()


class DB:
    def __init__(self, file):
        self.db = sqlite3.connect(file)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS vms(name TEXT PRIMARY KEY, owner INTEGER, image TEXT, plan TEXT,
              port INTEGER UNIQUE, status TEXT, expires INTEGER, warned INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS codes(hash TEXT PRIMARY KEY, days INTEGER);
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS events(name TEXT, at INTEGER, text TEXT);""")

    def all(self, owner=None):
        if owner is None:
            return self.db.execute("SELECT * FROM vms").fetchall()
        return self.db.execute("SELECT * FROM vms WHERE owner=?", (owner,)).fetchall()

    def get(self, name, owner=None):
        row = self.db.execute("SELECT * FROM vms WHERE name=?", (name,)).fetchone()
        return row if row and owner in (None, row["owner"]) else None

    def update(self, name, **values):
        sets = ",".join(f"{k}=?" for k in values)  # keys come from this code only
        with self.db:
            self.db.execute(f"UPDATE vms SET {sets} WHERE name=?", (*values.values(), name))

    def delete(self, name):
        with self.db:
            self.db.execute("DELETE FROM vms WHERE name=?", (name,))

    def log(self, name, text):
        with self.db:
            self.db.execute("INSERT INTO events VALUES(?,?,?)", (name, int(time.time()), text))

    def history(self, name):
        return self.db.execute("SELECT * FROM events WHERE name=? ORDER BY rowid DESC LIMIT 15", (name,)).fetchall()

    def used(self):
        rows = self.all()
        return {k: sum(config.PLANS[r["plan"]][i] for r in rows) for i, k in enumerate(("ram", "disk", "cpu"))}

    def left(self, plan):
        used = self.used()
        return max(0, min((config.CAPACITY[k] - used[k]) // config.PLANS[plan][i]
                          for i, k in enumerate(("ram", "disk", "cpu"))))

    def reserve(self, owner, image, plan):
        if len(self.all(owner)) >= config.PER_USER:
            raise ValueError("Instance limit reached.")
        if not self.left(plan):
            raise ValueError("Out of stock for this plan.")
        ports = {r["port"] for r in self.all()}
        port = next(p for p in range(30000, 40000) if p not in ports)
        name = "zn-" + secrets.token_hex(4)
        with self.db:
            self.db.execute("INSERT INTO vms(name,owner,image,plan,port,status,expires) VALUES(?,?,?,?,?,'busy',?)",
                            (name, owner, image, plan, port, int(time.time()) + config.DAYS * 86400))
        return self.get(name)

    def new_codes(self, count, days):
        codes = ["ZNR-" + "-".join("".join(secrets.choice(ALPHABET) for _ in range(4)) for _ in range(3))
                 for _ in range(count)]
        with self.db:
            self.db.executemany("INSERT INTO codes VALUES(?,?)", [(digest(c), days) for c in codes])
        return codes

    def redeem(self, name, owner, code):
        vm = self.get(name, owner)
        row = self.db.execute("SELECT * FROM codes WHERE hash=?", (digest(code),)).fetchone()
        if not vm or not row:
            raise ValueError("Invalid code or instance.")
        expires = max(vm["expires"], int(time.time())) + row["days"] * 86400
        with self.db:
            self.db.execute("DELETE FROM codes WHERE hash=?", (row["hash"],))
            self.db.execute("UPDATE vms SET expires=?, warned=0 WHERE name=?", (expires, name))
        return expires

    def setting(self, key, value=None):
        if value is not None:
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, value))
        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else ""
