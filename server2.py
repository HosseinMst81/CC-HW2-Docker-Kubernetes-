"""Backend service (Server 2) for the cloud orchestration exercise.

Example:
    python server2.py --host 0.0.0.0 --port 8001 \
        --service-name inventory-backend --workers 1 --max-inflight 4 --delay-ms 150

The semaphore is local to each worker process. Consequently, increasing the
number of Kubernetes replicas increases the aggregate in-flight capacity.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import socket
import time
import uuid
from contextlib import asynccontextmanager
from typing import AsyncIterator

import uvicorn
from fastapi import FastAPI, Header, Request


SERVICE_NAME = os.getenv("SERVICE_NAME", "server-2")
MAX_INFLIGHT = int(os.getenv("MAX_INFLIGHT", "4"))
DELAY_MS = int(os.getenv("DELAY_MS", "150"))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Each Uvicorn worker process gets its own semaphore.
    app.state.capacity = asyncio.Semaphore(MAX_INFLIGHT)
    yield


app = FastAPI(title="Exercise Server 2", lifespan=lifespan)


@app.get("/health")
async def health() -> dict:
    return {
        "status": "ok",
        "service_name": SERVICE_NAME,
        "instance": socket.gethostname(),
    }


@app.get("/process")
async def process_data(
    request: Request,
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> dict:
    request_id = x_request_id or str(uuid.uuid4())
    received_at = time.perf_counter()

    # Requests beyond MAX_INFLIGHT wait here. This creates a measurable,
    # repeatable bottleneck for the scaling experiment.
    async with request.app.state.capacity:
        queue_and_service_start = time.perf_counter()
        if DELAY_MS > 0:
            await asyncio.sleep(DELAY_MS / 1000.0)
        finished_at = time.perf_counter()

    return {
        "request_id": request_id,
        "service_name": SERVICE_NAME,
        "instance": socket.gethostname(),
        "data": {
            "message": "Data successfully processed by Server 2.",
            "value": "sample-server-data",
        },
        "queue_and_service_time_ms": round(
            (finished_at - received_at) * 1000.0, 3
        ),
        "service_time_ms": round(
            (finished_at - queue_and_service_start) * 1000.0, 3
        ),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run exercise Server 2")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8001)
    parser.add_argument("--service-name", default=SERVICE_NAME)
    parser.add_argument("--workers", type=int, default=1,
                        help="Number of Uvicorn worker processes")
    parser.add_argument("--max-inflight", type=int, default=MAX_INFLIGHT,
                        help="Maximum simultaneous requests per worker")
    parser.add_argument("--delay-ms", type=int, default=DELAY_MS,
                        help="Artificial processing delay in milliseconds")
    parser.add_argument("--log-level", default="info")
    args = parser.parse_args()

    if args.workers < 1 or args.max_inflight < 1 or args.delay_ms < 0:
        parser.error("workers/max-inflight must be >= 1 and delay-ms must be >= 0")
    return args


def main() -> None:
    args = parse_args()

    # Uvicorn imports this module in child processes when workers > 1.
    os.environ["SERVICE_NAME"] = args.service_name
    os.environ["MAX_INFLIGHT"] = str(args.max_inflight)
    os.environ["DELAY_MS"] = str(args.delay_ms)

    uvicorn.run(
        "server2:app",
        host=args.host,
        port=args.port,
        workers=args.workers,
        log_level=args.log_level,
    )


if __name__ == "__main__":
    main()
