"""Offline lifecycle regression. No network or provider SDK execution."""
import ast
import asyncio
import os
from pathlib import Path
from types import SimpleNamespace
import unittest

def load_main(server, worker):
    source = Path(__file__).resolve().parents[1] / "app/supervisor.py"
    node = next(n for n in ast.parse(source.read_text()).body
                if isinstance(n, ast.AsyncFunctionDef) and n.name == "main")
    scope = dict(asyncio=asyncio, os=os, worker_loop=worker,
                 uvicorn=SimpleNamespace(Config=lambda *a, **k: None, Server=lambda c: server))
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"), scope)
    return scope["main"]

class LocalServer:
    def __init__(self, mode="hold"):
        self.mode = mode
        self.started = asyncio.Event()
        self.closed = asyncio.Event()
        self.exit = asyncio.Event()
    @property
    def should_exit(self):
        return self.exit.is_set()
    @should_exit.setter
    def should_exit(self, value):
        if value:
            self.exit.set()
    async def serve(self):
        self.started.set()
        try:
            if self.mode == "fail":
                raise ValueError("API failure")
            if self.mode != "normal":
                await self.exit.wait()
        finally:
            self.closed.set()

class SupervisorRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def worker_exit(self, mode, exception, message):
        server = LocalServer()
        async def worker(stop):
            await server.started.wait()
            if mode == "raise":
                raise ValueError("worker failure")
            if mode == "cancel":
                raise asyncio.CancelledError()
        with self.assertRaisesRegex(exception, message):
            await asyncio.wait_for(load_main(server, worker)(), 1)
        self.assertTrue(server.should_exit)
        self.assertTrue(server.closed.is_set())

    async def test_worker_failure(self):
        await self.worker_exit("raise", ValueError, "worker failure")

    async def test_worker_return(self):
        await self.worker_exit("return", RuntimeError, "exited unexpectedly")

    async def test_worker_cancel(self):
        await self.worker_exit("cancel", RuntimeError, "unexpectedly canceled")

    async def api_shutdown(self, mode):
        server = LocalServer(mode)
        closed = asyncio.Event()
        async def worker(stop):
            try:
                await stop.wait()
            finally:
                closed.set()
        if mode == "fail":
            with self.assertRaisesRegex(ValueError, "API failure"):
                await asyncio.wait_for(load_main(server, worker)(), 1)
        else:
            await asyncio.wait_for(load_main(server, worker)(), 1)
        self.assertTrue(closed.is_set())

    async def test_api_shutdown(self):
        await self.api_shutdown("normal")

    async def test_api_failure(self):
        await self.api_shutdown("fail")

    async def test_parent_cancel(self):
        server = LocalServer()
        started, closed = asyncio.Event(), asyncio.Event()
        async def worker(stop):
            started.set()
            try:
                await stop.wait()
            finally:
                closed.set()
        task = asyncio.create_task(load_main(server, worker)())
        await asyncio.wait_for(started.wait(), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(server.closed.is_set())
        self.assertTrue(closed.is_set())
