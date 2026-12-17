from __future__ import annotations

import asyncio
import os

import uvicorn

from app.e2e_worker import worker_loop


async def main() -> None:
    stop = asyncio.Event()
    config = uvicorn.Config("app.main:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")), log_level="info")
    server = uvicorn.Server(config)
    api_task = asyncio.create_task(server.serve(), name="api")
    worker_task = asyncio.create_task(worker_loop(stop), name="checkout-worker")
    try:
        done, _ = await asyncio.wait(
            (api_task, worker_task), return_when=asyncio.FIRST_COMPLETED
        )
        # A worker exit is unexpected until the supervisor requests shutdown.
        # Prioritize it even if the API completes in the same event-loop turn.
        if worker_task in done:
            server.should_exit = True
            try:
                if worker_task.cancelled():
                    raise RuntimeError("Checkout worker was unexpectedly canceled")
                worker_task.result()
                raise RuntimeError("Checkout worker exited unexpectedly")
            finally:
                # Give Uvicorn a bounded opportunity to shut down gracefully.
                await asyncio.wait((api_task,), timeout=5)
        await api_task
    finally:
        stop.set()
        for task in (api_task, worker_task):
            if not task.done():
                task.cancel()
        await asyncio.gather(api_task, worker_task, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(main())
