"""Gateway service (Server 1) for the cloud orchestration exercise.

Server 1 accepts client requests and calls Server 2 before replying.

Example:
    python server1.py --host 0.0.0.0 --port 8000 \
        --service-name public-gateway --server2-url http://localhost:8001 \
        --workers 1 --max-inflight 64
"""

from __future__ import annotations

import argparse
import asyncio
import os
import socket
import uuid
from contextlib import asynccontextmanager
from typing import AsyncIterator

import httpx
import uvicorn
from fastapi import FastAPI, Header, HTTPException, Request


SERVICE_NAME = os.getenv("SERVICE_NAME", "server-1")
SERVER2_URL = os.getenv("SERVER2_URL", "http://localhost:8001")
MAX_INFLIGHT = int(os.getenv("MAX_INFLIGHT", "64"))
DELAY_MS = int(os.getenv("DELAY_MS", "0"))
UPSTREAM_TIMEOUT = float(os.getenv("UPSTREAM_TIMEOUT", "10"))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.capacity = asyncio.Semaphore(MAX_INFLIGHT)
    # Disable keep-alive so that each upstream request uses a new TCP
    # connection. This makes Service-level load balancing easier to observe
    # in the exercise (Kubernetes Services balance connections, not HTTP
    # requests inside a reused connection).
    app.state.http = httpx.AsyncClient(
        timeout=UPSTREAM_TIMEOUT,
        limits=httpx.Limits(
            max_connections=MAX_INFLIGHT,
            max_keepalive_connections=0,
        ),
        headers={"Connection": "close"},
    )
    yield
    await app.state.http.aclose()


app = FastAPI(title="Exercise Server 1", lifespan=lifespan)


@app.get("/health")
async def health() -> dict:
    return {
        "status": "ok",
        "service_name": SERVICE_NAME,
        "instance": socket.gethostname(),
    }


@app.get("/data")
async def get_data(
    request: Request,
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> dict:
    request_id = x_request_id or str(uuid.uuid4())

    async with request.app.state.capacity:
        if DELAY_MS > 0:
            await asyncio.sleep(DELAY_MS / 1000.0)

        upstream_url = f"{SERVER2_URL.rstrip('/')}/process"
        try:
            upstream_response = await request.app.state.http.get(
                upstream_url,
                headers={"X-Request-ID": request_id},
            )
            upstream_response.raise_for_status()
            server2_result = upstream_response.json()
        except httpx.HTTPError as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Server 1 could not get a successful response from Server 2: {exc}",
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=502,
                detail="Server 2 returned a response that was not valid JSON.",
            ) from exc

    return {
        "request_id": request_id,
        "message": "Request completed successfully through Server 1 and Server 2.",
        "server1": {
            "service_name": SERVICE_NAME,
            "instance": socket.gethostname(),
        },
        "server2": server2_result,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run exercise Server 1")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--service-name", default=SERVICE_NAME)
    parser.add_argument("--server2-url", default=SERVER2_URL,
                        help="Base URL of Server 2, e.g. http://server2:8001")
    parser.add_argument("--workers", type=int, default=1,
                        help="Number of Uvicorn worker processes")
    parser.add_argument("--max-inflight", type=int, default=MAX_INFLIGHT,
                        help="Maximum simultaneous requests per worker")
    parser.add_argument("--delay-ms", type=int, default=DELAY_MS,
                        help="Optional artificial delay in milliseconds")
    parser.add_argument("--upstream-timeout", type=float, default=UPSTREAM_TIMEOUT)
    parser.add_argument("--log-level", default="info")
    args = parser.parse_args()

    if (args.workers < 1 or args.max_inflight < 1 or args.delay_ms < 0
            or args.upstream_timeout <= 0):
        parser.error("workers/max-inflight must be >= 1, delay-ms >= 0, and timeout > 0")
    return args


def main() -> None:
    args = parse_args()

    # Uvicorn imports this module in child processes when workers > 1.
    os.environ["SERVICE_NAME"] = args.service_name
    os.environ["SERVER2_URL"] = args.server2_url
    os.environ["MAX_INFLIGHT"] = str(args.max_inflight)
    os.environ["DELAY_MS"] = str(args.delay_ms)
    os.environ["UPSTREAM_TIMEOUT"] = str(args.upstream_timeout)

    uvicorn.run(
        "server1:app",
        host=args.host,
        port=args.port,
        workers=args.workers,
        log_level=args.log_level,
    )


if __name__ == "__main__":
    main()
