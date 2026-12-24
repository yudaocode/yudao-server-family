"""共享数据库和 Redis 的两台服务，同一计划只执行一次，手动触发独立，同名任务只能创建一个。"""

import os
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from e2e_support import redis_get, request, run_sql, server_env
from system_admin import root_token
from test_infra_push_and_jobs import headers_of
from test_job_binding import HANDLER_EXISTS, call, freed_handlers, job_body
from test_job_schedule import create_job, job_logs, one_shot_cron, soft_delete, wait_logs
from test_system_admin import ok


@unittest.skipUnless(server_env().get("YUDAO_JOB_CLUSTER_ENABLE") == "true", "仅集群调度组")
class JobClusterTest(unittest.TestCase):
    def test_one_fire_and_manual_trigger(self):
        second = os.environ["E2E_BASE_URL_2"]
        self.assertNotEqual(second, os.environ["E2E_BASE_URL"])
        headers = headers_of(root_token())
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

    def test_concurrent_create_same_handler(self):
        # Java JobServiceImpl.createJob 由 Quartz 的 JobKey（处理器名）挡住同名任务。两台服务各到达 4 个创建，合计只有一个
        # 成功，其余报处理器已存在，库里只留一行。
        urls = [os.environ["E2E_BASE_URL"], os.environ["E2E_BASE_URL_2"]]
        self.assertNotEqual(*urls)
        headers = headers_of(root_token())
        barrier = threading.Barrier(8)

        def create(i):
            barrier.wait(timeout=30)
            return request("POST", "/admin-api/infra/job/create", headers=headers, base_url=urls[i % 2], timeout=60,
                           body=job_body("errorLogCleanJob", name=f"e2e 双实例 {i}"))

        for _ in range(3):
            with freed_handlers("errorLogCleanJob"), ThreadPoolExecutor(8) as pool:
                results = list(pool.map(create, range(8)))
                self.assertEqual(len([r for r in results if r["code"] == 0]), 1, results)
                self.assertTrue(all(r == HANDLER_EXISTS for r in results if r["code"] != 0), results)
                self.assertEqual(run_sql("SELECT COUNT(*) FROM infra_job WHERE handler_name = 'errorLogCleanJob' "
                                         "AND deleted = 0;")[-1][0], "1")
