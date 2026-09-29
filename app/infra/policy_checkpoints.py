"""SQLite checkpoints and a small run index, owned by one API process.

The OS file lock prevents two workers from reopening the same local store and
mistaking each other's running jobs for interrupted ones. It is released by the
OS on process death. Business transactions never use these SQLite connections.
"""

from __future__ import annotations

import asyncio
import sys
from contextlib import AsyncExitStack
from pathlib import Path
from typing import BinaryIO

import aiosqlite
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.core.error_codes import ErrorCode
from app.core.exceptions import AppError


def _lock_store(path: Path) -> BinaryIO:
    handle = path.with_suffix(path.suffix + ".lock").open("a+b")
    try:
        handle.seek(0, 2)
        if not handle.tell():
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        raise RuntimeError(
            "Policy checkpoint file is already owned by another API process"
        ) from exc
    return handle


class PolicyCheckpoints:
    def __init__(self, stack: AsyncExitStack, db: aiosqlite.Connection, saver: AsyncSqliteSaver):
        self._stack = stack
        self._db = db
        self.saver = saver
        self._lock = asyncio.Lock()

    @classmethod
    async def open(cls, filename: str) -> PolicyCheckpoints:
        path = Path(filename).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        stack = AsyncExitStack()
        try:
            stack.callback(_lock_store(path).close)
            db = await stack.enter_async_context(aiosqlite.connect(str(path)))
            db.row_factory = aiosqlite.Row
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("""
                CREATE TABLE IF NOT EXISTS policy_runs (
                    run_id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
                    session_id TEXT NOT NULL, query TEXT NOT NULL,
                    status TEXT NOT NULL, error_code TEXT, result_json TEXT
                )
            """)
            async with db.execute("PRAGMA table_info(policy_runs)") as cursor:
                columns = {row[1] for row in await cursor.fetchall()}
            if "last_ledger_json" not in columns:
                await db.execute("ALTER TABLE policy_runs ADD COLUMN last_ledger_json TEXT")
            # Exclusive process ownership makes this restart transition unambiguous.
            await db.execute("UPDATE policy_runs SET status='interrupted' WHERE status='running'")
            await db.commit()
            saver = await stack.enter_async_context(AsyncSqliteSaver.from_conn_string(str(path)))
            await saver.setup()
            return cls(stack, db, saver)
        except BaseException:
            await stack.aclose()
            raise

    async def aclose(self) -> None:
        await self._stack.aclose()

    async def create(self, run_id: str, user_id: str, session_id: str, query: str) -> None:
        async with self._lock:
            await self._db.execute(
                "INSERT INTO policy_runs (run_id,user_id,session_id,query,status) VALUES (?,?,?,?,?)",
                (run_id, user_id, session_id, query, "running"),
            )
            await self._db.commit()

    async def get(self, run_id: str, user_id: str) -> dict:
        async with self._lock:
            async with self._db.execute(
                "SELECT * FROM policy_runs WHERE run_id=? AND user_id=?", (run_id, user_id)
            ) as cursor:
                row = await cursor.fetchone()
        if row is None:
            raise AppError("任务不存在", error_code=ErrorCode.INVALID_REQUEST, http_status=404)
        return dict(row)

    async def update(
        self,
        run_id: str,
        status: str,
        *,
        error_code: str | None = None,
        result_json: str | None = None,
    ) -> None:
        async with self._lock:
            await self._db.execute(
                "UPDATE policy_runs SET status=?,error_code=?,result_json=? WHERE run_id=?",
                (status, error_code, result_json, run_id),
            )
            if status == "running":
                await self._db.execute(
                    "UPDATE policy_runs SET last_ledger_json=NULL WHERE run_id=?", (run_id,)
                )
            await self._db.commit()

    async def save_ledger(self, run_id: str, report_json: str) -> None:
        async with self._lock:
            await self._db.execute(
                "UPDATE policy_runs SET last_ledger_json=? WHERE run_id=?", (report_json, run_id)
            )
            await self._db.commit()
