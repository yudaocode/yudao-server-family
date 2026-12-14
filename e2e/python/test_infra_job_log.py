"""Infra 定时任务日志的 HTTP E2E：/admin-api/infra/job-log/get、/page 读取本轮库里已有的日志行。

Python 还没有调度器与执行器（python/AGENTS.md 第 9 节「调度」），不会自己写 infra_job_log；日志行按 Java
JobLogServiceImpl#createJobLog（运行中，status 0）与 updateJobLogResultAsync（结束时间、时长、状态、结果）的写法用 SQL
写入本轮库，再经起好的服务查询。断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：JobLogController
（权限 infra:job:query）、JobLogMapper#selectPage、JobLogRespVO（字段顺序）。筛选与报错的细节在真库集成
python/tests/integration/test_infra_job_log.py。
"""

import datetime
import secrets
import unittest
import zoneinfo

from e2e_support import create_tenant, request, run_sql, sql_string
from test_auth_login import UNAUTHORIZED
from test_system_admin import FORBIDDEN, api, granted_user, login_token, ok

ZONE = zoneinfo.ZoneInfo("Asia/Shanghai")  # 服务默认时区（YUDAO_TIME_ZONE）
FIELDS = ["id", "jobId", "handlerName", "handlerParam", "executeIndex", "beginTime", "endTime", "duration", "status",
          "result", "createTime"]


def millis(text):
    value = datetime.datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=ZONE)
    return int(value.timestamp() * 1000)


def create_job_log(job_id, handler, param, begin):
    param_sql = "NULL" if param is None else sql_string(param)
    return int(run_sql(
        "INSERT INTO infra_job_log (job_id, handler_name, handler_param, execute_index, begin_time, status, create_time,"
        f" update_time) VALUES ({job_id}, {sql_string(handler)}, {param_sql}, 1, '{begin}', 0, '{begin}', '{begin}');"
        " SELECT LAST_INSERT_ID();")[-1][0])


def finish_job_log(log_id, end, duration, status, result):
    run_sql(f"UPDATE infra_job_log SET end_time = '{end}', duration = {duration}, status = {status},"
            f" result = {sql_string(result)}, update_time = '{end}' WHERE id = {log_id} AND deleted = 0;")


class JobLogTest(unittest.TestCase):
    maxDiff = None

    def test_get_and_page_existing_logs(self):
        job_id = 9_000_000_000 + secrets.randbelow(1_000_000_000)
        handler = "e2eJob" + secrets.token_hex(4)
        first = create_job_log(job_id, handler, "p=1", "2026-03-04 05:06:00")
        finish_job_log(first, "2026-03-04 05:06:02", 2000, 1, "执行成功")
        second = create_job_log(job_id, handler, None, "2026-03-04 05:07:00")
        finish_job_log(second, "2026-03-04 05:07:05", 5000, 2, "java.lang.RuntimeException: 失败")
        running = create_job_log(job_id, handler, "p=2", "2026-03-04 05:08:00")

        body = api("GET", "/infra/job-log/get", query={"id": first})
        self.assertEqual(body["code"], 0, body)
        self.assertEqual(list(body["data"]), FIELDS)
        self.assertEqual(body["data"], {
            "id": first, "jobId": job_id, "handlerName": handler, "handlerParam": "p=1", "executeIndex": 1,
            "beginTime": millis("2026-03-04 05:06:00"), "endTime": millis("2026-03-04 05:06:02"), "duration": 2000,
            "status": 1, "result": "执行成功", "createTime": millis("2026-03-04 05:06:00"),
        })
        data = api("GET", "/infra/job-log/get", query={"id": running})["data"]
        self.assertEqual((data["endTime"], data["duration"], data["status"], data["result"]), (None, None, 0, ""))
        self.assertEqual(api("GET", "/infra/job-log/get", query={"id": 999_999_999_999}), ok(None))

        def ids(**query):
            page = api("GET", "/infra/job-log/page", query={"jobId": job_id, **query})
            self.assertEqual(page["code"], 0, page)
            return page["data"]["total"], [item["id"] for item in page["data"]["list"]]

        self.assertEqual(ids(), (3, [running, second, first]))
        self.assertEqual(ids(status=2), (1, [second]))
        self.assertEqual(ids(handlerName=handler[2:]), (3, [running, second, first]))
        self.assertEqual(ids(beginTime="2026-03-04 05:07:00"), (2, [running, second]))
        self.assertEqual(ids(endTime="2026-03-04T05:07:04"), (1, [first]))
        self.assertEqual(ids(pageNo=2, pageSize=2), (3, [first]))

    def test_permission(self):
        tenant_id = create_tenant("e2e-joblog-" + secrets.token_hex(4))
        _, _, username, password = granted_user(tenant_id, ["system:dept:query"])
        token = login_token(tenant_id, username, password)
        self.assertEqual(api("GET", "/infra/job-log/page", token=token, tenant_id=tenant_id), FORBIDDEN)
        _, _, username, password = granted_user(tenant_id, ["infra:job:query"])
        token = login_token(tenant_id, username, password)
        self.assertEqual(api("GET", "/infra/job-log/page", token=token, tenant_id=tenant_id)["code"], 0)
        anonymous = request("GET", "/admin-api/infra/job-log/page", headers={"tenant-id": str(tenant_id)})
        self.assertEqual(anonymous, UNAUTHORIZED)


if __name__ == "__main__":
    unittest.main()
