"""共享数据库和 Redis 的两台服务，同一计划只执行一次，手动触发独立。"""

import os
import time
import unittest

from e2e_support import redis_get, request, server_env
from test_auth_login import login
from test_infra_push_and_jobs import headers_of
from test_job_binding import call, freed_handlers
from test_job_schedule import create_job, job_logs, one_shot_cron, soft_delete, wait_logs
from test_system_admin import ok


@unittest.skipUnless(server_env().get("YUDAO_JOB_CLUSTER_ENABLE") == "true", "仅集群调度组")
class JobClusterTest(unittest.TestCase):
    def test_one_fire_and_manual_trigger(self):
        second = os.environ["E2E_BASE_URL_2"]
        self.assertNotEqual(second, os.environ["E2E_BASE_URL"])
        headers = headers_of(login()["data"]["accessToken"])
        with freed_handlers("accessLogCleanJob"):
            cron = one_shot_cron(9)
            job_id = create_job(cronExpression=cron)
            try:
                self.assertEqual(request("POST", "/admin-api/infra/job/sync", headers=headers,
                                         base_url=second), ok(True))
                key = f"job:{{accessLogCleanJob}}:{job_id}:last"
                logs = wait_logs(job_id, lambda rows: rows and rows[0]["ended"], timeout=17)
                self.assertTrue(logs, "未产生执行日志")
                claimed = redis_get(key)
                self.assertIsNotNone(claimed, "未在 Redis 中认领计划")
                self.assertEqual(int(claimed) % 60, int(cron.split()[0]))
                # 覆盖 5 秒迟到窗口，确保释放执行锁后不会重复执行。
                time.sleep(6)
                self.assertEqual([row["status"] for row in job_logs(job_id)], [1])
                self.assertEqual(call("PUT", "/infra/job/trigger", id=job_id), ok(True))
                logs = wait_logs(job_id, lambda rows: len(rows) >= 2 and rows[-1]["ended"])
                self.assertEqual([row["status"] for row in logs], [1, 1])
                self.assertEqual(redis_get(key), claimed)
            finally:
                soft_delete(job_id)
