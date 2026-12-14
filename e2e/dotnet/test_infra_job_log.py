"""定时任务日志管理端只读接口的 HTTP E2E（主实例）：详情、分页（任务、状态、处理器名、时间条件）、beginTime 的
@DateTimeFormat 绑定、权限，以及 infra_job_log 忽略租户。

.NET 的任务调度与执行器尚未实现（Cron 方案待定，dotnet/AGENTS.md 第 9、12 节），本服务不会自己产生执行日志：
用例按执行器（Java JobLogServiceImpl#createJobLog、updateJobLogResultAsync）的写法直接写库，再经接口读取。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- JobLogController（get、page 都要 infra:job:query，page 带 @Valid）、JobLogRespVO 的字段顺序
- JobLogMapper#selectPage（job_id、status 相等，handler_name 模糊，begin_time 不早于、end_time 不晚于，id 倒序）
- JobLogPageReqVO 的 beginTime、endTime：@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalDateTime，绑定行为按 Spring 6.2.19
  实跑（go/internal/framework/web/testdata/datetime_format_probe.tsv，与 e2e/go/test_infra_job.py 的 test_job_log_date_binding 相同）
- JobLogDO 标注 @TenantIgnore
"""

import secrets
import unittest

from e2e_support import create_tenant, run_sql, sql_string
from test_system_admin import FORBIDDEN, api, granted_user, invalid, login_token, tag

FIELDS = ["id", "jobId", "handlerName", "handlerParam", "executeIndex", "beginTime", "endTime", "duration", "status", "result",
          "createTime"]


def insert_log(job_id, handler, param, index, begin, end, duration, status, result):
    """param、end、duration、result 传 SQL 字面量（含 NULL）。"""
    return int(run_sql("INSERT INTO infra_job_log (job_id, handler_name, handler_param, execute_index, begin_time, end_time, duration, "
                       f"status, result, creator, updater) VALUES ({job_id}, {sql_string(handler)}, {param}, {index}, '{begin}', {end}, "
                       f"{duration}, {status}, {result}, '', ''); SELECT LAST_INSERT_ID();")[-1][0])


def ids(body):
    assert body["code"] == 0, body
    return [row["id"] for row in body["data"]["list"]]


def type_error(prop, value):
    return invalid(f"Failed to convert property value of type 'java.lang.String' to required type 'java.time.LocalDateTime' for property "
                   f"'{prop}'; Failed to convert from type [java.lang.String] to type "
                   f"[@org.springframework.format.annotation.DateTimeFormat java.time.LocalDateTime] for value [{value}]")


class JobLogTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.tag = tag()
        cls.job_id = 920_000_000 + secrets.randbelow(1_000_000)
        cls.handler = "e2e" + cls.tag + "Job"
        cls.done = insert_log(cls.job_id, cls.handler, "'p1'", 1, "2026-01-02 03:00:00", "'2026-01-02 03:00:01'", 1000, 1, "'执行成功'")
        cls.running = insert_log(cls.job_id, cls.handler, "NULL", 2, "2026-01-02 04:00:00", "NULL", "NULL", 0, "''")
        cls.failed = insert_log(cls.job_id + 1, "e2e" + cls.tag + "Other", "'p2'", 1, "2026-01-03 05:00:00", "'2026-01-03 05:00:02'", 2000, 2,
                                "'失败原因'")
        print(f"[evidence] job-log ids done={cls.done} running={cls.running} failed={cls.failed} job_id={cls.job_id}")

    def page(self, **query):
        return api("GET", "/infra/job-log/page", query={"pageNo": 1, "pageSize": 10, **query})

    def test_get(self):
        body = api("GET", "/infra/job-log/get", query={"id": self.done})
        self.assertEqual(body["code"], 0, body)
        data = body["data"]
        self.assertEqual(list(data), FIELDS)
        self.assertEqual((data["id"], data["jobId"], data["handlerName"], data["handlerParam"], data["executeIndex"], data["duration"],
                          data["status"], data["result"]), (self.done, self.job_id, self.handler, "p1", 1, 1000, 1, "执行成功"))
        self.assertEqual(data["endTime"] - data["beginTime"], 1000)
        self.assertIsInstance(data["createTime"], int)

        data = api("GET", "/infra/job-log/get", query={"id": self.running})["data"]
        self.assertEqual((data["endTime"], data["duration"], data["handlerParam"], data["result"], data["status"]), (None, None, None, "", 0))
        self.assertEqual(api("GET", "/infra/job-log/get", query={"id": 999_999_999_999}), {"code": 0, "msg": "", "data": None})

    def test_page_filters(self):
        body = self.page(jobId=self.job_id)
        self.assertEqual(body["data"]["total"], 2, body)
        self.assertEqual(ids(body), [self.running, self.done])
        self.assertEqual(ids(self.page(jobId=self.job_id, status=1)), [self.done])
        self.assertEqual(ids(self.page(handlerName=self.tag)), [self.failed, self.running, self.done])
        self.assertEqual(ids(self.page(handlerName=self.tag + "Oth")), [self.failed])
        self.assertEqual(ids(self.page(handlerName=self.tag, beginTime="2026-01-02 04:00:00")), [self.failed, self.running])
        # 结束时间为 null 的日志不满足 endTime 条件
        self.assertEqual(ids(self.page(handlerName=self.tag, endTime="2026-01-02 03:00:01")), [self.done])
        self.assertEqual(ids(self.page(handlerName=self.tag, endTime="2099-01-01 00:00:00", status=0)), [])
        self.assertEqual(self.page(pageSize=0), invalid("每页条数最小值为 1"))

    def test_begin_time_binding(self):
        for value in ("2026-01-02t04:00:00", "2026-01-02T04:00", "2026-01-02T04:00:00.000000000"):
            with self.subTest(value=value):
                self.assertEqual(ids(self.page(handlerName=self.tag, beginTime=value)), [self.failed, self.running])
        for value in ("\u3000", " \t"):
            with self.subTest(value=value):
                self.assertEqual(ids(self.page(handlerName=self.tag, beginTime=value)), [self.failed, self.running, self.done])
        for value in (" 2026-01-02 04:00:00", "2026-01-02 04:00:00\u3000", "2026-01-02 04:00:00.1", "2026-01-02 04:00", "2026-02-29T00:00",
                      "2026-01-02T04:00:00.1234567891", "\u00a0", "\ufeff", "bad"):
            with self.subTest(value=value):
                self.assertEqual(self.page(beginTime=value), type_error("beginTime", value))

    def test_permission_and_tenant_ignore(self):
        _, _, username, password = granted_user(1, ["infra:job:update"])
        token = login_token(1, username, password)
        self.assertEqual(api("GET", "/infra/job-log/get", token=token, tenant_id=1, query={"id": self.done}), FORBIDDEN)
        self.assertEqual(api("GET", "/infra/job-log/page", token=token, tenant_id=1), FORBIDDEN)

        tenant_id = create_tenant("e2e-job-log-" + self.tag)
        _, _, username, password = granted_user(tenant_id, ["infra:job:query"])
        token = login_token(tenant_id, username, password)
        body = api("GET", "/infra/job-log/get", token=token, tenant_id=tenant_id, query={"id": self.failed})
        self.assertEqual(body["data"]["id"], self.failed, body)
        self.assertEqual(ids(api("GET", "/infra/job-log/page", token=token, tenant_id=tenant_id, query={"handlerName": self.tag})),
                         [self.failed, self.running, self.done])


if __name__ == "__main__":
    unittest.main()
