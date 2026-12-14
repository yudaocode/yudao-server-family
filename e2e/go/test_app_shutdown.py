"""停止服务的顺序（普通 SIGTERM）：先停止接受定时任务的触发，再排空进行中的 HTTP 请求，最后等处理器结束、关库。

断言来源：Spring 按 SmartLifecycle 的阶段从高到低停止，SchedulerFactoryBean（Integer.MAX_VALUE，stop 调用 Quartz
standby）先于 WebServerGracefulShutdownLifecycle（Spring Boot 3.5.16 为 MAX_VALUE - 1024，javap 核对见
go/AGENTS.md 第 9 节）；Boot 默认优雅停机，进行中的请求照常完成。

用同样的白名单环境（run.sh 导出的 E2E_SERVER_*）在本轮专用库与 Redis 上另起一个临时实例：启动时它按库调度
开启且处理器已登记的任务（本用例直接写库的每秒任务，其它测试实例不调度它）；另一个会话锁住任务行，让发给该实例
的「改状态」请求阻塞在写库，此时发 SIGTERM。排空期间进程不退出；放锁后请求照常成功、写库提交，进程以 0 退出，
日志按「停止接受触发 → HTTP 已排空 → 处理器已全部结束」的顺序出现，没有在途的短信、邮件发送时不报后台等待超时。
另一例让请求阻塞到排空时限之后：进程以 1 退出，后台等待拿到已结束的期限也不误报。

旧执行与新触发分开证明（观察边界为调度器进入 STANDBY 之后服务输出的那一行）：
- 发信号前先让每秒任务有一次执行停在途中：连接池只有 1 个连接时（YUDAO_DATABASE_MAX_OPEN_CONNS=1）它等阻塞的
  请求放出连接，否则卡在被另一个会话锁住的刷新令牌表上。它占着处理器，之后每次到点都留下一行「跳过本次触发」；
  看到这一行（执行确在途）才发信号。
- 边界之后观察 3 秒：在途执行仍未结束（处理器一直被占），此时还在到点的触发必然各留一行跳过，而这里至多 1 行
  （停止前已通过检查、停止后才输出的那次）——新触发不再开始。
- 放锁后：恰好多出 1 次执行完成，即那次在途的旧执行收尾；处理器空出之后也没有再开始执行。
- 基线（发信号前）按执行日志计：已结束的条数之外至多一条未结束（在途的那次）。单连接池时在途执行停在哪一步取决于
  请求何时占住连接，可能已输出清理日志、只差写执行结果，所以不按清理日志计数；它在基线之后才输出的清理日志
  必须出现在 STANDBY 与「处理器已全部结束」之间。
"""

import os
import re
import signal
import subprocess
import threading
import time
import unittest

from e2e_support import RowLock, env, is_postgres, request, root_admin, run_sql, server_env, wait_blocked_update
from test_auth_login import bearer
from test_infra_job import insert_job, job_logs, soft_delete, wait_logs
from test_system_admin import ok, root_token, tag

STANDBY = "定时任务已停止接受触发"
DRAINED = "HTTP 请求已排空"
# 后台短信、邮件的停机等待超时（app.Run）：没有在途发送时不应出现
BACKGROUND_PENDING = "停止服务时仍有短信或邮件在后台发送"
JOBS_STOPPED = "定时任务的处理器已全部结束"
# tokenCleanJob 每次执行先删刷新令牌、输出第一行，再删访问令牌、输出第二行，最后由调度器写执行结果
CLEANED = ("定时执行清理刷新令牌数量", "定时执行清理访问令牌数量")
DRAIN_TIMEOUT = 10  # app.Run 的 HTTP 排空时限（秒）
WAIT_CONNECTION = 10  # 调度器写执行日志的时限（job.logWriteTimeout）：单连接池时在途执行等连接的上限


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

    def wait_text(self, log_path, predicate, timeout, message):
        """轮询服务日志直到 predicate(全文) 为真，返回全文（只读文件，不经 docker exec）。"""
        deadline = time.monotonic() + timeout
        while True:
            text = self.read(log_path)
            if predicate(text):
                return text
            self.assertLess(time.monotonic(), deadline, message)
            time.sleep(0.05)

    def test_sigterm_stops_scheduling_before_http_drain(self):
        self.shutdown_with_job_in_flight("system_oauth2_refresh_token")

    def test_old_cleanup_logged_before_signal(self):
        """在途执行已输出刷新令牌的清理日志、卡在删除访问令牌（单连接池时请求晚于这行日志占住连接的同一相位，那里
        相位不可控，这里用表锁固定）：基线时刷新令牌清理日志已含在途执行，仍判定旧执行恰好收尾一次。"""
        if server_env().get("YUDAO_DATABASE_MAX_OPEN_CONNS") == "1":
            self.skipTest("单连接池时在途执行等请求放出连接，不能再用表锁固定它停在哪一步")
        completed, before = self.shutdown_with_job_in_flight("system_oauth2_access_token")
        self.assertEqual(before, {CLEANED[0]: completed + 1, CLEANED[1]: completed}, "在途执行应已输出刷新令牌清理日志")

    def shutdown_with_job_in_flight(self, token_table):
        """多连接池时锁住 token_table 让 tokenCleanJob 停在删除该表这一步；返回基线时已结束的执行数与两种清理日志
        的行数。"""
        log_path = os.path.join(env("E2E_RUN_DIR"), f"shutdown-{tag()}.log")
        run_sql("UPDATE infra_job SET deleted = 1 WHERE handler_name = 'tokenCleanJob';")
        ticking = insert_job("tokenCleanJob", 1, "* * * * * ?")  # 只有临时实例在启动时调度它
        blocked = insert_job("e2eMissing" + tag(), 2, "* * * * * ?")
        self.addCleanup(soft_delete, blocked)
        self.addCleanup(soft_delete, ticking)
        process, base_url = self.start_instance(log_path)
        self.assertGreaterEqual(len(wait_logs(ticking, lambda rows: len(rows) >= 2, timeout=10)), 2,
                                "临时实例应按每秒调度直接写库的任务")
        skip_line = re.compile(rf"跳过本次触发 jobId={ticking} ")

        headers = bearer(root_token(), root_admin()["tenant_id"])
        single_connection = server_env().get("YUDAO_DATABASE_MAX_OPEN_CONNS") == "1"
        # 任务行的锁挡住改状态请求
        lock = RowLock("infra_job", blocked)
        self.addCleanup(lock.release)
        results = []
        # 单连接池时在途执行最早在请求占住连接后才开始（之前处理器拿得到连接、不会卡住）：从这里计它等连接的时长
        requested = time.monotonic()
        thread = threading.Thread(target=lambda: results.append(request(
            "PUT", f"/admin-api/infra/job/update-status?id={blocked}&status=1", headers=headers,
            base_url=base_url)), daemon=True)
        thread.start()
        wait_blocked_update("infra_job")
        locks = [lock]
        if not single_connection:
            # 连接池还有空闲连接：请求占住一个连接之后再锁令牌表，挡住 tokenCleanJob 的删除，让执行停在途中。
            # 单连接池不加（执行等请求放出连接已停在途中；先锁表时执行会先拿到唯一的连接卡在这里，请求反而等不到连接）
            table_lock = (f"LOCK TABLE {token_table} IN SHARE MODE" if is_postgres()
                          else f"LOCK TABLES {token_table} READ")
            tokens = RowLock(None, None, table_lock)
            self.addCleanup(tokens.release)
            locks.append(tokens)
        # 在途执行：此后出现的跳过说明处理器被一次未结束的执行占着
        mark = len(self.read(log_path))
        text = self.wait_text(log_path, lambda t: skip_line.search(t, mark), 5, "没有观察到停在途中的执行")
        # 基线按执行日志而不是清理日志：单连接池时请求可能在在途执行输出清理日志之后、写完执行结果之前占住连接，
        # 这时它的清理日志已在基线里。在途执行拿不到连接（或卡在锁住的表上），此刻的执行日志与清理日志都不会再变
        baseline = job_logs(ticking)
        completed = sum(log["ended"] for log in baseline)
        self.assertLessEqual(len(baseline) - completed, 1, f"未结束的执行日志至多 1 条（在途的那次）：{baseline}")
        before = {marker: text.count(marker) for marker in CLEANED}
        for marker, count in before.items():
            self.assertIn(count - completed, (0, 1), f"{marker}：在途执行至多已输出一行（{count}，已结束 {completed}）")

        process.send_signal(signal.SIGTERM)
        text = self.wait_text(log_path, lambda t: STANDBY in t, 5, "收到 SIGTERM 后没有进入 STANDBY")
        standby_seen = time.monotonic()
        # 排空窗口内只读服务日志，不经 docker exec 查库：机器负载高时查库可能拖过排空时限，进程因此非 0 退出
        time.sleep(3)
        self.assertIsNone(process.poll(), "请求仍在进行，进程不应退出")
        text = self.read(log_path)
        boundary = text.find(STANDBY)
        self.assertNotIn(DRAINED, text)
        self.assertEqual({marker: text.count(marker) for marker in CLEANED}, before,
                         "观察窗口内在途执行应仍未结束（处理器一直被占）")
        skipped = skip_line.findall(text, boundary)
        self.assertLessEqual(len(skipped), 1, "STANDBY 之后不应再有触发：处理器被占时每次到点都会留下一行跳过")
        # 所有锁用一条批量 KILL 放开
        run_sql(" ".join(f"KILL {held.connection};" for held in locks))
        for held in locks:
            held.released = True
        released = time.monotonic()
        self.assertLess(released - standby_seen, DRAIN_TIMEOUT - 1,
                        f"用例在排空时限内没来得及放锁（{released - standby_seen:.1f} 秒），不是服务的问题")
        if single_connection:
            self.assertLess(released - requested, WAIT_CONNECTION - 1,
                            f"在途执行等连接接近时限（{released - requested:.1f} 秒），不是服务的问题")
        thread.join(timeout=30)
        self.assertEqual(results, [ok(True)], "进行中的请求应照常完成")
        self.assertEqual(process.wait(timeout=20), 0)
        for held in locks:
            held.release()  # 已批量 KILL：只等持锁线程结束，60 秒内没结束时失败

        self.assertEqual(run_sql(f"SELECT status FROM infra_job WHERE id = {blocked};")[-1], ["1"],
                         "排空期间完成的请求写库已提交")
        text = self.read(log_path)
        positions = [text.find(marker) for marker in ("收到停止信号", STANDBY, DRAINED, JOBS_STOPPED)]
        self.assertTrue(all(p >= 0 for p in positions) and positions == sorted(positions), (positions, text[-2000:]))
        boundary, stopped = positions[1], positions[3]
        # 旧执行收尾：基线时已结束的执行之外恰好多 1 次完成（在途的那次，基线时未结束的日志就是它），之后（处理器
        # 已空出）没有再开始执行；每次执行各输出一行刷新令牌、访问令牌清理日志
        self.assertLessEqual(len(skip_line.findall(text, boundary)), 1, "STANDBY 之后不应再有触发")
        logs = job_logs(ticking)
        self.assertTrue(all(log["ended"] for log in logs), logs)
        self.assertEqual(len(logs), completed + 1, f"在途的旧执行应收尾，且只有它：基线 {baseline}，结束后 {logs}")
        self.assertEqual([log["id"] for log in logs[:len(baseline)]], [log["id"] for log in baseline])
        self.assertEqual(logs[-1]["status"], 1, logs[-1])  # 收尾的那次执行成功
        for marker, count in before.items():
            self.assertEqual(text.count(marker), len(logs), f"{marker}：每次执行各一行")
            # 在途执行基线之后才输出的清理日志在 STANDBY 与「处理器已全部结束」之间（基线时已输出的不再出现）
            self.assertEqual(text.count(marker, boundary, stopped), len(logs) - count, marker)
        self.assertEqual(job_logs(blocked), [], "停止接受触发后改为开启的任务不调度")
        self.assertNotIn(BACKGROUND_PENDING, text, "没有在途的短信、邮件发送，不应报后台等待超时")
        return completed, before

    def test_drain_timeout_without_background_send(self):
        """HTTP 排空用完 10 秒的共用预算（请求阻塞在被另一个会话锁住的任务行上）：server.Shutdown 超时，进程以 1 退出；
        此时短信、邮件的后台等待拿到已结束的期限，但没有在途的发送，不报「停止服务时仍有短信或邮件在后台发送」
        （730f2bf 之前 select 可能随机选中已结束的期限而误报，go/AGENTS.md 第 9 节短信条目）。"""
        log_path = os.path.join(env("E2E_RUN_DIR"), f"shutdown-timeout-{tag()}.log")
        blocked = insert_job("e2eMissing" + tag(), 2, "* * * * * ?")
        self.addCleanup(soft_delete, blocked)
        process, base_url = self.start_instance(log_path)
        lock = RowLock("infra_job", blocked)
        self.addCleanup(lock.release)
        headers = bearer(root_token(), root_admin()["tenant_id"])
        outcome = []

        def blocked_request():
            try:
                outcome.append(request("PUT", f"/admin-api/infra/job/update-status?id={blocked}&status=1",
                                       headers=headers, base_url=base_url))
            except Exception as error:  # 进程超时退出，连接没有应答就被关闭
                outcome.append(error)

        thread = threading.Thread(target=blocked_request, daemon=True)
        thread.start()
        wait_blocked_update("infra_job")
        process.send_signal(signal.SIGTERM)
        # 锁一直不放：排空到时限才结束；之后才放锁（关库要等阻塞的查询结束），放锁不会产生短信或邮件
        text = self.wait_text(log_path, lambda t: DRAINED in t, DRAIN_TIMEOUT + 15, "排空时限到期后应输出 HTTP 请求已排空")
        lock.release()
        self.assertEqual(process.wait(timeout=30), 1, "HTTP 排空超时，进程应以 1 退出")
        thread.join(timeout=30)
        self.assertFalse(thread.is_alive(), "被挡住的请求应随进程退出而结束")
        self.assertEqual(len(outcome), 1, outcome)
        # RemoteDisconnected（没有应答即关闭）是 ConnectionResetError 的子类，被重置同样算
        self.assertIsInstance(outcome[0], ConnectionResetError, f"排空超时后请求应没有应答、连接被关闭：{outcome[0]!r}")
        text = self.read(log_path)
        drained = next(line for line in text.splitlines() if DRAINED in line)
        self.assertIn("context deadline exceeded", drained)
        self.assertIn("服务异常退出", text)
        self.assertNotIn(BACKGROUND_PENDING, text, "没有在途的短信、邮件发送，预算用完也不应报后台等待超时")


if __name__ == "__main__":
    unittest.main()
