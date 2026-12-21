"""跨语言契约，Java 9be291b JobController#getJobNextTimes、JobServiceImpl 和 NoticeController#push。

暂停不影响按表达式预览。Quartz 的 L、#、W 日历语义用标准库独立求值。
公告投递通过两种真实连接观察，不依赖发送方使用的中间件。
"""
import calendar
import datetime
import json
import unittest

from e2e_support import create_tenant
from job_fixtures import CRON_INVALID, ONLY_NORMAL, SERVER_ZONE, call, job_body
from sse_support import Stream, data_of
from test_infra_sse import SSE_ENABLED, connected_id, event_frame
from test_system_admin import SYSTEM_ERROR, api, ok, tag
from ws_support import connect, new_admin, websocket_enabled


class JobPreviewTest(unittest.TestCase):
    def create(self, cron):
        result = call("POST", "/infra/job/create", job_body(cronExpression=cron))
        self.assertEqual(result["code"], 0, result)
        job_id = result["data"]
        self.addCleanup(self.delete_job, job_id)
        return job_id

    def delete_job(self, job_id):
        self.assertEqual(call("DELETE", "/infra/job/delete", id=job_id), ok(True))

    def preview(self, cron):
        job_id = self.create(cron)
        self.assertEqual(call("PUT", "/infra/job/update-status", id=job_id, status=2), ok(True))
        times = call("GET", "/infra/job/get_next_times", id=job_id, count=14)
        self.assertEqual(times["code"], 0, times)
        dates = [datetime.datetime.fromtimestamp(t / 1000, SERVER_ZONE) for t in times["data"]]
        self.assertEqual(len(dates), 14)
        self.assertEqual({t.time() for t in dates}, {datetime.time(12, 34, 56)})
        months = [d.year * 12 + d.month for d in dates]
        self.assertEqual(months, list(range(months[0], months[0] + 14)))
        return dates

    def test_last_day_including_february(self):
        for d in self.preview("56 34 12 L * ?"):
            self.assertEqual(d.day, calendar.monthrange(d.year, d.month)[1])

    def test_second_monday(self):
        for d in self.preview("56 34 12 ? * MON#2"):
            self.assertEqual(d.weekday(), calendar.MONDAY)
            self.assertIn(d.day, range(8, 15))

    def test_nearest_weekday_does_not_cross_month(self):
        for d in self.preview("56 34 12 1W * ?"):
            weekday = d.replace(day=1).weekday()
            self.assertEqual(d.day, {calendar.SATURDAY: 3, calendar.SUNDAY: 2}.get(weekday, 1))

    def test_rejected_edits_preserve_persisted_definition(self):
        job_id = self.create("0 0 12 1 * ?")
        before = call("GET", "/infra/job/get", id=job_id)
        self.assertEqual(before["code"], 0, before)
        self.assertEqual(call("PUT", "/infra/job/update", job_body(id=job_id, name="无效修改",
                              cronExpression="bad", retryCount=3)), CRON_INVALID)
        self.assertEqual(call("GET", "/infra/job/get", id=job_id), before)
        self.assertEqual(call("PUT", "/infra/job/update-status", id=job_id, status=2), ok(True))
        paused = call("GET", "/infra/job/get", id=job_id)
        self.assertEqual(paused["data"]["status"], 2)
        self.assertEqual(call("PUT", "/infra/job/update", job_body(id=job_id, name="暂停时修改")), ONLY_NORMAL)
        self.assertEqual(call("GET", "/infra/job/get", id=job_id), paused)


@unittest.skipUnless(SSE_ENABLED and websocket_enabled(), "需要同时启用 SSE 和 WebSocket")
class NoticeTransportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tenant = create_tenant("transport-" + tag())
        _, cls.token, _ = new_admin(cls.tenant, "e2etr")

    def request(self, method, action, body=None, **query):
        return api(method, "/system/notice/" + action, token=self.token, tenant_id=self.tenant,
                   body=body, query=query or None)

    def create(self):
        result = self.request("POST", "create", {"title": tag(), "type": 1, "content": "公告正文", "status": 0})
        self.assertEqual(result["code"], 0, result)
        return result["data"]

    def test_simultaneous_connections_receive_only_selected_transport(self):
        ws = connect(self.token)
        self.addCleanup(ws.close)
        stream = Stream(self.token)
        self.addCleanup(stream.close)
        connected_id(self, stream)
        # 两个不同 ID 交错发送，使用后续消息作为界标，不靠 sleep 判断漏投或串投。
        for _ in range(2):
            sse_id, ws_id = self.create(), self.create()
            self.assertEqual(self.request("POST", "push", id=sse_id, transport="SSE"), ok(True))
            self.assertEqual(self.request("POST", "push", id=ws_id, transport="WEBSOCKET"), ok(True))
            frame = event_frame(stream)
            self.assertTrue(frame.startswith("event:notice-push\n"), frame)
            self.assertEqual(json.loads(data_of(frame)["content"])["id"], sse_id)
            message = json.loads(ws.recv())
            self.assertEqual(message["type"], "notice-push")
            self.assertEqual(json.loads(message["content"])["id"], ws_id)

    def test_deleted_notice_cannot_be_dispatched(self):
        notice = self.create()
        self.assertEqual(self.request("DELETE", "delete", id=notice), ok(True))
        for transport in ("SSE", "WEBSOCKET"):
            with self.subTest(transport=transport):
                self.assertEqual(self.request("POST", "push", id=notice, transport=transport), SYSTEM_ERROR)
