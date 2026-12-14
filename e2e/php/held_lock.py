"""PHP 运行 e2e/go 并发用例时的持锁夹具（run_tests.py 在加载 test_system_admin 后替换 PackageConsistencyTest.hold）。

只替换早期 e2e/go 的单参数 hold(sql)。那一版起后台会话后固定等 1 秒就发被测请求：后台会话经 docker exec 启动，机器
繁忙时 1 秒内可能还没拿到行锁，被测请求先执行、先提交，用例的断言就不再检验串行化（阶段十作者全量运行 e2e-22 的
那次失败与这一形态相符，但当轮没有记录后台会话的持锁时刻，不能据此断定原因）。e2e/go 之后先改为 HeldSession
（9ed9f0a，wait_locked 确认持锁、后台出错在主线程抛出），再改为闸门式 hold(before, after)（29acdad），后者本身就是
显式同步，install 不再替换（见 install）。单参数版的替换照 e2e/nodejs 的做法改成显式同步，不改 e2e/go 的断言与 SQL
语义：

- 在唯一的 `DO SLEEP(3);` 之前取一把用户级命名锁作为「行锁已持有」的标记（该处之前的语句已拿到行锁），主线程轮询
  IS_USED_LOCK 直到标记出现再返回，不按固定时长猜测；等待延长到 6 秒，给被测请求留出到达 MySQL 并开始等锁的时间；
- join() 等后台事务结束：后台会话的异常（SQL 出错、docker exec 失败）在主线程原样抛出，不能只凭全实例的行锁计数
  判断成功；再断言期间 Innodb_row_lock_waits 增加过：被测请求确实等过后台事务的行锁，否则按失败报告（请求晚于后台
  事务提交时不「真空通过」）；
- 每次在标准错误输出标记就绪耗时，并注明是否超过原夹具的 1 秒，作为原夹具时序是否成立的观测记录。
"""

import inspect
import sys
import threading
import time

from e2e_support import run_sql, sql_string

ORIGINAL_WAIT_SECONDS = 1.0
READY_TIMEOUT_SECONDS = 60
_COUNTER = [0]


def row_lock_waits():
    """InnoDB 累计的行锁等待次数（Innodb_row_lock_waits，开始等待时加一）。"""
    return int(run_sql("SHOW GLOBAL STATUS LIKE 'Innodb_row_lock_waits';")[0][1])


class _Background(threading.Thread):
    """执行持锁事务的后台线程，记下异常交给主线程。"""

    def __init__(self, sql):
        super().__init__(daemon=True)
        self.sql = sql
        self.error = None

    def run(self):
        try:
            run_sql(self.sql)
        except BaseException as error:  # noqa: BLE001 - 原样交给主线程
            self.error = error


class HeldLock:
    """后台持锁事务的线程；join() 抛出后台异常，并断言被测请求确实等过行锁。"""

    def __init__(self, thread, waits_before, label):
        self.thread = thread
        self.waits_before = waits_before
        self.label = label

    def join(self):
        self.thread.join()
        if self.thread.error is not None:
            raise AssertionError(f"{self.label}：后台持锁事务出错") from self.thread.error
        waits = row_lock_waits()
        if waits <= self.waits_before:
            raise AssertionError(f"{self.label}：被测请求没有等待后台事务的行锁（Innodb_row_lock_waits 仍为 {waits}），"
                                 "用例未检验串行化")


def hold(sql):
    """在后台会话执行含一处 `DO SLEEP(3);` 的事务，确认它已持有行锁后返回 HeldLock。"""
    _COUNTER[0] += 1
    label = f"hold#{_COUNTER[0]}"
    marker = f"e2e-php-hold-{time.time_ns()}-{_COUNTER[0]}"
    if sql.count("DO SLEEP(3);") != 1:
        raise AssertionError(f"{label}：持锁 SQL 应恰好含一处 DO SLEEP(3);：{sql}")
    sql = (sql.replace("DO SLEEP(3);", f"DO GET_LOCK({sql_string(marker)}, 0); DO SLEEP(6);")
           + f" DO RELEASE_LOCK({sql_string(marker)});")
    waits_before = row_lock_waits()
    thread = _Background(sql)
    started = time.monotonic()
    thread.start()
    while run_sql(f"SELECT IS_USED_LOCK({sql_string(marker)}) IS NOT NULL;")[0][0] != "1":
        if not thread.is_alive() or time.monotonic() - started > READY_TIMEOUT_SECONDS:
            raise AssertionError(f"{label}：后台事务没有拿到锁") from thread.error
        time.sleep(0.05)
    ready = time.monotonic() - started
    relation = "超过" if ready > ORIGINAL_WAIT_SECONDS else "未超过"
    print(f"[持锁就绪] {label} {ready:.2f} 秒，{relation}原夹具固定等待的 {ORIGINAL_WAIT_SECONDS:g} 秒",
          file=sys.stderr, flush=True)
    return HeldLock(thread, waits_before, label)


def install(modules):
    """test_system_admin 已加载时替换 PackageConsistencyTest.hold；找不到替换目标时报错（e2e/go 改名后不悄悄失效）。

    e2e/go 已改为闸门式 hold(before, after)（后台事务停在闸门处、确认被测请求阻塞在加锁查询上再放行）时，原夹具本身
    就是显式同步，不再替换；只接受这两种签名，其余报错。
    """
    module = modules.get("test_system_admin")
    if module is None:
        return None
    target = getattr(module, "PackageConsistencyTest", None)
    if target is None or not callable(getattr(target, "hold", None)):
        raise RuntimeError("test_system_admin.PackageConsistencyTest.hold 不存在（e2e/go 可能改了名称）")
    params = [name for name in inspect.signature(target.hold).parameters if name != "self"]
    if params[:2] == ["before", "after"]:
        print("夹具不替换 test_system_admin.PackageConsistencyTest.hold：e2e/go 已是闸门式同步（hold(before, after)）",
              file=sys.stderr)
        return None
    if len(params) != 1:
        raise RuntimeError(f"test_system_admin.PackageConsistencyTest.hold 的参数 {params} 无法识别（e2e/go 可能改了夹具）")
    target.hold = staticmethod(hold)
    return "test_system_admin.PackageConsistencyTest.hold"
