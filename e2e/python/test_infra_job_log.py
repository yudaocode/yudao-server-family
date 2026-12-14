"""Infra 定时任务日志的 HTTP E2E：/admin-api/infra/job-log/get、/page 读取本轮库里已有的日志行。

Python 还没有调度器与执行器（python/AGENTS.md 第 9 节「调度」），不会自己写 infra_job_log；日志行按 Java
JobLogServiceImpl#createJobLog（运行中，status 0）与 updateJobLogResultAsync（结束时间、时长、状态、结果）的写法用 SQL
写入本轮库，再经起好的服务查询。断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：JobLogController
（权限 infra:job:query）、JobLogMapper#selectPage、JobLogRespVO（字段顺序）。筛选与报错的细节在真库集成
python/tests/integration/test_infra_job_log.py。

test_java_fixed_contract 对照 Java 固定运行契约：fixtures/job_log_java_9be291b8.json 是 Java 9be291b8 在隔离
MySQL、Redis 里插入同样三条确定性日志后，4 次 get 与 17 次 page 的完整 HTTP 响应（种子与请求取自
project_duibiao/server-family/test/多语言/Java-9be291b8-任务日志HTTP契约与PHP对照.md），逐份整体比对。
"""

import datetime
import json
import os
import secrets
import unittest
import zoneinfo

from e2e_support import create_tenant, request, run_sql, sql_string
from test_auth_login import UNAUTHORIZED
from test_system_admin import FORBIDDEN, api, granted_user, login_token, ok

ZONE = zoneinfo.ZoneInfo("Asia/Shanghai")  # 服务默认时区（YUDAO_TIME_ZONE）
FIELDS = ["id", "jobId", "handlerName", "handlerParam", "executeIndex", "beginTime", "endTime", "duration", "status",
          "result", "createTime"]
JAVA_CONTRACT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "job_log_java_9be291b8.json")
# Java 契约的种子：(id, job_id, handler_name, handler_param, execute_index, begin, end, duration, status, result)，
# 日期均为 2025-02-03，create_time 统一 12:00:00；显式 ID 只在本轮一次性库里使用
CONTRACT_DAY = "2025-02-03 "
CONTRACT_ROWS = [
    (47000001, 71001, "fixedJobContractAlpha", None, 1, "09:00:00", None, None, 0, None),
    (47000002, 71001, "fixedJobContractAlpha", "fixed=1", 2, "10:00:00", "10:00:02", 2000, 1, "完成"),
    (47000003, 71002, "fixedJobContractBeta", "retry", 3, "11:00:00", "11:00:03", 3000, 2, "失败样本"),
]
CONTRACT_GETS = [("running", 47000001), ("success", 47000002), ("failure", 47000003), ("missing", 47000009)]
CONTRACT_PAGES = [
    ("all", {}), ("p1", {"pageNo": 1, "pageSize": 1}), ("p2", {"pageNo": 2, "pageSize": 1}),
    ("p3", {"pageNo": 3, "pageSize": 1}), ("beyond", {"pageNo": 4, "pageSize": 1}), ("jobA", {"jobId": 71001}),
    ("jobB", {"jobId": 71002}), ("jobMissing", {"jobId": 71003}), ("s0", {"status": 0}), ("s1", {"status": 1}),
    ("s2", {"status": 2}), ("handlerLike", {"handlerName": "ContractAlp"}),
    ("begin", {"beginTime": CONTRACT_DAY + "10:00:00"}), ("end", {"endTime": CONTRACT_DAY + "10:00:02"}),
    ("beginEnd", {"beginTime": CONTRACT_DAY + "10:00:00", "endTime": CONTRACT_DAY + "10:00:02"}),
    ("mixed", {"jobId": 71002, "status": 1}), ("early", {"endTime": CONTRACT_DAY + "09:00:00"}),
]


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

    def test_java_fixed_contract(self):
        def literal(value):
            if value is None:
                return "NULL"
            return sql_string(value) if isinstance(value, str) else str(value)

        run_sql("DELETE FROM infra_job_log WHERE id IN (" + ",".join(str(row[0]) for row in CONTRACT_ROWS) + ")")
        for log_id, job_id, handler, param, index, begin, end, duration, status, result in CONTRACT_ROWS:
            values = (log_id, job_id, handler, param, index, CONTRACT_DAY + begin, end and CONTRACT_DAY + end,
                      duration, status, result, CONTRACT_DAY + "12:00:00")
            run_sql("INSERT INTO infra_job_log (id, job_id, handler_name, handler_param, execute_index, begin_time,"
                    " end_time, duration, status, result, create_time) VALUES ("
                    + ", ".join(map(literal, values)) + ")")
        got = {}
        for key, log_id in CONTRACT_GETS:
            got["get_" + key] = api("GET", "/infra/job-log/get", query={"id": log_id})
        for key, option in CONTRACT_PAGES:
            query = {"pageNo": 1, "pageSize": 10, "handlerName": "fixedJobContract", **option}
            got["page_" + key] = api("GET", "/infra/job-log/page", query=query)
        with open(JAVA_CONTRACT, encoding="utf-8") as file:
            expected = json.load(file)
        self.assertEqual(list(got), list(expected))
        for key, body in expected.items():
            # 整份响应按值比对，每个 JobLogRespVO 再比键序。外壳的键序不比：Java 9be291b8 自 f88f8d2158 起
            # CommonResult 输出 code、msg、data，PageResult 输出 total、list；仓库共用约定与各语言仍是 code、data、msg
            # 与 list、total
            self.assertEqual(got[key], body, key)
            data, want = got[key]["data"], body["data"]
            if key.startswith("page_"):
                data, want = data["list"], want["list"]
            else:
                data, want = [data], [want]
            self.assertEqual([None if item is None else list(item) for item in data],
                             [None if item is None else list(item) for item in want], key)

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
