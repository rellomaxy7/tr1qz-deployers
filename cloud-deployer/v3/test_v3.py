import asyncio
import os
import tempfile
import unittest

import config
import vm
from db import DB


class Store(unittest.TestCase):
    def setUp(self):
        config.CAPACITY.update(ram=8192, disk=40, cpu=8)
        config.PER_USER = 1
        self.db = DB(":memory:")

    def test_limits_and_ownership(self):
        a = self.db.reserve(1, "debian12", "medium")
        self.assertIsNone(self.db.get(a["name"], 2))
        with self.assertRaises(ValueError):
            self.db.reserve(1, "debian12", "nano")
        b = self.db.reserve(2, "debian12", "medium")
        self.assertNotEqual(a["port"], b["port"])
        self.assertEqual(self.db.left("nano"), 0)
        with self.assertRaises(ValueError):
            self.db.reserve(3, "debian12", "nano")

    def test_code_works_once(self):
        a = self.db.reserve(1, "debian12", "nano")
        [code] = self.db.new_codes(1, 30)
        self.assertEqual(self.db.redeem(a["name"], 1, code), a["expires"] + 30 * 86400)
        with self.assertRaises(ValueError):
            self.db.redeem(a["name"], 1, code)


class Manager(unittest.IsolatedAsyncioTestCase):
    async def test_rejects_bad_requests(self):
        good = {"name": "zn-0000abcd", "owner": 1}
        for bad in ({"op": "stop", "name": "../../etc", "owner": 1}, {**good, "op": "shell"},
                    {**good, "op": "create", "image": "x", "plan": "nano", "port": 30000, "password": "a" * 20},
                    {**good, "op": "passwd", "password": "a\nroot:b"},
                    {**good, "op": "share", "user": "0;id", "password": "a" * 20},
                    {**good, "op": "snapshot", "action": "create", "slot": 9}):
            with self.assertRaises(ValueError):
                await vm.handle(bad)


if __name__ == "__main__":
    unittest.main()
