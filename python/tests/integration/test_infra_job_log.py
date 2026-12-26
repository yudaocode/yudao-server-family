"""定时任务日志管理端（/infra/job-log/get、/page）的真库集成：MySQL 与 PostgreSQL 都运行。

Python 还没有调度器与执行器，日志行按 Java JobLogServiceImpl 的写法直接写库：createJobLog 插入运行中（status 0，
end_time、duration 为 NULL，result 取列默认值 ''，执行器线程没有登录用户、creator 为 ''），updateJobLogResultAsync
再按 id 更新结束时间、时长、状态（1 成功、2 失败）与结果。断言来源：Java JobLogController、JobLogMapper#selectPage、
JobLogPageReqVO、JobLogRespVO（9be291b8）。

覆盖：详情的字段顺序与毫秒时间戳，不存在与逻辑删除为 null，缺参与类型错误；分页按任务编号、处理器名模糊、开始时间
不早于、结束时间不晚于（结束时间为 NULL 的行不命中）、状态筛选，id 倒序与分页总数；时间参数的 `yyyy-MM-dd HH:mm:ss`、
ISO 回退（小写 t）、空白与报错文案；@TenantIgnore（另一租户看到同一批日志）；权限码、参数先于权限与未登录。
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from typing import Any

import pytest

from .conftest import SHANGHAI, Env
from .test_system_admin import FORBIDDEN, error, granted_user, ok, super_admin

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]

FIELDS = [
    "id",
    "jobId",
    "handlerName",
    "handlerParam",
    "executeIndex",
    "beginTime",
    "endTime",
    "duration",
    "status",
    "result",
    "createTime",
]


def millis(value: datetime) -> int:
    return int(value.replace(tzinfo=SHANGHAI).timestamp() * 1000)


def ids(page: dict[str, Any]) -> list[int]:
    assert page["code"] == 0, page
    return [item["id"] for item in page["data"]["list"]]


def time_error(name: str, value: str, source: str = "java.lang.String") -> dict[str, Any]:
    return error(
        400,
        f"请求参数不正确:Failed to convert property value of type '{source}' to required type "
        f"'java.time.LocalDateTime' for property '{name}'; Failed to convert from type [java.lang.String] to type "
        "[@org.springframework.format.annotation.DateTimeFormat @io.swagger.v3.oas.annotations.media.Schema "
        f"java.time.LocalDateTime] for value [{value}]",
    )


async def create_job_log(
    env: Env, job_id: int, handler: str, param: str | None, index: int, begin: datetime, created: datetime
) -> int:
    """JobLogServiceImpl#createJobLog：status 运行中，其余列取默认值。"""
    return await env.insert(
        "INSERT INTO infra_job_log (job_id, handler_name, handler_param, execute_index, begin_time, status,"
        " create_time, update_time) VALUES (:job, :handler, :param, :idx, :begin, 0, :created, :created)",
        job=job_id,
        handler=handler,
        param=param,
        idx=index,
        begin=begin,
        created=created,
    )


async def finish_job_log(env: Env, log_id: int, end: datetime, duration: int, success: bool, result: str) -> None:
    """JobLogServiceImpl#updateJobLogResultAsync（updateById 带 deleted = 0）。"""
    await env.sql(
        "UPDATE infra_job_log SET end_time = :end, duration = :duration, status = :status, result = :result,"
        " update_time = :end WHERE id = :id AND deleted = 0",
        end=end,
        duration=duration,
        status=1 if success else 2,
        result=result,
        id=log_id,
    )


async def test_job_log_get_and_page(env: Env) -> None:
    admin = await super_admin(env)
    job_id = 9_000_000_000 + secrets.randbelow(1_000_000_000)
    handler = "itJob" + secrets.token_hex(4)
    start = datetime(2026, 3, 4, 5, 6)

    def at(seconds: int) -> datetime:
        return start + timedelta(seconds=seconds)

    first = await create_job_log(env, job_id, handler + "Alpha", "p=1", 1, at(0), at(0))
    await finish_job_log(env, first, at(2), 2000, True, "执行成功")
    second = await create_job_log(env, job_id, handler + "Beta", None, 1, at(60), at(60))
    await finish_job_log(env, second, at(65), 5000, False, "java.lang.RuntimeException: 失败")
    running = await create_job_log(env, job_id, handler + "Alpha", "p=2", 2, at(120), at(120))
    deleted = await create_job_log(env, job_id, handler + "Alpha", "p=3", 1, at(180), at(180))
    await env.sql("UPDATE infra_job_log SET deleted = 1 WHERE id = :id", id=deleted)
    other_job = await create_job_log(env, job_id + 1, handler + "Alpha", None, 1, at(240), at(240))

    # 详情：JobLogRespVO 的字段顺序，时间为毫秒时间戳；运行中的行 end_time、duration 为 null，result 为列默认值 ''
    got = await admin.call("GET", "/infra/job-log/get", id=first)
    assert got["code"] == 0 and list(got["data"]) == FIELDS
    assert got["data"] == {
        "id": first,
        "jobId": job_id,
        "handlerName": handler + "Alpha",
        "handlerParam": "p=1",
        "executeIndex": 1,
        "beginTime": millis(at(0)),
        "endTime": millis(at(2)),
        "duration": 2000,
        "status": 1,
        "result": "执行成功",
        "createTime": millis(at(0)),
    }
    data = (await admin.call("GET", "/infra/job-log/get", id=running))["data"]
    assert (data["endTime"], data["duration"], data["status"], data["result"], data["executeIndex"]) == (
        None,
        None,
        0,
        env.empty,
        2,
    )
    assert (await admin.call("GET", "/infra/job-log/get", id=second))["data"]["handlerParam"] is None
    assert await admin.call("GET", "/infra/job-log/get", id=deleted) == ok(None)
    assert await admin.call("GET", "/infra/job-log/get", id=999_999_999_999) == ok(None)
    assert await admin.call("GET", "/infra/job-log/get") == error(400, "请求参数缺失:id")
    assert (await admin.call("GET", "/infra/job-log/get", id="x"))["code"] == 400

    # 分页：任务编号相等、id 倒序，逻辑删除的行不出现
    page = "/infra/job-log/page"
    assert ids(await admin.call("GET", page, jobId=job_id)) == [running, second, first]
    assert ids(await admin.call("GET", page, handlerName=handler)) == [other_job, running, second, first]
    assert ids(await admin.call("GET", page, handlerName=handler + "Beta")) == [second]
    assert ids(await admin.call("GET", page, jobId=job_id, status=0)) == [running]
    assert ids(await admin.call("GET", page, jobId=job_id, status=2)) == [second]
    paged = (await admin.call("GET", page, jobId=job_id, pageNo=2, pageSize=2))["data"]
    assert (paged["total"], [item["id"] for item in paged["list"]]) == (3, [first])
    assert list(paged["list"][0]) == FIELDS

    # beginTime：begin_time 不早于；endTime：end_time 不晚于，end_time 为 NULL 的运行中行不命中
    assert ids(await admin.call("GET", page, jobId=job_id, beginTime="2026-03-04 05:07:00")) == [running, second]
    assert ids(await admin.call("GET", page, jobId=job_id, endTime="2026-03-04 05:07:05")) == [second, first]
    assert ids(await admin.call("GET", page, jobId=job_id, endTime="2026-03-04 05:07:04")) == [first]
    both = {"beginTime": "2026-03-04 05:07:00", "endTime": "2026-03-04 05:08:00"}
    assert ids(await admin.call("GET", page, jobId=job_id, **both)) == [second]
    # ISO 回退（`T` 不区分大小写、秒可省略），空白为 null，多个值取第一个
    assert ids(await admin.call("GET", page, jobId=job_id, beginTime="2026-03-04t05:07")) == [running, second]
    assert ids(await admin.call("GET", page, jobId=job_id, beginTime="2026-03-04T05:07:00.5")) == [running]
    assert ids(await admin.call("GET", page, jobId=job_id, beginTime=" ", endTime="")) == [running, second, first]
    multi = await admin.call("GET", page, jobId=job_id, beginTime=["2026-03-04 05:08:00", "bad"])
    assert ids(multi) == [running]

    # 报错文案同 Spring 6.2.19 DataBinder（不去首尾空白，`yyyy-MM-dd HH:mm` 不认）
    assert await admin.call("GET", page, beginTime="2026-03-04 05:07") == time_error("beginTime", "2026-03-04 05:07")
    assert await admin.call("GET", page, endTime=" 2026-03-04 05:07:00") == time_error(
        "endTime", " 2026-03-04 05:07:00"
    )
    assert await admin.call("GET", page, beginTime=["bad", "x"]) == time_error("beginTime", "bad", "java.lang.String[]")
    assert (await admin.call("GET", page, jobId="x"))["code"] == 400
    assert (await admin.call("GET", page, status="x"))["code"] == 400
    assert await admin.call("GET", page, pageSize=201) == error(400, "请求参数不正确:每页条数最大值为 200")

    # 纳秒：Connector/J、pgjdbc 绑定 LocalDateTime 时四舍五入到微秒（第 7 位 ≥5 进位到下一秒）
    assert ids(await admin.call("GET", page, jobId=job_id, endTime="2026-03-04T05:07:04.9999995")) == [second, first]
    assert ids(await admin.call("GET", page, jobId=job_id, endTime="2026-03-04T05:07:04.9999994")) == [first]
    assert ids(await admin.call("GET", page, jobId=job_id, beginTime="2026-03-04T05:06:59.9999995")) == [
        running,
        second,
    ]
    # `!` 默认值、`_` 标记、`[]` 空索引只在没有原参数时生效（Spring 6.2.19 实跑，fixtures/query_object_bind_probe.tsv）
    every = [running, second, first]
    fallback = {"!beginTime": "2026-03-04 05:07:00"}
    assert ids(await admin.call("GET", page, jobId=job_id, **fallback)) == [running, second]
    assert ids(await admin.call("GET", page, jobId=job_id, **fallback, beginTime="")) == every
    assert ids(await admin.call("GET", page, **{"!jobId": job_id, "!status": 2})) == [second]
    assert ids(await admin.call("GET", page, jobId=job_id, **{"_status": "1"})) == every
    assert ids(await admin.call("GET", page, **{"jobId[]": job_id, "status[]": 0})) == [running]
    # String 为 null 时嵌套路径新建空串，不加筛选
    assert ids(await admin.call("GET", page, jobId=job_id, **{"handlerName.x": "1"})) == every
    assert await admin.call("GET", page, **{"_pageNo": "1"}) == error(400, "请求参数不正确:页码不能为空")
    assert await admin.call("GET", page, **{"!pageSize": ""}) == error(400, "请求参数不正确:每页条数不能为空")
    # 追加的默认值排在原参数之后、空索引之前
    assert await admin.call("GET", page, **{"!beginTime": "bad", "endTime[]": "bad"}) == time_error("beginTime", "bad")
    assert await admin.call("GET", page, **{"beginTime[]": "bad", "endTime": "bad"}) == time_error("endTime", "bad")
    # 第一个值转换失败时按逗号连接后的整串报错
    assert await admin.call("GET", page, jobId=["abc", "1"]) == error(
        400,
        "请求参数不正确:Failed to convert property value of type 'java.lang.String[]' to required type "
        "'java.lang.Long' for property 'jobId'; For input string: \"abc,1\"",
    )
    # 标量字段的下标、字段为 null 时的嵌套路径：BeanWrapper 抛非绑定异常，按系统异常
    system_error = error(500, "系统异常")
    assert await admin.call("GET", page, **{"beginTime[0]": "2026-03-04 05:07:00"}) == system_error
    assert await admin.call("GET", page, jobId=job_id, **{"status[0]": 1}) == system_error
    assert await admin.call("GET", page, **{"jobId.x": "1"}) == system_error

    # JobLogDO 标注 @TenantIgnore：另一租户看到同一批日志
    other = await super_admin(env)
    assert (await other.call("GET", "/infra/job-log/get", id=first))["data"]["id"] == first
    assert ids(await other.call("GET", page, jobId=job_id)) == [running, second, first]


async def test_job_log_permission(env: Env) -> None:
    admin = await super_admin(env)
    plain = await granted_user(env, admin.tenant_id, ("system:dept:query",))
    assert await plain.call("GET", "/infra/job-log/page") == FORBIDDEN
    assert await plain.call("GET", "/infra/job-log/get", id=1) == FORBIDDEN
    # 参数绑定先于 @PreAuthorize
    assert await plain.call("GET", "/infra/job-log/get") == error(400, "请求参数缺失:id")
    assert await plain.call("GET", "/infra/job-log/page", beginTime="bad") == time_error("beginTime", "bad")
    granted = await granted_user(env, admin.tenant_id, ("infra:job:query",))
    assert (await granted.call("GET", "/infra/job-log/page"))["code"] == 0
    assert await granted.call("GET", "/infra/job-log/get", id=999_999_999_999) == ok(None)
    anonymous = await env.client.get("/admin-api/infra/job-log/page", headers={"tenant-id": str(admin.tenant_id)})
    assert anonymous.json() == {"code": 401, "data": None, "msg": "账号未登录"}
