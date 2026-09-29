"""Per-execution LLM accounting. Stores metadata/counts, never prompts or keys."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
from typing import ParamSpec, TypeVar
from uuid import uuid4

from app.core.exceptions import AppError
from app.schemas.common import (
    LLMAttemptRecord,
    LLMCallRecord,
    LLMLedgerReport,
    LLMOutputIssue,
    ObservedUsage,
    TokenUsage,
)

logger = logging.getLogger(__name__)
P = ParamSpec("P")
R = TypeVar("R")


@dataclass
class Operation:
    node: str
    name: str
    last_call_id: str | None = None


_ledger: ContextVar[ExecutionLedger | None] = ContextVar("llm_execution_ledger", default=None)
_operation: ContextVar[Operation | None] = ContextVar("llm_operation", default=None)


def error_code(exc: BaseException) -> str:
    if isinstance(exc, AppError):
        return exc.error_code.value
    if isinstance(exc, asyncio.CancelledError | GeneratorExit):
        return "CANCELLED"
    return "PROVIDER_ERROR"


class ExecutionLedger:
    def __init__(self, trace_id: str, run_id: str | None = None) -> None:
        self.execution_id = uuid4().hex
        self.trace_id, self.run_id = trace_id, run_id
        self.calls: list[LLMCallRecord] = []
        self.output_issues: list[LLMOutputIssue] = []
        self._started = time.perf_counter()
        self._finished: float | None = None

    def finish(self) -> None:
        if self._finished is None:
            self._finished = time.perf_counter()

    def report(self) -> LLMLedgerReport:
        attempts = [attempt for call in self.calls for attempt in call.attempts]
        totals = {
            field: sum(getattr(attempt.usage, field) or 0 for attempt in attempts)
            for field in TokenUsage.model_fields
        }
        return LLMLedgerReport(
            execution_id=self.execution_id,
            trace_id=self.trace_id,
            run_id=self.run_id,
            elapsed_ms=((self._finished or time.perf_counter()) - self._started) * 1000,
            logical_calls=len(self.calls),
            attempts=len(attempts),
            http_attempts=sum(a.transport == "http" for a in attempts),
            retries=sum(max(0, len(c.attempts) - 1) for c in self.calls),
            failed_calls=sum(c.success is False for c in self.calls),
            failed_attempts=sum(a.success is False for a in attempts),
            unknown_usage_attempts=sum(
                any(getattr(a.usage, field) is None for field in ObservedUsage.model_fields)
                for a in attempts
            ),
            unknown_total_attempts=sum(a.usage.total_tokens is None for a in attempts),
            unattributed_calls=sum(c.operation == "unattributed" for c in self.calls),
            known_tokens=TokenUsage(**totals),
            calls=[c.model_copy(deep=True) for c in self.calls],
            output_issues=[i.model_copy(deep=True) for i in self.output_issues],
        )


@contextmanager
def execution_ledger(*, trace_id: str, run_id: str | None = None) -> Iterator[ExecutionLedger]:
    # Never use a mutable ContextVar default or reuse a parent request's ledger.
    ledger = ExecutionLedger(trace_id, run_id)
    binding = _ledger.set(ledger)
    try:
        yield ledger
    except Exception as exc:
        ledger.finish()
        exc.__dict__["llm_usage"] = ledger.report()
        raise
    finally:
        ledger.finish()
        report = ledger.report()
        _ledger.reset(binding)
        logger.info(
            "llm_execution_finished execution_id=%s logical_calls=%s attempts=%s known_tokens=%s unknown_usage_attempts=%s",
            report.execution_id,
            report.logical_calls,
            report.attempts,
            report.known_tokens.total_tokens,
            report.unknown_usage_attempts,
        )


def current_report() -> LLMLedgerReport | None:
    ledger = _ledger.get()
    return ledger.report() if ledger is not None else None


def meter_operation(
    node: str,
    operation: str,
) -> Callable[[Callable[P, Awaitable[R]]], Callable[P, Awaitable[R]]]:
    def decorate(function: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
        @wraps(function)
        async def measured(*args: P.args, **kwargs: P.kwargs) -> R:
            binding = _operation.set(Operation(node, operation))
            try:
                return await function(*args, **kwargs)
            finally:
                _operation.reset(binding)

        return measured

    return decorate


def record_output_issue() -> None:
    ledger, operation = _ledger.get(), _operation.get()
    if ledger is not None:
        ledger.output_issues.append(
            LLMOutputIssue(
                call_id=operation.last_call_id if operation else None,
                node=operation.node if operation else "unattributed",
                operation=operation.name if operation else "unattributed",
            )
        )


class ProviderCall:
    def __init__(self, provider: str, model: str) -> None:
        operation = _operation.get()
        self.record = LLMCallRecord(
            call_id=uuid4().hex,
            node=operation.node if operation else "unattributed",
            operation=operation.name if operation else "unattributed",
            provider=provider,
            model=model,
        )
        ledger = _ledger.get()
        if ledger is not None:
            ledger.calls.append(self.record)
        if operation is not None:
            operation.last_call_id = self.record.call_id

    @contextmanager
    def attempt(
        self, *, transport: str = "http", usage_source: str = "provider"
    ) -> Iterator[LLMAttemptRecord]:
        record = LLMAttemptRecord(
            attempt=len(self.record.attempts) + 1,
            transport=transport,
            usage_source=usage_source,
        )
        self.record.attempts.append(record)
        started = time.perf_counter()
        try:
            yield record
            record.success = True
        except BaseException as exc:
            record.success = False
            record.error_code = error_code(exc)
            raise
        finally:
            record.elapsed_ms = (time.perf_counter() - started) * 1000


@contextmanager
def provider_call(provider: str, model: str) -> Iterator[ProviderCall]:
    call = ProviderCall(provider, model)
    started = time.perf_counter()
    try:
        yield call
        call.record.success = True
    except BaseException as exc:
        call.record.success = False
        call.record.error_code = error_code(exc)
        raise
    finally:
        call.record.elapsed_ms = (time.perf_counter() - started) * 1000
        logger.info(
            "llm_call_finished",
            extra={
                "node": call.record.node,
                "operation": call.record.operation,
                "call_id": call.record.call_id,
                "elapsed_ms": round(call.record.elapsed_ms, 1),
                "success": call.record.success,
                "provider": provider,
                "model": model,
            },
        )
