"""定时任务日志管理端只读接口的 HTTP E2E（主实例）：详情、分页（任务、状态、处理器名、时间条件）、beginTime 的
@DateTimeFormat 绑定、权限，以及 infra_job_log 忽略租户。

.NET 的任务调度与执行器尚未实现（Cron 方案待定，dotnet/AGENTS.md 第 9、12 节），本服务不会自己产生执行日志：
用例按执行器（Java JobLogServiceImpl#createJobLog、updateJobLogResultAsync）的写法直接写库，再经接口读取。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- JobLogController（get、page 都要 infra:job:query，page 带 @Valid）、JobLogRespVO 的字段顺序
- JobLogMapper#selectPage（job_id、status 相等，handler_name 模糊，begin_time 不早于、end_time 不晚于，id 倒序）
- JobLogPageReqVO 的 beginTime、endTime：@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalDateTime，绑定行为按 Spring 6.2.19
  实跑（go/internal/framework/web/testdata/datetime_format_probe.tsv，与 e2e/go/test_infra_job.py 的 test_job_log_date_binding 相同）；
  错误文案的目标类型按字段的注解声明顺序带 @DateTimeFormat、@Schema（固定 Java 真实 Tomcat，JobLogJavaErrorsTest）
- JobLogDO 标注 @TenantIgnore
"""

import json
import os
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
    """目标类型按 JobLogPageReqVO 字段的注解声明顺序：先 @DateTimeFormat、后 @Schema（固定 Java 真实 Tomcat 实跑，见 JobLogJavaErrorsTest）。
    转换规则取自探针，探针 VO 的字段只有 @DateTimeFormat，所以探针文件里的文案没有 @Schema。"""
    return invalid(f"Failed to convert property value of type 'java.lang.String' to required type 'java.time.LocalDateTime' for property "
                   f"'{prop}'; Failed to convert from type [java.lang.String] to type "
                   f"[@org.springframework.format.annotation.DateTimeFormat @io.swagger.v3.oas.annotations.media.Schema "
                   f"java.time.LocalDateTime] for value [{value}]")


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


JAVA_CONTRACT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "job_log_java_9be291b8.json")
CONTRACT_DAY = "2025-02-03 "
# 与固定 Java 契约同一份种子（project_duibiao/server-family/test/多语言/Java-9be291b8-任务日志HTTP契约与PHP对照.md 的
# common_joblog_seed.py）：(id, job_id, handler_name, handler_param, execute_index, 开始, 结束, duration, status, result)
CONTRACT_ROWS = [(47000001, 71001, "fixedJobContractAlpha", None, 1, "09:00:00", None, None, 0, None),
                 (47000002, 71001, "fixedJobContractAlpha", "fixed=1", 2, "10:00:00", "10:00:02", 2000, 1, "完成"),
                 (47000003, 71002, "fixedJobContractBeta", "retry", 3, "11:00:00", "11:00:03", 3000, 2, "失败样本")]
CONTRACT_GETS = [("running", 47000001), ("success", 47000002), ("failure", 47000003), ("missing", 47000009)]
CONTRACT_PAGES = [("all", {}), ("p1", {"pageNo": 1, "pageSize": 1}), ("p2", {"pageNo": 2, "pageSize": 1}), ("p3", {"pageNo": 3, "pageSize": 1}),
                  ("beyond", {"pageNo": 4, "pageSize": 1}), ("jobA", {"jobId": 71001}), ("jobB", {"jobId": 71002}), ("jobMissing", {"jobId": 71003}),
                  ("s0", {"status": 0}), ("s1", {"status": 1}), ("s2", {"status": 2}), ("handlerLike", {"handlerName": "ContractAlp"}),
                  ("begin", {"beginTime": CONTRACT_DAY + "10:00:00"}), ("end", {"endTime": CONTRACT_DAY + "10:00:02"}),
                  ("beginEnd", {"beginTime": CONTRACT_DAY + "10:00:00", "endTime": CONTRACT_DAY + "10:00:02"}),
                  ("mixed", {"jobId": 71002, "status": 1}), ("early", {"endTime": CONTRACT_DAY + "09:00:00"})]


class JobLogJavaContractTest(unittest.TestCase):
    """固定 Java 9be291b8 真实 Tomcat 的 21 份完整响应（fixtures/job_log_java_9be291b8.json，与 PHP 对照用的同一份，服务时区 Asia/Shanghai）：
    同一份种子写库后，4 个 get 与 17 个 page 的 code、msg 与 data 逐个相等，data 按 JSON 文本比较（字段顺序、整数与 null 一致）。"""

    maxDiff = None

    def test_matches_java_responses(self):
        with open(JAVA_CONTRACT, encoding="utf-8") as f:
            expected = json.load(f)
        self.assertEqual(len(expected), len(CONTRACT_GETS) + len(CONTRACT_PAGES))

        def lit(value):
            return "NULL" if value is None else sql_string(value) if isinstance(value, str) else str(value)

        run_sql("DELETE FROM infra_job_log WHERE id IN (47000001, 47000002, 47000003, 47000009)")
        for log_id, job_id, handler, param, index, begin, end, duration, status, result in CONTRACT_ROWS:
            values = (log_id, job_id, handler, param, index, CONTRACT_DAY + begin, CONTRACT_DAY + end if end else None, duration, status, result,
                      CONTRACT_DAY + "12:00:00")
            run_sql("INSERT INTO infra_job_log (id, job_id, handler_name, handler_param, execute_index, begin_time, end_time, duration, status, "
                    "result, create_time) VALUES (" + ", ".join(map(lit, values)) + ")")
        actual = {}
        for key, log_id in CONTRACT_GETS:
            actual["get_" + key] = api("GET", "/infra/job-log/get", query={"id": log_id})
        for key, extra in CONTRACT_PAGES:
            actual["page_" + key] = api("GET", "/infra/job-log/page",
                                        query={"pageNo": 1, "pageSize": 10, "handlerName": "fixedJobContract", **extra})
        self.assertEqual(list(actual), list(expected))
        for key, want in expected.items():
            with self.subTest(key=key):
                got = actual[key]
                self.assertEqual((got["code"], got["msg"]), (want["code"], want["msg"]))
                self.assertEqual(json.dumps(got["data"], ensure_ascii=False), json.dumps(want["data"], ensure_ascii=False))


JAVA_ERRORS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "job_log_java_9be291b8_errors.json")
# 与夹具同序的请求（独立验收 c9279e7 的同入口七项：project_duibiao/server-family/test/dotnet/c9279e7-任务日志日期部署权限与SMTP.md）
JAVA_ERROR_REQUESTS = [("invalid-id", "get", {"id": "abc"}), ("negative-page", "page", {"pageNo": 0}), ("empty-size", "page", {"pageSize": 0}),
                       ("bad-begin", "page", {"beginTime": "2026-02-29T00:00"}), ("fraction", "page", {"endTime": "2026-01-02 04:00:00.1"}),
                       ("bad-status", "page", {"status": "ordinary-text"}), ("empty-result", "page", {"handlerName": "fixedNoneWithThisHandler"})]


class JobLogJavaErrorsTest(unittest.TestCase):
    """固定 Java 9be291b8 真实 Tomcat 对同一组请求的原始响应（fixtures/job_log_java_9be291b8_errors.json，Java 侧为专用 MySQL 与 Redis）：
    详情编号非数字、页码与条数越界、两个时间格式错误（目标类型带字段的 @DateTimeFormat、@Schema，按声明顺序）、状态非数字、空结果。
    code、msg 与 data 按键逐个相等。外层键的顺序不同（Java code、msg、data，.NET code、data、msg，统一响应的序列化顺序，见
    dotnet/AGENTS.md 第 4 节），只记进 [evidence]，不作为断言。"""

    maxDiff = None

    def test_matches_java_error_responses(self):
        with open(JAVA_ERRORS, encoding="utf-8") as f:
            expected = json.load(f)
        self.assertEqual([key for key, _, _ in JAVA_ERROR_REQUESTS], list(expected))
        for key, endpoint, query in JAVA_ERROR_REQUESTS:
            with self.subTest(key=key):
                got = api("GET", "/infra/job-log/" + endpoint, query=query)
                want = expected[key]
                self.assertEqual(sorted(got), sorted(want))
                self.assertEqual((got["code"], got["msg"]), (want["code"], want["msg"]))
                self.assertEqual(json.dumps(got["data"], ensure_ascii=False), json.dumps(want["data"], ensure_ascii=False))
                print(f"[evidence] job-log java-error {key}: code={got['code']} keys .NET={','.join(got)} Java={','.join(want)}")


if __name__ == "__main__":
    unittest.main()
