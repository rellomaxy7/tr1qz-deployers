import asyncio
import tempfile
import time
import unittest

import agent
import config
from database import Database


class Core(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.db = Database(self.dir.name + "/t.db")
        await self.db.open()
        config.CAPACITY.update(ram=2048, disk=20, cpu=2)
        config.MAX_PER_CUSTOMER = 1

    async def asyncTearDown(self):
        await self.db.close()
        self.dir.cleanup()

    async def test_ownership_and_limits(self):
        name, _ = await self.db.reserve(1, "debian/12", "small")
        self.assertIsNone(await self.db.get(2, name))
        with self.assertRaises(ValueError):
            await self.db.reserve(1, "debian/12", "nano")
        with self.assertRaises(ValueError):
            await self.db.reserve(2, "debian/12", "medium")

    async def test_concurrent_reservations(self):
        results = await asyncio.gather(*(self.db.reserve(i, "debian/12", "small") for i in range(5)),
                                       return_exceptions=True)
        ok = [r for r in results if not isinstance(r, Exception)]
        self.assertEqual(len(ok), 2)
        self.assertEqual(len({port for _, port in ok}), 2)

    async def test_code_single_use_and_extends(self):
        name, _ = await self.db.reserve(1, "debian/12", "nano")
        await self.db.set_status(name, "running")
        before = (await self.db.get(1, name))["expires"]
        [code] = await self.db.generate_codes(1, 30)
        with self.assertRaises(ValueError):
            await self.db.redeem(2, name, code)
        self.assertEqual(await self.db.redeem(1, name, code), before + 30 * 86400)
        with self.assertRaises(ValueError):
            await self.db.redeem(1, name, code)

    async def test_agent_rejects_bad_input(self):
        base = {"name": "zn-0000abcd", "owner": 1}
        for bad in ({"op": "stop", "name": "--all", "owner": 1},
                    {**base, "op": "create", "image": "evil", "plan": "nano"},
                    {**base, "op": "ssh", "key": "ssh-ed25519 AAAA\nssh-rsa BBBB"},
                    {**base, "op": "expose", "port": 22},
                    {**base, "op": "exec"}):
            with self.assertRaises(ValueError):
                await agent.handle(bad)

    async def test_agent_blocks_other_owner(self):
        real = agent.incus

        async def fake(*args, **kwargs):
            return '[{"config": {"user.zenero.owner": "1"}}]'

        agent.incus = fake
        try:
            with self.assertRaises(PermissionError):
                await agent.handle({"op": "delete", "name": "zn-0000abcd", "owner": 2})
        finally:
            agent.incus = real


if __name__ == "__main__":
    unittest.main()
