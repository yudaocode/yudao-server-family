"""framework.tasks.PostCommitTasks：提交后的任务不随调用方取消，停机时有界等待，超时取消。"""

import asyncio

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
