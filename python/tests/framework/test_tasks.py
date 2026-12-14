"""framework.tasks.PostCommitTasks：提交后的任务不随调用方取消，停机时有界等待，超时取消。"""

import asyncio
import gc
from typing import Any

import pytest

from app.framework.logging import JsonFormatter
from app.framework.tasks import PostCommitTasks


async def test_caller_cancel_does_not_cancel_task() -> None:
    tasks = PostCommitTasks()
    done = asyncio.Event()

    async def work() -> None:
        await asyncio.sleep(0.02)
        done.set()

    caller = asyncio.create_task(tasks.run(work()))
    await asyncio.sleep(0)
    caller.cancel()
    await asyncio.wait([caller])
    assert caller.cancelled() and tasks.pending_count == 1
    await tasks.drain(1)
    assert done.is_set() and tasks.pending_count == 0


async def test_failure_after_caller_cancel_is_retrieved_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    tasks = PostCommitTasks()
    gate = asyncio.Event()
    unretrieved: list[dict[str, Any]] = []
    loop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda _loop, context: unretrieved.append(context))

    async def work() -> None:
        await gate.wait()
        raise RuntimeError("cleanup password=PLACEHOLDER-PW")

    caller = asyncio.create_task(tasks.run(work()))
    await asyncio.sleep(0)
    caller.cancel()
    await asyncio.wait([caller])
    gate.set()
    await tasks.drain(1)
    await asyncio.sleep(0)
    gc.collect()
    loop.set_exception_handler(None)
    (record,) = [item for item in caplog.records if item.getMessage() == "提交后的任务失败"]
    line = JsonFormatter().format(record)
    assert "PLACEHOLDER-PW" not in line and "cleanup password=***" in line
    assert unretrieved == []


async def test_failure_seen_by_caller_is_not_logged_twice(caplog: pytest.LogCaptureFixture) -> None:
    async def work() -> None:
        raise RuntimeError("PLACEHOLDER")

    with pytest.raises(RuntimeError):
        await PostCommitTasks().run(work())
    assert "提交后的任务失败" not in caplog.text


async def test_started_task_survives_caller_cancel_before_wait(caplog: pytest.LogCaptureFixture) -> None:
    # start 不让出事件循环：之后的等待（如释放命名锁）被取消时，调用方 detach，任务照常执行完、失败只记日志
    tasks = PostCommitTasks()
    gate, other = asyncio.Event(), asyncio.Event()
    ran: list[str] = []

    async def work() -> None:
        await gate.wait()
        ran.append("sent")
        raise RuntimeError("PLACEHOLDER")

    async def caller() -> None:
        task = tasks.start(work())
        try:
            await other.wait()  # 提交之后的其它等待
        except asyncio.CancelledError:
            tasks.detach(task)
            raise
        await tasks.wait(task)

    running = asyncio.create_task(caller())
    await asyncio.sleep(0)
    assert tasks.pending_count == 1
    running.cancel()
    await asyncio.wait([running])
    assert running.cancelled() and ran == []
    gate.set()
    await tasks.drain(1)
    assert ran == ["sent"] and tasks.pending_count == 0
    assert [item.getMessage() for item in caplog.records].count("提交后的任务失败") == 1


async def test_drain_cancels_unfinished_after_limit() -> None:
    tasks = PostCommitTasks()
    cancelled = asyncio.Event()

    async def stuck() -> None:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    caller = asyncio.create_task(tasks.run(stuck()))
    await asyncio.sleep(0)
    await tasks.drain(0.01)
    assert cancelled.is_set() and tasks.pending_count == 0
    await asyncio.wait([caller])
    assert caller.cancelled()


async def test_drain_without_tasks_returns_immediately() -> None:
    await PostCommitTasks().drain(0)
