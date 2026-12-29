import asyncio
import hashlib
import hmac
import secrets
import time
from contextlib import asynccontextmanager

import aiosqlite

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS instances(
  name TEXT PRIMARY KEY, owner INTEGER NOT NULL, host TEXT NOT NULL DEFAULT 'local',
  image TEXT NOT NULL, plan TEXT NOT NULL, ram INTEGER, disk INTEGER, cpu INTEGER,
  port INTEGER NOT NULL, status TEXT NOT NULL, fingerprint TEXT,
  created INTEGER NOT NULL, expires INTEGER NOT NULL, warned INTEGER NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS live_port ON instances(port) WHERE status != 'deleted';
CREATE INDEX IF NOT EXISTS by_owner ON instances(owner);
CREATE TABLE IF NOT EXISTS codes(
  hash TEXT PRIMARY KEY, days INTEGER NOT NULL, user INTEGER, used_by INTEGER, used_at INTEGER);
CREATE TABLE IF NOT EXISTS audit(at INTEGER, actor INTEGER, action TEXT, target TEXT);
"""
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def code_hash(code):
    return hmac.new(config.CODE_PEPPER.encode(), code.strip().upper().encode(), hashlib.sha256).hexdigest()


class Database:
    def __init__(self, path):
        self.path = path
        self.lock = asyncio.Lock()

    async def open(self):
        self.db = await aiosqlite.connect(self.path, isolation_level=None)
        self.db.row_factory = aiosqlite.Row
        await self.db.execute("PRAGMA journal_mode=WAL")
        await self.db.executescript(SCHEMA)

    async def close(self):
        await self.db.close()

    @asynccontextmanager
    async def tx(self):
        async with self.lock:
            await self.db.execute("BEGIN IMMEDIATE")
            try:
                yield self.db
            except BaseException:
                await self.db.execute("ROLLBACK")
                raise
            await self.db.execute("COMMIT")

    async def rows(self, sql, *args):
        async with self.lock:
            return await (await self.db.execute(sql, args)).fetchall()

    async def log(self, actor, action, target):
        async with self.tx() as db:
            await db.execute("INSERT INTO audit VALUES(?,?,?,?)", (int(time.time()), actor, action, target))

    async def get(self, owner, name):
        """Ownership check: returns nothing for another customer's instance."""
        r = await self.rows("SELECT * FROM instances WHERE owner=? AND name=? AND status!='deleted'", owner, name)
        return r[0] if r else None

    async def mine(self, owner):
        return await self.rows("SELECT * FROM instances WHERE owner=? AND status!='deleted'", owner)

    async def usage(self):
        r = await self.rows("SELECT COALESCE(SUM(ram),0) ram, COALESCE(SUM(disk),0) disk,"
                            " COALESCE(SUM(cpu),0) cpu FROM instances WHERE status!='deleted'")
        return dict(r[0])

    async def set_status(self, name, status):
        async with self.tx() as db:
            await db.execute("UPDATE instances SET status=? WHERE name=?", (status, name))

    async def reserve(self, owner, image, plan):
        """Check quota and capacity, then take a port, all in one transaction."""
        ram, disk, cpu = config.PLANS[plan]
        now = int(time.time())
        async with self.tx() as db:
            live = await (await db.execute("SELECT * FROM instances WHERE status!='deleted'")).fetchall()
            if sum(r["owner"] == owner for r in live) >= config.MAX_PER_CUSTOMER:
                raise ValueError("You have reached your instance limit.")
            for key, want in (("ram", ram), ("disk", disk), ("cpu", cpu)):
                if sum(r[key] for r in live) + want > config.CAPACITY[key]:
                    raise ValueError("Not enough capacity for this plan.")
            used = {r["port"] for r in live}
            port = next((p for p in range(config.PORT_START, config.PORT_END + 1) if p not in used), None)
            if port is None:
                raise ValueError("No SSH ports are free.")
            name = "zn-" + secrets.token_hex(4)
            await db.execute(
                "INSERT INTO instances(name,owner,image,plan,ram,disk,cpu,port,status,created,expires)"
                " VALUES(?,?,?,?,?,?,?,?,'deploying',?,?)",
                (name, owner, image, plan, ram, disk, cpu, port, now, now + config.DURATION_DAYS * 86400))
        return name, port

    async def generate_codes(self, count, days, user=None):
        codes = ["ZNR-" + "-".join("".join(secrets.choice(ALPHABET) for _ in range(4)) for _ in range(3))
                 for _ in range(count)]
        async with self.tx() as db:
            await db.executemany("INSERT INTO codes(hash,days,user) VALUES(?,?,?)",
                                 [(code_hash(c), days, user) for c in codes])
        return codes

    async def redeem(self, owner, name, code):
        now = int(time.time())
        async with self.tx() as db:
            inst = await (await db.execute(
                "SELECT * FROM instances WHERE owner=? AND name=? AND status IN ('running','stopped','suspended')",
                (owner, name))).fetchone()
            row = await (await db.execute(
                "SELECT * FROM codes WHERE hash=? AND used_by IS NULL", (code_hash(code),))).fetchone()
            if not inst or not row or row["user"] not in (None, owner):
                raise ValueError("That code is not valid for this instance.")
            expires = max(inst["expires"], now) + row["days"] * 86400
            status = "stopped" if inst["status"] == "suspended" else inst["status"]
            await db.execute("UPDATE codes SET used_by=?, used_at=? WHERE hash=?", (owner, now, row["hash"]))
            await db.execute("UPDATE instances SET expires=?, status=?, warned=0 WHERE name=?",
                             (expires, status, name))
        return expires
