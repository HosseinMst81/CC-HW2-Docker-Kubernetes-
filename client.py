"""Concurrent client and response-time logger for the cloud exercise.

Example:
    python client.py --url http://localhost:8000/data \
        --concurrency 24 --duration-seconds 60 --log-dir ./logs/baseline

The CSV contains one row per request. rolling_1m_avg_ms is the arithmetic
mean of all completed request attempts in the preceding 60 seconds,
including the current attempt (successful and failed attempts are both
included). Each request sends Connection: close so a Kubernetes Service can
spread separate connections across ready Pods during the load-balancing test.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import os
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx


CSV_FIELDS = [
    "timestamp_utc",
    "request_id",
    "worker_id",
    "status",
    "http_status",
    "response_time_ms",
    "rolling_1m_avg_ms",
    "server1_service_name",
    "server1_instance",
    "server2_service_name",
    "server2_instance",
    "error",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate concurrent requests and log latency")
    parser.add_argument("--url", default="http://localhost:8000/data",
                        help="Server 1 endpoint")
    parser.add_argument("--concurrency", "--parallel-requests", dest="concurrency",
                        type=int, default=10,
                        help="Number of requests to keep in flight concurrently")
    parser.add_argument("--duration-seconds", type=float, default=60,
                        help="How long to start new requests")
    parser.add_argument("--log-dir", default="./logs",
                        help="Directory in which CSV and summary log files are saved")
    parser.add_argument("--timeout-seconds", type=float, default=15)
    args = parser.parse_args()

    if args.concurrency < 1 or args.duration_seconds <= 0 or args.timeout_seconds <= 0:
        parser.error("concurrency must be >= 1; duration and timeout must be > 0")
    return args


async def run_client(args: argparse.Namespace) -> None:
    log_dir = Path(args.log_dir).expanduser().resolve()
    log_dir.mkdir(parents=True, exist_ok=True)

    run_stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = log_dir / f"requests_{run_stamp}.csv"
    summary_path = log_dir / f"summary_{run_stamp}.log"

    # Protect the rolling window and CSV writer from concurrent worker tasks.
    write_lock = asyncio.Lock()
    recent_results: deque[tuple[float, float]] = deque()
    successful_latencies: list[float] = []
    all_latencies: list[float] = []
    success_count = 0
    failure_count = 0

    started = time.monotonic()
    deadline = started + args.duration_seconds

    limits = httpx.Limits(
        max_connections=args.concurrency,
        max_keepalive_connections=0,
    )
    timeout = httpx.Timeout(args.timeout_seconds)

    with csv_path.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=CSV_FIELDS)
        writer.writeheader()
        csv_file.flush()

        async with httpx.AsyncClient(
            timeout=timeout,
            limits=limits,
            headers={"Connection": "close"},
        ) as client:

            async def worker(worker_id: int) -> None:
                nonlocal success_count, failure_count

                while time.monotonic() < deadline:
                    request_id = str(uuid.uuid4())
                    request_started = time.perf_counter()
                    http_status: int | str = ""
                    status = "error"
                    error_text = ""
                    response_data: dict[str, Any] = {}

                    try:
                        response = await client.get(
                            args.url,
                            headers={"X-Request-ID": request_id},
                        )
                        http_status = response.status_code
                        response_data = response.json() if response.content else {}
                        response.raise_for_status()
                        status = "success"
                    except (httpx.HTTPError, ValueError) as exc:
                        error_text = str(exc).replace("\n", " ")[:500]
                    except Exception as exc:  # Keep the load test running and log unexpected errors.
                        error_text = f"{type(exc).__name__}: {exc}".replace("\n", " ")[:500]

                    response_time_ms = (time.perf_counter() - request_started) * 1000.0
                    timestamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")

                    server1 = response_data.get("server1") or {}
                    server2 = response_data.get("server2") or {}

                    async with write_lock:
                        # Take the timestamp while holding the lock so the deque
                        # remains strictly ordered even when workers finish together.
                        completed_monotonic = time.monotonic()
                        while (recent_results
                               and completed_monotonic - recent_results[0][0] > 60.0):
                            recent_results.popleft()
                        recent_results.append((completed_monotonic, response_time_ms))
                        rolling_average = sum(value for _, value in recent_results) / len(recent_results)

                        all_latencies.append(response_time_ms)
                        if status == "success":
                            success_count += 1
                            successful_latencies.append(response_time_ms)
                        else:
                            failure_count += 1

                        writer.writerow({
                            "timestamp_utc": timestamp,
                            "request_id": request_id,
                            "worker_id": worker_id,
                            "status": status,
                            "http_status": http_status,
                            "response_time_ms": f"{response_time_ms:.3f}",
                            "rolling_1m_avg_ms": f"{rolling_average:.3f}",
                            "server1_service_name": server1.get("service_name", ""),
                            "server1_instance": server1.get("instance", ""),
                            "server2_service_name": server2.get("service_name", ""),
                            "server2_instance": server2.get("instance", ""),
                            "error": error_text,
                        })
                        csv_file.flush()

            await asyncio.gather(*(worker(i + 1) for i in range(args.concurrency)))

    elapsed = time.monotonic() - started
    total = success_count + failure_count
    average_all = sum(all_latencies) / len(all_latencies) if all_latencies else 0.0
    average_success = (
        sum(successful_latencies) / len(successful_latencies)
        if successful_latencies else 0.0
    )
    min_success = min(successful_latencies) if successful_latencies else 0.0
    max_success = max(successful_latencies) if successful_latencies else 0.0
    success_rate = (100.0 * success_count / total) if total else 0.0

    summary = (
        f"Target URL: {args.url}\n"
        f"Concurrency: {args.concurrency}\n"
        f"Requested load duration (seconds): {args.duration_seconds}\n"
        f"Actual elapsed time (seconds): {elapsed:.2f}\n"
        f"Total requests: {total}\n"
        f"Successful requests: {success_count}\n"
        f"Failed requests: {failure_count}\n"
        f"Success rate: {success_rate:.2f}%\n"
        f"Mean response time, all attempts (ms): {average_all:.3f}\n"
        f"Mean response time, successful requests (ms): {average_success:.3f}\n"
        f"Minimum successful response time (ms): {min_success:.3f}\n"
        f"Maximum successful response time (ms): {max_success:.3f}\n"
        f"CSV log: {csv_path}\n"
    )
    summary_path.write_text(summary, encoding="utf-8")

    print(summary)
    print(f"Summary log: {summary_path}")


def main() -> None:
    args = parse_args()
    os.makedirs(args.log_dir, exist_ok=True)
    asyncio.run(run_client(args))


if __name__ == "__main__":
    main()
