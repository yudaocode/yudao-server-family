"""运行参数与并发测试适配。通用 HTTP 和数据夹具见 e2e/support/fixtures.py。"""

import secrets
import threading
import time

from support.fixtures import (
    SEQUENCE_OVERRIDES, _docker, _redis_cli, aes_encrypt, bcrypt_hash, create_admin, create_menu,
    create_role, create_tenant, create_user, env, grant_menu, grant_role, is_mariadb, is_postgres, is_sqlserver, json_long, mysql_client,
    lock_key, postgres_sql, redis_get, redis_ttl, request, root_admin, run_sql, server_env, sql_string,
)

# 其它测试模块也直接引用这些夹具。
__all__ = [
    "RowLock", "SEQUENCE_OVERRIDES", "_docker", "_redis_cli", "aes_encrypt", "bcrypt_hash", "block_sms_insert",
    "captcha_enabled", "create_admin", "create_menu", "create_role", "create_tenant", "create_user", "env",
    "grant_menu", "grant_role", "is_mariadb", "is_postgres", "json_long", "lock_key", "oceanbase_sessions", "postgres_lock_wait",
    "postgres_sql", "redis_get",
    "redis_ttl", "request", "reused_ticket_code", "root_admin", "run_sql", "server_bool", "server_env",
    "sql_string", "wait_blocked_update",
]

_GO_TRUE = ("1", "t", "T", "TRUE", "true", "True")
_GO_FALSE = ("0", "f", "F", "FALSE", "false", "False")


def server_bool(name, default):
    """按服务的解析规则读取 --server-env 里的布尔配置；未设置或为空时取 default。"""
    value = server_env().get(name, "")
    if value == "":
        return default
    if value in _GO_TRUE:
        return True
    if value in _GO_FALSE:
        return False
    raise RuntimeError(f"{name}={value!r} 不是服务能解析的布尔值")


def captcha_enabled():
    """服务是否开启验证码（YUDAO_CAPTCHA_ENABLE，默认开启）。"""
    return server_bool("YUDAO_CAPTCHA_ENABLE", True)


def reused_ticket_code():
    """同一张验证码票据第二次登录的业务码：开启验证码时票据已消费（1002000004）；关闭时登录不校验票据（0）。"""
    return 1002000004 if captcha_enabled() else 0


class RowLock:
    """另一个会话加锁（默认锁住一行），直到 release：KILL 该会话，事务回滚、锁释放。

    lock_sql 成功后再取一把命名锁作为「已持锁」的信号，通过 IS_USED_LOCK 或 TiDB 的进程列表取得连接编号；该会话持锁至多 50 秒
    （之后自行提交退出）。lock_sql 为 "SELECT 1" 时只持有这把命名锁，可作闸门（test_system_admin.GatedSession）。
    """

    def __init__(self, table, row_id, lock_sql=None):
        self.name = "e2e_hold_" + secrets.token_hex(4)
        lock_sql = lock_sql or f"SELECT id FROM {table} WHERE id = {row_id} FOR UPDATE"
        sleep = "DO SLEEP(50)"
        probe = f"SELECT IFNULL(IS_USED_LOCK('{self.name}'), 0);"
        if is_sqlserver():
            # SQL Server 的应用锁资源描述会截断锁名，且 IS_USED_LOCK 改写无法可靠区分
            # 已结束的会话。WAITFOR 是本夹具唯一的持锁等待点，直接取后台会话编号。
            probe = ("SELECT TOP (1) session_id FROM sys.dm_exec_requests "
                     "WHERE session_id <> @@SPID AND wait_type = 'WAITFOR' ORDER BY session_id DESC;")
        elif env("E2E_DB_KIND") == "tidb":
            # TiDB 的 IS_USED_LOCK 只返回占用标志。用唯一的等待语句定位 KILL 所需的连接编号。
            sleep += f" /* {self.name} */"
            probe = f"SELECT IFNULL(MAX(ID), 0) FROM information_schema.processlist WHERE INFO = '{sleep}';"
        sql = f"BEGIN; {lock_sql}; DO GET_LOCK('{self.name}', 0); {sleep}; COMMIT;"
        self.thread = threading.Thread(target=self._run, args=(sql,), daemon=True)
        self.thread.start()
        self.released = False
        deadline = time.monotonic() + 30
        while True:
            rows = run_sql(probe)
            holder = rows[-1][0] if rows else "0"
            if holder != "0":
                self.connection = int(holder)
                return
            if time.monotonic() > deadline or not self.thread.is_alive():
                raise AssertionError("后台会话没有拿到锁")
            time.sleep(0.05)

    @staticmethod
    def _run(sql):
        try:
            run_sql(sql)
        except Exception:  # release 时 KILL 了该会话
            pass

    def release(self):
        """KILL 该会话（可重复调用），等它结束，60 秒内线程仍在时抛出。会话已自行结束（持锁 50 秒到期）时 MySQL 的
        KILL 报连接不存在（ERROR 1094 Unknown thread id），照样等线程结束；Docker 或数据库的其它失败直接抛出、released
        保持 False（再调用会重试 KILL），不因后台线程恰好结束而被吞掉。调用方自己批量 KILL 后把 released 置 True，再调用
        release 只等线程并核对。"""
        if not self.released:
            if is_sqlserver():
                # KILL 后 SQL Server 可能很快复用同一个 SPID 给本探针连接。
                # 先确认目标仍是其它活动会话，避免把自己的探针误当成持锁会话。
                active = run_sql(
                    f"SELECT COUNT(*) FROM sys.dm_exec_sessions "
                    f"WHERE session_id = {self.connection} AND session_id <> @@SPID;",
                    rewrite=False,
                )[-1][0]
                if active == "0":
                    self.released = True
                    self.thread.join(timeout=60)
                    if self.thread.is_alive():
                        raise AssertionError(f"持锁会话 {self.connection} 在 60 秒内没有结束")
                    return
            try:
                run_sql(f"KILL {self.connection};")
            except RuntimeError as error:
                message = str(error)
                if "Unknown thread id" not in message and not (
                    is_sqlserver() and "not an active process ID" in message
                ):
                    raise
            self.released = True
        self.thread.join(timeout=60)
        if self.thread.is_alive():
            raise AssertionError(f"持锁会话 {self.connection} 在 60 秒内没有结束")


def _mysql_root(sql):
    """在本轮专用 MySQL 容器里以 root 执行只读诊断查询（performance_schema 的锁等待表需要全局权限，用例账号只有
    本库权限）；root 口令只在容器内的环境变量里展开。"""
    output = _docker("exec", "-i", env("E2E_DB_CONTAINER"), "sh", "-c",
                     'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec "$1" --protocol=TCP -h127.0.0.1 -uroot -N -B', 'sh', mysql_client(),
                     input_bytes=sql.encode("utf-8"))
    return [line.split("\t") for line in output.splitlines()]


def oceanbase_sessions(statement):
    """正停在 statement（DO SLEEP、DO GET_LOCK）的会话编号，用于 PROCESSLIST 不适用的 OceanBase、SQL Server。

    OceanBase 将 DO 的 INFO 替换为内部执行状态，TOP_INFO 保留含本次随机标记的原语句。"""
    if is_sqlserver():
        from support.sqlserver import session_wait_sql
        return [int(row[0]) for row in run_sql(session_wait_sql(statement), rewrite=False) if row and row[0]]
    rows = _mysql_root("SELECT id FROM oceanbase.GV$OB_PROCESSLIST WHERE id <> CONNECTION_ID() "
                       f"AND db = '{env('E2E_DB_NAME')}' AND state = 'ACTIVE' "
                       f"AND COALESCE(top_info, info) = {sql_string(statement)};")
    return [int(row[0]) for row in rows]


def postgres_lock_wait(holder=None, advisory=False):
    """pg_stat_activity 中实际等待锁的会话，可进一步限定持锁方或咨询锁。"""
    if env("E2E_DB_KIND") == "opengauss":
        # openGauss 5.0 通过线程等待视图给出阻塞它的会话，pg_stat_activity 只有 waiting。
        blocker = (f" AND w.block_sessionid = (SELECT sessionid FROM pg_stat_activity WHERE pid = {int(holder)})"
                   if holder is not None else "")
        kind = " AND w.wait_event = 'advisory'" if advisory else ""
        thread_wait = ("waiting AND EXISTS (SELECT 1 FROM pg_thread_wait_status w WHERE w.tid = pg_stat_activity.pid "
                       f"AND w.wait_status = 'acquire lock'{kind}{blocker})")
        # GaussDB Kernel 有些关系锁等待不写入 pg_thread_wait_status，且把 pg_stat_activity.state
        # 报成 idle。pg_locks 仍会保留未授予的关系锁，按同一 relation 的 granted/ungranted
        # 锁配对，补足该数据库的等待观测，不放宽对真实未授予锁的断言。
        holder_lock = f" AND granted_lock.pid = {int(holder)}" if holder is not None else ""
        relation_wait = "" if advisory else (
            "EXISTS (SELECT 1 FROM pg_locks waiting_lock JOIN pg_locks granted_lock ON granted_lock.locktype = waiting_lock.locktype "
            "AND granted_lock.database IS NOT DISTINCT FROM waiting_lock.database AND granted_lock.relation IS NOT DISTINCT FROM waiting_lock.relation "
            "AND granted_lock.page IS NOT DISTINCT FROM waiting_lock.page AND granted_lock.tuple IS NOT DISTINCT FROM waiting_lock.tuple "
            "AND granted_lock.classid IS NOT DISTINCT FROM waiting_lock.classid AND granted_lock.objid IS NOT DISTINCT FROM waiting_lock.objid "
            "AND granted_lock.objsubid IS NOT DISTINCT FROM waiting_lock.objsubid AND granted_lock.virtualxid IS NOT DISTINCT FROM waiting_lock.virtualxid "
            "AND granted_lock.transactionid IS NOT DISTINCT FROM waiting_lock.transactionid WHERE waiting_lock.pid = pg_stat_activity.pid "
            "AND waiting_lock.granted = false AND granted_lock.granted = true" + holder_lock + ")")
        return f"(({thread_wait}) OR ({relation_wait}))" if relation_wait else thread_wait
    blocker = f" AND {int(holder)} = ANY(pg_blocking_pids(pid))" if holder is not None else ""
    kind = " AND wait_event = 'advisory'" if advisory else ""
    return f"wait_event_type = 'Lock'{kind}{blocker}"


def wait_blocked_update(table, timeout=30, statement="UPDATE", holder=None, metadata=False):
    """等到另一个会话的语句阻塞在该表（另一个会话持有行锁、间隙锁、表锁）。

    statement 为语句开头：UPDATE、INSERT INTO、DELETE FROM（表名带不带引号都认）；为 SELECT
    时认对该表加锁的查询（SELECT … FROM 表 … FOR SHARE / FOR UPDATE）。PostgreSQL 只认正在等锁（wait_event_type 为
    Lock）的会话；OceanBase 按活动会话采样中的行锁等待、阻塞会话和当前请求的跟踪编号定位。MySQL 的 PROCESSLIST 没有等锁标志，按语句仍在执行判断，调用方要保证此时确有会话持有冲突的锁。

    holder 为持锁会话的连接编号（MySQL 的 CONNECTION_ID、PostgreSQL 的 pid）时只认被它挡住的语句：PostgreSQL 要求
    pg_blocking_pids 含 holder；MySQL 按 performance_schema.data_lock_waits 要求该语句在等 holder 持有的 InnoDB
    该表的锁（行锁、间隙锁；LOCK TABLES 的表锁不在其中）。同表别的会话挡住的语句、执行中尚未等锁的语句都不算。

    metadata 为真（只用于 MySQL，须给 holder）时改认元数据锁（LOCK TABLES）：performance_schema.metadata_locks 里该语句
    的线程对这张表的锁为 PENDING、状态为 Waiting for table metadata lock，且 holder 的线程持有（GRANTED）这张表的锁。
    """
    if metadata and (is_postgres() or holder is None):
        raise ValueError("metadata 只用于 MySQL，且要给出持锁会话 holder")
    column = "query" if is_postgres() else ("r.PROCESSLIST_INFO" if holder is not None else "INFO")
    maria_row_lock = holder is not None and not metadata and env("E2E_DB_KIND") == "mariadb"
    if maria_row_lock:
        column = "r.trx_query"
    elif metadata and env("E2E_DB_KIND") == "mariadb":
        # MariaDB 执行预编译语句时 threads.PROCESSLIST_INFO 为空，按同一连接读取实际 SQL。
        column = "(SELECT INFO FROM information_schema.PROCESSLIST WHERE ID = r.PROCESSLIST_ID)"
    elif env("E2E_DB_KIND") == "tidb":
        column = "p.info"
    elif env("E2E_DB_KIND") == "oceanbase":
        column = "COALESCE(s.statement, p.info)"
    # 不同驱动可能拆行、加标识符引号，或使用 LOCK IN SHARE MODE。
    # 仍须同时匹配操作、实际表、加锁子句，以及下方校验的持锁会话。
    quote = '"' if is_postgres() else "`"
    flags = ", 'g'" if is_postgres() else ""
    normalized = f"LOWER(REGEXP_REPLACE(REPLACE({column}, '{quote}', ''), '[[:space:]]+', ' '{flags}))"
    if statement == "SELECT":
        clauses = ("for share", "for update", "for key share", "for no key update", "lock in share mode")
        patterns = [f"select %from {table} %{clause}%" for clause in clauses]
    else:
        patterns = [f"{statement.lower()} {table} %", f"{statement.lower()} {table}(%"]
    like = " OR ".join(f"{normalized} LIKE '{pattern}'" for pattern in patterns)

    def query(sql):
        return run_sql(sql, rewrite=False)

    if is_postgres():
        # GaussDB 的 pg_stat_activity 在等待关系锁时可能报告 state=idle，实际等待状态由
        # pg_thread_wait_status 的 acquire lock 提供。不能沿用 PostgreSQL 的 active 过滤，
        # 否则会漏掉已经进入锁等待的 INSERT/UPDATE。
        state = "" if env("E2E_DB_KIND") == "opengauss" else "AND state = 'active' "
        sql = ("SELECT COUNT(*) FROM pg_stat_activity WHERE pid <> pg_backend_pid() "
               f"{state}AND {postgres_lock_wait(holder)} AND ({like});")
    elif is_sqlserver():
        from support.sqlserver import lock_wait_sql
        sql = lock_wait_sql(table, statement, holder)
    elif env("E2E_DB_KIND") == "tidb":
        from support.tidb import lock_wait_sql
        sql = lock_wait_sql(table, holder, like)
        query = _mysql_root
    elif env("E2E_DB_KIND") == "oceanbase":
        # 用当前会话的 TRACE_ID 关联正在执行的请求，不能把同一连接的上一次锁等待算进去。
        # 预编译执行可能没有 SQL 文本，按本次采样的计划和 SQL 编号还原。
        blocked_by = f"AND w.blocking_session_id = {int(holder)} " if holder is not None else ""
        sql = ("SELECT COUNT(*) FROM oceanbase.GV$OB_ACTIVE_SESSION_HISTORY w "
               "JOIN oceanbase.GV$OB_PROCESSLIST p ON p.id = w.session_id AND p.trace_id = w.trace_id "
               "LEFT JOIN oceanbase.GV$OB_PLAN_CACHE_PLAN_STAT s ON s.plan_id = w.plan_id AND s.sql_id = w.sql_id "
               "WHERE w.event = 'row lock wait' AND w.session_state = 'WAITING' "
               "AND w.sample_time >= NOW(6) - INTERVAL 2 SECOND "
               f"AND p.db = '{env('E2E_DB_NAME')}' {blocked_by}AND ({like});")
        query = _mysql_root
    elif metadata:
        schema = env("E2E_DB_NAME")
        sql = ("SELECT COUNT(*) FROM performance_schema.metadata_locks p "
               "JOIN performance_schema.threads r ON r.THREAD_ID = p.OWNER_THREAD_ID "
               "JOIN performance_schema.metadata_locks g ON g.OBJECT_TYPE = p.OBJECT_TYPE "
               "AND g.OBJECT_SCHEMA = p.OBJECT_SCHEMA AND g.OBJECT_NAME = p.OBJECT_NAME AND g.LOCK_STATUS = 'GRANTED' "
               "JOIN performance_schema.threads b ON b.THREAD_ID = g.OWNER_THREAD_ID "
               f"WHERE p.OBJECT_TYPE = 'TABLE' AND p.OBJECT_SCHEMA = '{schema}' AND p.OBJECT_NAME = '{table}' "
               f"AND p.LOCK_STATUS = 'PENDING' AND b.PROCESSLIST_ID = {int(holder)} "
               f"AND r.PROCESSLIST_STATE = 'Waiting for table metadata lock' AND ({like});")
        query = _mysql_root
    elif maria_row_lock:
        # MariaDB 只持共享锁的事务编号可能都为 0。等待方按请求锁编号关联，持锁方只认能唯一定位的事务。
        sql = ("SELECT COUNT(*) FROM information_schema.innodb_lock_waits w "
               "JOIN information_schema.innodb_locks l ON l.lock_id = w.requested_lock_id "
               "JOIN information_schema.innodb_trx r ON r.trx_requested_lock_id = w.requested_lock_id "
               "JOIN (SELECT trx_id, MAX(trx_mysql_thread_id) AS connection_id FROM information_schema.innodb_trx "
               "WHERE trx_rows_locked > 0 GROUP BY trx_id HAVING COUNT(*) = 1) b ON b.trx_id = w.blocking_trx_id "
               f"WHERE b.connection_id = {int(holder)} AND l.lock_table = '`{env('E2E_DB_NAME')}`.`{table}`' "
               f"AND ({like});")
        query = _mysql_root
    elif holder is not None:
        sql = ("SELECT COUNT(*) FROM performance_schema.data_lock_waits w "
               "JOIN performance_schema.data_locks l ON l.ENGINE_LOCK_ID = w.REQUESTING_ENGINE_LOCK_ID "
               "JOIN performance_schema.threads r ON r.THREAD_ID = w.REQUESTING_THREAD_ID "
               "JOIN performance_schema.threads b ON b.THREAD_ID = w.BLOCKING_THREAD_ID "
               f"WHERE b.PROCESSLIST_ID = {int(holder)} AND l.OBJECT_SCHEMA = '{env('E2E_DB_NAME')}' "
               f"AND l.OBJECT_NAME = '{table}' AND ({like});")
        query = _mysql_root
    else:
        sql = f"SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE ID <> CONNECTION_ID() AND ({like});"
    deadline = time.monotonic() + timeout
    while int(query(sql)[-1][0]) == 0:
        if time.monotonic() > deadline:
            detail = ""
            if env("E2E_DB_KIND") == "opengauss":
                activity_sql = ("SELECT pid, state, query FROM pg_stat_activity "
                                "WHERE pid <> pg_backend_pid() AND query IS NOT NULL "
                                "ORDER BY pid DESC LIMIT 8")
                wait_sql = ("SELECT tid, sessionid, wait_status, wait_event, block_sessionid "
                            "FROM pg_thread_wait_status WHERE wait_status = 'acquire lock'")
                detail = f"；GaussDB activity={query(activity_sql)!r} wait={query(wait_sql)!r}"
            raise AssertionError(f"没有观察到阻塞在 {table} 的 {statement}"
                                 + (f"（被连接 {holder} 挡住）" if holder is not None else "") + detail)
        time.sleep(0.05)


def block_sms_insert(case, table, mobile, seconds):
    """TiDB 和 OceanBase 不依赖间隙锁。只为目标手机号建唯一索引，未提交的占位行挡住插入，回滚后让真实请求继续。"""
    from test_system_admin import HeldSession

    target = sql_string(mobile)
    if table == "system_sms_code":
        insert = ("INSERT INTO system_sms_code (mobile, code, create_ip, scene, today_index, used) "
                  f"VALUES ({target}, '123456', '127.0.0.1', 21, 1, 0)")
    else:
        insert = ("INSERT INTO system_sms_log (mobile, channel_id, channel_code, template_id, template_code, "
                  "template_type, template_content, template_params, api_template_id) "
                  f"VALUES ({target}, 0, '', 0, '', 1, '', '{{}}', '')")
    if env("E2E_DB_KIND") == "opengauss":
        # GaussDB Kernel 的关系锁等待状态不稳定，使用同一事务中的唯一表达式索引
        # 让目标 INSERT 等待未提交占位行，等待对象仍属于目标表且不放宽断言。
        run_sql(f"CREATE UNIQUE INDEX e2e_block ON {table} ((CASE WHEN mobile = {target} THEN mobile END));")
        case.addCleanup(run_sql, f"DROP INDEX e2e_block;")
    else:
        run_sql(f"ALTER TABLE {table} ADD COLUMN e2e_mobile VARCHAR(11) AS (IF(mobile = {target}, mobile, NULL)) VIRTUAL;")
        case.addCleanup(run_sql, f"ALTER TABLE {table} DROP COLUMN e2e_mobile;")
        run_sql(f"CREATE UNIQUE INDEX e2e_block ON {table} (e2e_mobile);")
        case.addCleanup(run_sql, f"DROP INDEX e2e_block ON {table};")
    begin = "BEGIN PESSIMISTIC" if env("E2E_DB_KIND") == "tidb" else "BEGIN"
    session = HeldSession(f"{begin}; {insert}; DO SLEEP({seconds}); ROLLBACK;")
    case.addCleanup(session.join)
    return session
