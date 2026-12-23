"""操作日志的差异文案（mzt-biz-log 默认模板，与 Go operatelog 的用例一致）与提交后写入。"""

import asyncio
from collections.abc import Sequence

import pytest

from app.framework.operatelog import Diff, OperateRecord, OperateRequest, PostCommitLogWriter, dispatch
from app.framework.tasks import PostCommitTasks


def test_diff_formats_like_mzt() -> None:
    diff = (
        Diff()
        .scalar("name", "角色名称", "a", "b")
        .scalar("code", "角色标志", "x", "x")
        .scalar("remark", "备注", "旧", None)
        .scalar("sort", "显示顺序", None, "3")
        .scalar_shown("deptId", "部门", "1", "2", "研发", "测试")
        .collection("postIds", "岗位", ["董事长", "CEO"], ["员工"])
    )
    assert diff.text() == (
        "【部门】从【研发】修改为【测试】；【角色名称】从【a】修改为【b】；【岗位】添加了【董事长，CEO】删除了【员工】；"
        "删除了【备注】：【旧】；【显示顺序】从【空】修改为【3】"
    )
    # 集合元素解析后都是空串时按空内容处理，不输出该字段
    assert Diff().collection("postIds", "岗位", [""], []).text() == ""
    assert Diff().collection("postIds", "岗位", ["", ""], []).text() == "【岗位】添加了【，】"


class Recorder:
    def __init__(self, fail: bool = False, gate: asyncio.Event | None = None) -> None:
        self.calls: list[tuple[int, OperateRequest, Sequence[OperateRecord]]] = []
        self.fail = fail
        self.gate = gate
        self.started = asyncio.Event()

    async def create_operate_logs(
        self, tenant_id: int, request: OperateRequest, records: Sequence[OperateRecord]
    ) -> None:
        self.started.set()
        if self.gate is not None:
            await self.gate.wait()
        if self.fail:
            raise RuntimeError("写入失败")
        self.calls.append((tenant_id, request, records))


def request(user_id: int | None) -> OperateRequest:
    return OperateRequest(user_id, 2, "POST", "/admin-api/system/role/create", "127.0.0.1", "ua")


RECORD = OperateRecord("SYSTEM 角色", "创建角色", 1, "创建了角色【a】")


@pytest.mark.asyncio
async def test_dispatch_skips_anonymous_and_missing_tenant() -> None:
    writer = Recorder()
    await dispatch(writer, 1, request(None), RECORD)
    await dispatch(writer, None, request(7), RECORD)
    await dispatch(writer, 1, request(7))
    assert writer.calls == []
    await dispatch(writer, 1, request(7), RECORD)
    assert writer.calls == [(1, request(7), (RECORD,))]


@pytest.mark.asyncio
async def test_dispatch_failure_is_only_logged(caplog: pytest.LogCaptureFixture) -> None:
    await dispatch(Recorder(fail=True), 1, request(7), RECORD)
    assert "写入操作日志失败" in caplog.text


async def test_post_commit_writer_survives_caller_cancel_and_drains() -> None:
    # 提交后请求被取消：写入照常执行一次；停机排空时等它结束
    gate = asyncio.Event()
    inner, tasks = Recorder(gate=gate), PostCommitTasks()
    caller = asyncio.create_task(dispatch(PostCommitLogWriter(inner, tasks), 1, request(7), RECORD))
    await inner.started.wait()
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller
    assert tasks.pending_count == 1
    asyncio.get_running_loop().call_later(0.05, gate.set)
    await tasks.drain(5)
    assert inner.calls == [(1, request(7), (RECORD,))]
    assert tasks.pending_count == 0


async def test_post_commit_writer_failure_after_cancel_is_only_logged(caplog: pytest.LogCaptureFixture) -> None:
    gate = asyncio.Event()
    inner, tasks = Recorder(fail=True, gate=gate), PostCommitTasks()
    caller = asyncio.create_task(dispatch(PostCommitLogWriter(inner, tasks), 1, request(7), RECORD))
    await inner.started.wait()
    caller.cancel()
    gate.set()
    await tasks.drain(5)
    assert "写入操作日志失败" in caplog.text
    # 写入失败也不向未取消的调用方抛出
    gate2 = asyncio.Event()
    gate2.set()
    await dispatch(PostCommitLogWriter(Recorder(fail=True, gate=gate2), tasks), 1, request(7), RECORD)


async def test_post_commit_writer_isolates_records(caplog: pytest.LogCaptureFixture) -> None:
    """创建租户一次写角色、用户两条日志：前一条写入失败（如超出列宽），后一条照常写入，同 Java。"""
    other = OperateRecord("SYSTEM 用户", "创建用户", 2, "创建了用户【b】")

    class FailFirst(Recorder):
        async def create_operate_logs(
            self, tenant_id: int, request: OperateRequest, records: Sequence[OperateRecord]
        ) -> None:
            if RECORD in records:
                raise RuntimeError("超出列宽")
            await super().create_operate_logs(tenant_id, request, records)

    inner = FailFirst()
    await dispatch(PostCommitLogWriter(inner, PostCommitTasks()), 1, request(7), RECORD, other)
    assert inner.calls == [(1, request(7), (other,))]
    assert caplog.text.count("写入操作日志失败") == 1
