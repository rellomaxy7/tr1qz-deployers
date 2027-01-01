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
              port INTEGER UNIQUE, status TEXT, expires INTEGER, warned INTEGER DEFAULT 0, label TEXT DEFAULT '');
            CREATE TABLE IF NOT EXISTS codes(hash TEXT PRIMARY KEY, days INTEGER);
            CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, state TEXT);
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS events(name TEXT, at INTEGER, text TEXT);
            CREATE TABLE IF NOT EXISTS wallet(user INTEGER PRIMARY KEY, coins INTEGER DEFAULT 0, claimed INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS backups(name TEXT PRIMARY KEY, last INTEGER DEFAULT 0);""")

    def write(self, sql, *args):
        with self.db:
            self.db.execute(sql, args)

    def all(self, owner=None):
        if owner is None:
            return self.db.execute("SELECT * FROM vms").fetchall()
        return self.db.execute("SELECT * FROM vms WHERE owner=?", (owner,)).fetchall()

    def get(self, name):
        return self.db.execute("SELECT * FROM vms WHERE name=?", (name,)).fetchone()

    def update(self, name, **values):
        sets = ",".join(f"{k}=?" for k in values)  # keys come from this code only
        self.write(f"UPDATE vms SET {sets} WHERE name=?", *values.values(), name)

    def delete(self, name):
        self.write("DELETE FROM vms WHERE name=?", name)
        self.write("DELETE FROM backups WHERE name=?", name)

    # settings the owner changes from Discord; .env values are only the defaults
    def setting(self, key, value=None):
        if value is not None:
            self.write("INSERT OR REPLACE INTO settings VALUES(?,?)", key, value)
        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if row:
            return row["value"]
        return {"address": config.PUBLIC_HOST, "prefix": config.PREFIX, "days": str(config.DAYS),
                "per_user": str(config.PER_USER), "access": config.ACCESS_MODE}.get(key, "off")

    def state(self, user, value=None):
        if value is not None:
            self.write("INSERT OR REPLACE INTO users VALUES(?,?)", user, value)
        row = self.db.execute("SELECT state FROM users WHERE id=?", (user,)).fetchone()
        return row["state"] if row else ""

    def log(self, name, text):
        self.write("INSERT INTO events VALUES(?,?,?)", name, int(time.time()), text)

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
        if len(self.all(owner)) >= int(self.setting("per_user")):
            raise ValueError("You have reached your server limit.")
        if not self.left(plan):
            raise ValueError("Out of stock for this plan.")
        ports = {r["port"] for r in self.all()}
        port = next(p for p in range(config.PORT_BASE, config.PORT_BASE + 10000) if p not in ports)
        name = f"{self.setting('prefix')}-{secrets.token_hex(4)}"
        self.write("INSERT INTO vms(name,owner,image,plan,port,status,expires) VALUES(?,?,?,?,?,'busy',?)",
                   name, owner, image, plan, port, int(time.time()) + int(self.setting("days")) * 86400)
        return self.get(name)

    def new_codes(self, count, days):
        codes = ["CD-" + "-".join("".join(secrets.choice(ALPHABET) for _ in range(4)) for _ in range(3))
                 for _ in range(count)]
        for c in codes:
            self.write("INSERT INTO codes VALUES(?,?)", digest(c), days)
        return codes

    def redeem(self, name, owner, code):
        vm = self.get(name)
        row = self.db.execute("SELECT * FROM codes WHERE hash=?", (digest(code),)).fetchone()
        if not vm or vm["owner"] != owner or not row:
            raise ValueError("Invalid code or server name.")
        expires = max(vm["expires"], int(time.time())) + row["days"] * 86400
        self.write("DELETE FROM codes WHERE hash=?", row["hash"])
        self.update(name, expires=expires, warned=0)
        if vm["status"] == "suspended" and self.state(owner) != "banned":
            self.update(name, status="stopped")
        return expires

    # coins
    def coins(self, user):
        row = self.db.execute("SELECT coins FROM wallet WHERE user=?", (user,)).fetchone()
        return row["coins"] if row else 0

    def add_coins(self, user, amount):
        self.write("INSERT INTO wallet(user,coins) VALUES(?,?) "
                   "ON CONFLICT(user) DO UPDATE SET coins=coins+excluded.coins", user, amount)

    def claim(self, user, amount):
        """Once per 24 hours."""
        now = int(time.time())
        row = self.db.execute("SELECT claimed FROM wallet WHERE user=?", (user,)).fetchone()
        if row and now - row["claimed"] < 86400:
            return False
        self.add_coins(user, amount)
        self.write("UPDATE wallet SET claimed=? WHERE user=?", now, user)
        return True

    def renew_with_coins(self, name, owner, cost, days):
        vm = self.get(name)
        if not vm or vm["owner"] != owner or self.coins(owner) < cost:
            return False
        self.write("UPDATE wallet SET coins=coins-? WHERE user=?", cost, owner)
        self.update(name, expires=max(vm["expires"], int(time.time())) + days * 86400, warned=0)
        if vm["status"] == "suspended" and self.state(owner) != "banned":
            self.update(name, status="stopped")
        return True

    # daily backups
    def toggle_backup(self, name):
        if self.db.execute("SELECT 1 FROM backups WHERE name=?", (name,)).fetchone():
            self.write("DELETE FROM backups WHERE name=?", name)
            return False
        self.write("INSERT INTO backups(name) VALUES(?)", name)
        return True

    def backups_due(self, before):
        return [r["name"] for r in self.db.execute("SELECT name FROM backups WHERE last<=?", (before,))]

    def backup_done(self, name):
        self.write("UPDATE backups SET last=? WHERE name=?", int(time.time()), name)
