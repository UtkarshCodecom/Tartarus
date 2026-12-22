"""Run one function in a child process with a hard time limit.

A Python thread cannot be stopped, and a tool that crashes hard (a
segfault, running out of memory) would take the whole worker with it.
A child process can be killed, so a bad tool only loses its own result.
"""

from __future__ import annotations

import contextlib
import multiprocessing
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

OutcomeKind = Literal["ok", "error", "timeout", "crashed"]
_KILL_WAIT_SECONDS = 5


@dataclass(frozen=True)
class Outcome:
    kind: OutcomeKind
    value: Any = None
    message: str = ""


def _child(connection: Any, func: Callable[..., Any], args: tuple[Any, ...]) -> None:
    try:
        connection.send(("ok", func(*args)))
    except BaseException as error:  # noqa: BLE001 - report every failure
        # If this send fails too, the pipe is broken and the parent
        # reports the missing result as a crash.
        with contextlib.suppress(Exception):
            connection.send(("error", f"{type(error).__name__}: {error}"))
    finally:
        connection.close()


def run_isolated(
    func: Callable[..., Any], *args: Any, timeout: float
) -> Outcome:
    """Call ``func(*args)`` in a child process and wait up to ``timeout`` s.

    The result must be picklable. The child is always killed and reaped
    before this returns.
    """
    if timeout <= 0:
        raise ValueError("timeout must be positive")

    context = multiprocessing.get_context("fork")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_child, args=(sender, func, args), daemon=True)
    process.start()
    sender.close()  # only the child writes; this gives EOF if it dies

    try:
        if not receiver.poll(timeout):
            return Outcome("timeout", message=f"Timed out after {timeout:g}s")
        try:
            kind, payload = receiver.recv()
        except EOFError:
            process.join(_KILL_WAIT_SECONDS)
            return Outcome("crashed", message=_describe_exit(process.exitcode))
        if kind == "ok":
            return Outcome("ok", value=payload)
        return Outcome("error", message=str(payload))
    finally:
        if process.is_alive():
            process.kill()
        process.join(_KILL_WAIT_SECONDS)
        receiver.close()


def _describe_exit(exitcode: int | None) -> str:
    if exitcode is None:
        return "Tool stopped without a result"
    if exitcode < 0:
        return f"Tool was killed by signal {-exitcode}"
    return f"Tool exited with code {exitcode} and no result"
