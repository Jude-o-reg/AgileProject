"""Deterministic 3-stage boot orchestrator for MTU Student Hub.

Boot order:
  Stage 1 -> SQLite database initialization, migration, WAL mode & readiness check
  Stage 2 -> FastAPI HTTP server startup & /health readiness verification
  Stage 3 -> Arduino BLE receiver startup & non-blocking beacon presence probe

Shutdown order (reverse):
  Stage 3 BLE receiver -> Stage 2 FastAPI server -> Stage 1 SQLite WAL checkpoint
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
from dataclasses import dataclass, field
import logging
import os
from pathlib import Path
import signal
import socket
import threading
from typing import Any, Callable, Iterator

import httpx
import uvicorn

from database import (
    db_connection,
    get_default_db_path,
    initialize_database,
    verify_database_ready,
)

logger = logging.getLogger("mtu_hub.boot")


class ManagedUvicornServer(uvicorn.Server):
    """Uvicorn Server subclass allowing boot.py to coordinate signal shutdown order."""

    def install_signal_handlers(self) -> None:
        return

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


@dataclass
class BootReport:
    """Structured telemetry returned after running the ordered boot sequence."""

    db_path: str
    api_url: str
    events: list[str] = field(default_factory=list)
    stage2_health: dict[str, Any] | None = None
    final_health: dict[str, Any] | None = None


def _format_api_url(bind_host: str, port: int) -> str:
    """Build loopback-reachable HTTP URL supporting both IPv4 and IPv6 bind addresses."""
    clean_host = bind_host.strip("[]")
    if clean_host in ("0.0.0.0", ""):
        connect_host = "127.0.0.1"
    elif clean_host == "::":
        connect_host = "::1"
    else:
        connect_host = clean_host

    if ":" in connect_host:
        return f"http://[{connect_host}]:{port}"
    return f"http://{connect_host}:{port}"


def _bind_server_socket(host: str, port: int) -> socket.socket:
    """Bind exclusive listening TCP socket (preventing duplicate Windows binds)."""
    clean_host = host.strip("[]")
    family = socket.AF_INET6 if ":" in clean_host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        if os.name == "nt":
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((clean_host, port))
        sock.listen(128)
        return sock
    except Exception:
        sock.close()
        raise


def _get_shutdown_signals() -> list[int]:
    sigs: list[int] = [signal.SIGINT, signal.SIGTERM]
    if hasattr(signal, "SIGBREAK"):
        sigs.append(getattr(signal, "SIGBREAK"))
    return sigs


async def _wait_for_api_health(
    health_url: str,
    server_task: asyncio.Task[Any],
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Poll GET /health (bypassing proxy env vars) until FastAPI responds 200 OK."""
    deadline = asyncio.get_running_loop().time() + timeout
    last_error: str | None = None

    async with httpx.AsyncClient(timeout=1.5, trust_env=False) as client:
        while asyncio.get_running_loop().time() < deadline:
            if server_task.done():
                exc = server_task.exception()
                raise RuntimeError(
                    f"FastAPI server exited prematurely during startup: {exc}"
                )

            try:
                response = await client.get(health_url)
                if response.status_code == 200:
                    payload = response.json()
                    if payload.get("status") == "ok" and payload.get("database", {}).get("healthy"):
                        return payload
                last_error = f"HTTP {response.status_code}: {response.text}"
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"

            await asyncio.sleep(0.05)

    raise TimeoutError(
        f"Timed out waiting for FastAPI readiness at {health_url} (last_error={last_error})"
    )


async def run_boot_sequence(
    *,
    host: str = "127.0.0.1",
    port: int = 8000,
    db_path: Path | str | None = None,
    verify_only: bool = False,
    arduino_probe_seconds: float = 2.0,
    scanner_factory: Callable[..., Any] | None = None,
    retry_interval: float | None = None,
    external_stop_event: asyncio.Event | None = None,
) -> BootReport:
    """Boot Stage 1 (DB) -> Stage 2 (FastAPI) -> Stage 3 (Arduino BLE) in strict order."""
    prev_orchestrated = os.environ.get("BOOT_ORCHESTRATED")
    os.environ["BOOT_ORCHESTRATED"] = "1"
    resolved_db = Path(db_path).expanduser().resolve() if db_path is not None else get_default_db_path()

    events: list[str] = []
    stage1_ready = False
    stage2_ready = False
    stage3_ready = False

    sock: socket.socket | None = None
    server: ManagedUvicornServer | None = None
    server_task: asyncio.Task[Any] | None = None
    receiver = None

    stop_signal = external_stop_event or asyncio.Event()
    previous_handlers: dict[int, Any] = {}
    loop = asyncio.get_running_loop()

    if not verify_only and threading.current_thread() is threading.main_thread():

        def _request_shutdown(*_args: Any) -> None:
            try:
                loop.call_soon_threadsafe(stop_signal.set)
            except RuntimeError:
                pass

        for sig in _get_shutdown_signals():
            try:
                previous_handlers[sig] = signal.getsignal(sig)
                signal.signal(sig, _request_shutdown)
            except (ValueError, OSError):
                pass

    try:
        # =====================================================================
        # STAGE 1: SQLite Database Initialization & Readiness Check
        # =====================================================================
        logger.info("[BOOT 1/3] Initializing SQLite database at %s ...", resolved_db)
        db_init = initialize_database(resolved_db)
        db_check = verify_database_ready(resolved_db)
        stage1_ready = True
        events.append("stage1_db_ready")
        logger.info(
            "[BOOT 1/3] SQLite ready (journal_mode=%s, total_readings=%d, migrated_co2=%s).",
            db_check["journal_mode"],
            db_check["total_readings"],
            db_init["migrated_co2_column"],
        )

        # =====================================================================
        # STAGE 2: FastAPI Backend Server Startup & /health Verification
        # =====================================================================
        import main as api_module
        from BT_receiver import get_ble_receiver

        api_module.DATABASE = resolved_db
        receiver = get_ble_receiver()
        receiver.configure(
            db_path=resolved_db,
            db_path_getter=lambda: Path(api_module.DATABASE).resolve(),
            retry_interval=retry_interval,
            scanner_factory=scanner_factory,
            reset_state=True,
        )

        sock = _bind_server_socket(host, port)
        actual_port = int(sock.getsockname()[1])
        api_url = _format_api_url(host, actual_port)
        health_url = f"{api_url}/health"

        logger.info("[BOOT 2/3] Starting FastAPI server at %s ...", api_url)
        config = uvicorn.Config(
            app=api_module.app,
            host=host.strip("[]"),
            port=actual_port,
            log_level="warning",
            lifespan="on",
        )
        server = ManagedUvicornServer(config=config)
        server_task = asyncio.create_task(
            server.serve(sockets=[sock]), name="uvicorn-fastapi-server"
        )

        stage2_health = await _wait_for_api_health(health_url, server_task)
        stage2_ready = True
        events.append("stage2_api_ready")
        logger.info(
            "[BOOT 2/3] FastAPI server ready at %s (GET /health -> 200 OK).",
            api_url,
        )

        if not verify_only and stop_signal.is_set():
            return BootReport(
                db_path=str(resolved_db),
                api_url=api_url,
                events=events,
                stage2_health=stage2_health,
                final_health=stage2_health,
            )

        # =====================================================================
        # STAGE 3: Arduino BLE Receiver Startup & Non-Blocking Beacon Probe
        # =====================================================================
        logger.info(
            "[BOOT 3/3] Starting Arduino BLE receiver (target='%s') ...",
            receiver.target_name,
        )
        ble_status = await receiver.start()
        stage3_ready = True

        if ble_status["bluetooth_available"] is False:
            logger.warning(
                "[BOOT 3/3] Host Bluetooth unavailable (%s) — receiver active in retry/standby mode.",
                ble_status["last_error"],
            )
        elif not stop_signal.is_set():
            connected = await receiver.wait_for_arduino(timeout=arduino_probe_seconds)
            if connected:
                logger.info(
                    "[BOOT 3/3] Arduino (%s) detected and streaming readings into SQLite.",
                    receiver.target_name,
                )
            else:
                logger.info(
                    "[BOOT 3/3] Arduino (%s) not connected — receiver active and waiting for advertisements.",
                    receiver.target_name,
                )

        async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
            final_resp = await client.get(health_url)
            final_resp.raise_for_status()
            final_health = final_resp.json()

        events.append("stage3_ble_ready")
        logger.info(
            "[BOOT COMPLETE] System online -> API: %s | DB: %s | BLE state: %s | Arduino connected: %s",
            api_url,
            resolved_db.name,
            final_health["arduino_ble"]["scanner_state"],
            final_health["arduino_ble"]["arduino_connected"],
        )

        report = BootReport(
            db_path=str(resolved_db),
            api_url=api_url,
            events=events,
            stage2_health=stage2_health,
            final_health=final_health,
        )

        if not verify_only and not stop_signal.is_set():
            logger.info("Press Ctrl+C to stop all services cleanly.")
            await stop_signal.wait()

        return report

    finally:
        # =====================================================================
        # GRACEFUL SHUTDOWN IN STRICT REVERSE ORDER (Stage 3 -> Stage 2 -> Stage 1)
        # =====================================================================
        if stage3_ready and receiver is not None:
            logger.info("[SHUTDOWN 1/3] Stopping Arduino BLE receiver ...")
            await receiver.stop()
            events.append("shutdown_stage3_ble")
        elif receiver is not None:
            await receiver.stop()

        if server is not None and server_task is not None:
            if stage2_ready:
                logger.info("[SHUTDOWN 2/3] Stopping FastAPI server ...")
            server.should_exit = True
            try:
                await asyncio.wait_for(server_task, timeout=5.0)
            except asyncio.TimeoutError:
                server.force_exit = True
                await asyncio.gather(server_task, return_exceptions=True)
            if stage2_ready:
                events.append("shutdown_stage2_api")

        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

        if stage1_ready and resolved_db.exists():
            logger.info("[SHUTDOWN 3/3] Finalizing SQLite WAL checkpoint ...")
            try:
                with db_connection(resolved_db) as conn:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            except Exception as exc:
                logger.debug("WAL checkpoint skipped on shutdown: %s", exc)
            events.append("shutdown_stage1_db")

        for sig, prev in previous_handlers.items():
            try:
                signal.signal(sig, prev)
            except (ValueError, OSError):
                pass

        if prev_orchestrated is None:
            os.environ.pop("BOOT_ORCHESTRATED", None)
        else:
            os.environ["BOOT_ORCHESTRATED"] = prev_orchestrated


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Boot the MTU Student Hub database, FastAPI server, and Arduino BLE receiver in strict order."
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("API_HOST", "127.0.0.1"),
        help="Host interface for FastAPI server (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("API_PORT", "8000")),
        help="TCP port for FastAPI server (default: 8000, use 0 for random free port)",
    )
    parser.add_argument(
        "--db",
        default=None,
        help="Optional path to SQLite database file (default: sensor_data.db)",
    )
    parser.add_argument(
        "--verify-boot",
        "--check",
        "--dry-run",
        dest="verify_boot",
        action="store_true",
        help="Execute Stages 1 -> 2 -> 3, verify /health, and shut down cleanly with exit code 0.",
    )
    parser.add_argument(
        "--arduino-probe-seconds",
        type=float,
        default=2.0,
        help="Seconds to probe for UNO-Q-Beacon advertisements during Stage 3 startup (default: 2.0)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = build_arg_parser().parse_args(argv)

    try:
        asyncio.run(
            run_boot_sequence(
                host=args.host,
                port=args.port,
                db_path=args.db,
                verify_only=args.verify_boot,
                arduino_probe_seconds=args.arduino_probe_seconds,
            )
        )
        return 0
    except KeyboardInterrupt:
        logger.info("Interrupted by user; shutdown complete.")
        return 0
    except Exception as exc:
        logger.error("[BOOT FAILED] %s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
