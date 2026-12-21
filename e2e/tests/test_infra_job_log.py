"""定时任务日志管理端只读接口的 HTTP E2E（主实例）：详情、分页（任务、状态、处理器名、时间条件）、beginTime 的
@DateTimeFormat 绑定、权限，以及 infra_job_log 忽略租户。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- JobLogController（get、page 都要 infra:job:query，page 带 @Valid）、JobLogRespVO 的字段顺序
- JobLogMapper#selectPage（job_id、status 相等，handler_name 模糊，begin_time 不早于、end_time 不晚于，id 倒序）
- JobLogPageReqVO 的 beginTime、endTime：@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalDateTime，绑定行为按 Spring 6.2.19
  实跑（go/internal/framework/web/testdata/datetime_format_probe.tsv，与 e2e/tests/test_infra_job.py 的 test_job_log_date_binding 相同）；
  错误文案的目标类型按字段的注解声明顺序带 @DateTimeFormat、@Schema（固定 Java 真实 Tomcat，JobLogJavaErrorsTest）
- JobLogDO 标注 @TenantIgnore
"""

import datetime
import json
import os
import secrets
import unittest
import zoneinfo

from e2e_support import create_tenant, request, run_sql, sql_string
from job_log_contract import CONTRACT_DAY, CONTRACT_GETS, CONTRACT_PAGES, CONTRACT_ROWS, JAVA_CONTRACT
from test_auth_login import UNAUTHORIZED
from test_system_admin import FORBIDDEN, api, granted_user, invalid, login_token, ok, tag

FIELDS = ["id", "jobId", "handlerName", "handlerParam", "executeIndex", "beginTime", "endTime", "duration", "status", "result",
          "createTime"]


ZONE = zoneinfo.ZoneInfo("Asia/Shanghai")  # 服务默认时区（YUDAO_TIME_ZONE）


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
        self.assertCountEqual(list(data), FIELDS)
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
        self.assertCountEqual(list(body["data"]), FIELDS)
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


class JobLogJavaContractTest(unittest.TestCase):
    """固定 Java 9be291b8 真实 Tomcat 的 21 份完整响应（e2e/support/fixtures/job_log_java_9be291b8.json，与 PHP 对照用的同一份，服务时区 Asia/Shanghai）：
    同一份种子写库后，4 个 get 与 17 个 page 的 code、msg 与 data 逐个相等，data 忽略对象键序，保留数组顺序和 JSON 值类型。"""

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
        self.assertEqual(actual, expected)
        for key, want in expected.items():
            with self.subTest(key=key):
                got = actual[key]
                self.assertEqual((got["code"], got["msg"]), (want["code"], want["msg"]))
                # 对象键序无关，数组顺序和 JSON 类型（如 true 与 1）仍须一致。
                self.assertEqual(json.dumps(got["data"], sort_keys=True), json.dumps(want["data"], sort_keys=True))


JAVA_ERRORS = os.path.join(os.path.dirname(JAVA_CONTRACT), "job_log_java_9be291b8_errors.json")
# 与夹具同序的请求（独立验收 c9279e7 的同入口七项：project_duibiao/server-family/test/dotnet/c9279e7-任务日志日期部署权限与SMTP.md）
JAVA_ERROR_REQUESTS = [("invalid-id", "get", {"id": "abc"}), ("negative-page", "page", {"pageNo": 0}), ("empty-size", "page", {"pageSize": 0}),
                       ("bad-begin", "page", {"beginTime": "2026-02-29T00:00"}), ("fraction", "page", {"endTime": "2026-01-02 04:00:00.1"}),
                       ("bad-status", "page", {"status": "ordinary-text"}), ("empty-result", "page", {"handlerName": "fixedNoneWithThisHandler"})]


class JobLogJavaErrorsTest(unittest.TestCase):
    """固定 Java 9be291b8 真实 Tomcat 对同一组请求的原始响应（e2e/support/fixtures/job_log_java_9be291b8_errors.json，Java 侧为专用 MySQL 与 Redis）：
    详情编号非数字、页码与条数越界、两个时间格式错误（目标类型带字段的 @DateTimeFormat、@Schema，按声明顺序）、状态非数字、空结果。
    code、msg 与 data 按键逐个相等。外层键的顺序只记进 [evidence]，不作为断言。"""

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
                # 对象键序无关，数组顺序和 JSON 类型（如 true 与 1）仍须一致。
                self.assertEqual(json.dumps(got["data"], sort_keys=True), json.dumps(want["data"], sort_keys=True))
                print(f"[evidence] job-log java-error {key}: code={got['code']} keys actual={','.join(got)} Java={','.join(want)}")


if __name__ == "__main__":
    unittest.main()
