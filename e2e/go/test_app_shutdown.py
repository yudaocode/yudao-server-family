"""停止服务的顺序（普通 SIGTERM）：先停止接受定时任务的触发，再排空进行中的 HTTP 请求，最后等处理器结束、关库。

断言来源：Spring 按 SmartLifecycle 的阶段从高到低停止，SchedulerFactoryBean（Integer.MAX_VALUE，stop 调用 Quartz
standby）先于 WebServerGracefulShutdownLifecycle（Spring Boot 3.5.16 为 MAX_VALUE - 1024，javap 核对见
go/AGENTS.md 第 9 节）；Boot 默认优雅停机，进行中的请求照常完成。

用同样的白名单环境（run.sh 导出的 E2E_SERVER_*）在本轮专用库与 Redis 上另起一个临时实例：启动时它按库调度
开启且处理器已登记的任务（本用例直接写库的每秒任务，其它测试实例不调度它）；另一个 MySQL 会话锁住任务行，
让发给该实例的「改状态」请求阻塞在写库，此时发 SIGTERM。排空期间每秒任务不再写执行日志、进程不退出；放锁后
请求照常成功、写库提交，进程以 0 退出，日志按「停止接受触发 → HTTP 已排空 → 处理器已全部结束」的顺序出现。
"""

import os
import re
import signal
import subprocess
import threading
import time
import unittest

from e2e_support import env, request, root_admin, run_sql, server_env
from test_auth_login import bearer
from test_infra_job import RowLock, insert_job, job_logs, soft_delete, wait_blocked_update, wait_logs
from test_system_admin import ok, root_token, tag

STANDBY = "定时任务已停止接受触发"
DRAINED = "HTTP 请求已排空"
JOBS_STOPPED = "定时任务的处理器已全部结束"
TOKEN_CLEANED = "定时执行清理刷新令牌数量"  # tokenCleanJob 每次执行输出一行
DRAIN_TIMEOUT = 10  # app.Run 的 HTTP 排空时限（秒）


class ShutdownOrderTest(unittest.TestCase):
    maxDiff = None

    def start_instance(self, log_path):
        environment = {
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": env("E2E_RUN_DIR"), "LANG": os.environ.get("LANG", "C.UTF-8"),
            "YUDAO_DATABASE_URL": env("E2E_SERVER_DATABASE_URL"), "YUDAO_REDIS_URL": env("E2E_SERVER_REDIS_URL"),
            "YUDAO_SERVER_ADDR": "127.0.0.1:0", "YUDAO_LOG_LEVEL": "info",
            "YUDAO_SOCIAL_API_BASE_OVERRIDE": env("E2E_SOCIAL_FAKE_URL"),
            **server_env(), "YUDAO_CAPTCHA_TYPE": "blockPuzzle",
        }
        log = open(log_path, "wb")
        self.addCleanup(log.close)
        process = subprocess.Popen([env("E2E_SERVER_BIN")], env=environment, stdin=subprocess.DEVNULL, stdout=log,
                                   stderr=subprocess.STDOUT)
        self.addCleanup(self.kill, process)
        deadline = time.monotonic() + 30
        while True:
            with open(log_path, encoding="utf-8", errors="replace") as f:
                match = re.search(r"开始监听.*addr=(127\.0\.0\.1:\d+)", f.read())
            if match:
                base_url = "http://" + match.group(1)
                try:
                    if request("GET", "/admin-api/system/tenant/get-id-by-name?name=", base_url=base_url)["code"] == 0:
                        return process, base_url
                except OSError:
                    pass
            self.assertIsNone(process.poll(), "临时实例已退出")
            self.assertLess(time.monotonic(), deadline, "临时实例 30 秒内没有就绪")
            time.sleep(0.2)

    @staticmethod
    def kill(process):
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)

    @staticmethod
    def read(log_path):
        with open(log_path, encoding="utf-8", errors="replace") as f:
            return f.read()

    def test_sigterm_stops_scheduling_before_http_drain(self):
        log_path = os.path.join(env("E2E_RUN_DIR"), f"shutdown-{tag()}.log")
        run_sql("UPDATE infra_job SET deleted = 1 WHERE handler_name = 'tokenCleanJob';")
        ticking = insert_job("tokenCleanJob", 1, "* * * * * ?")  # 只有临时实例在启动时调度它
        blocked = insert_job("e2eMissing" + tag(), 2, "* * * * * ?")
        self.addCleanup(soft_delete, blocked)
        self.addCleanup(soft_delete, ticking)
        process, base_url = self.start_instance(log_path)
        self.assertGreaterEqual(len(wait_logs(ticking, lambda rows: len(rows) >= 2, timeout=10)), 2,
                                "临时实例应按每秒调度直接写库的任务")

        headers = bearer(root_token(), root_admin()["tenant_id"])
        lock = RowLock("infra_job", blocked)
        released = False
        try:
            results = []
            thread = threading.Thread(target=lambda: results.append(request(
                "PUT", f"/admin-api/infra/job/update-status?id={blocked}&status=1", headers=headers,
                base_url=base_url)))
            thread.start()
            wait_blocked_update("infra_job")
            process.send_signal(signal.SIGTERM)
            signalled = time.monotonic()
            # 排空窗口内只读服务日志，不经 docker exec 查库：机器负载高时查库可能拖过排空时限，进程因此非 0 退出
            time.sleep(1)  # 收到信号即停止接受触发；停止之前已开始的那次执行写完结果
            settled = self.read(log_path).count(TOKEN_CLEANED)
            time.sleep(3)
            # 排空期间：请求仍阻塞、进程未退出，每秒任务不再执行
            self.assertIsNone(process.poll(), "请求仍在进行，进程不应退出")
            text = self.read(log_path)
            self.assertEqual(text.count(TOKEN_CLEANED), settled, "收到 SIGTERM 后、HTTP 排空期间不应再触发")
            self.assertIn(STANDBY, text)
            self.assertNotIn(DRAINED, text)
            lock.release()
            released = True
            held = time.monotonic() - signalled
            self.assertLess(held, DRAIN_TIMEOUT - 1, f"用例在排空时限内没来得及放锁（{held:.1f} 秒），不是服务的问题")
            thread.join(timeout=30)
            self.assertEqual(results, [ok(True)], "进行中的请求应照常完成")
            self.assertEqual(process.wait(timeout=20), 0)
        finally:
            if not released:
                lock.release()
        self.assertEqual(run_sql(f"SELECT status FROM infra_job WHERE id = {blocked};")[-1], ["1"],
                         "排空期间完成的请求写库已提交")
        text = self.read(log_path)
        logs = job_logs(ticking)
        self.assertTrue(all(log["ended"] for log in logs), logs)
        self.assertEqual(text.count(TOKEN_CLEANED), len(logs), "执行日志与处理器的执行次数一致")
        # 停止之后每一次到点的触发都会留下记录：处理器空闲时执行（执行日志与处理器的一行输出），仍在执行时跳过（一行
        # 「处理器仍在执行，跳过本次触发」）。只数执行次数不够：连接池只有 1 个连接时（YUDAO_DATABASE_MAX_OPEN_CONNS=1），
        # 停止前后开始的那次执行要等阻塞的请求放锁才拿得到连接，一直占着处理器，排空期间仍在触发也只会表现为跳过。
        # 排空窗口至少 4 秒，仍在触发时至少 3 行跳过；至多容许 1 行：与停止同时到点的那次触发在停止前通过检查、停止后
        # 才写出日志
        skipped = re.findall(rf"跳过本次触发 jobId={ticking} ", text[text.find(STANDBY):])
        self.assertLessEqual(len(skipped), 1, "停止接受触发后不应再有触发（含跳过）")
        # 执行次数：信号前刚开始的那次执行在单连接池时放锁后才写完，最多比排空前多 1 次
        self.assertIn(len(logs) - settled, (0, 1), "停止后不应再执行")
        self.assertEqual(job_logs(blocked), [], "停止接受触发后改为开启的任务不调度")
        positions = [text.find(marker) for marker in ("收到停止信号", STANDBY, DRAINED, JOBS_STOPPED)]
        self.assertTrue(all(p >= 0 for p in positions) and positions == sorted(positions), (positions, text[-2000:]))


if __name__ == "__main__":
    unittest.main()
