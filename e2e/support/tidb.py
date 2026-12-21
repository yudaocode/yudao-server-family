"""TiDB 并发测试用的锁与等待诊断。"""

from support.fixtures import env, run_sql, sql_string


def lock_wait_sql(table, holder, like):
    """用 TiDB 的事务编号关联等待方与持锁方，按实际等待的表和语句筛选。"""
    blocked_by = f"AND b.session_id = {int(holder)} " if holder is not None else ""
    return ("SELECT COUNT(*) FROM information_schema.data_lock_waits w "
            "JOIN information_schema.tidb_trx r ON r.id = w.trx_id "
            "JOIN information_schema.processlist p ON p.id = r.session_id "
            "JOIN information_schema.tidb_trx b ON b.id = w.current_holding_trx_id "
            f"WHERE JSON_UNQUOTE(JSON_EXTRACT(w.key_info, '$.db_name')) = '{env('E2E_DB_NAME')}' "
            f"AND JSON_UNQUOTE(JSON_EXTRACT(w.key_info, '$.table_name')) = '{table}' "
            f"{blocked_by}AND ({like});")


def block_sms_insert(case, table, mobile, seconds):
    """TiDB 没有间隙锁。只为目标手机号建唯一索引，未提交的占位行挡住插入，回滚后让真实请求继续。"""
    from test_system_admin import HeldSession

    target = sql_string(mobile)
    if table == "system_sms_code":
        insert = ("INSERT INTO system_sms_code (mobile, code, create_ip, scene, today_index, used) "
                  f"VALUES ({target}, '123456', '127.0.0.1', 21, 1, 0)")
    else:
        insert = ("INSERT INTO system_sms_log (mobile, channel_id, channel_code, template_id, template_code, "
                  "template_type, template_content, template_params, api_template_id) "
                  f"VALUES ({target}, 0, '', 0, '', 1, '', '{{}}', '')")
    run_sql(f"ALTER TABLE {table} ADD COLUMN e2e_mobile VARCHAR(11) AS (IF(mobile = {target}, mobile, NULL)) VIRTUAL;")
    case.addCleanup(run_sql, f"ALTER TABLE {table} DROP COLUMN e2e_mobile;")
    run_sql(f"CREATE UNIQUE INDEX e2e_block ON {table} (e2e_mobile);")
    case.addCleanup(run_sql, f"DROP INDEX e2e_block ON {table};")
    session = HeldSession(f"BEGIN PESSIMISTIC; {insert}; DO SLEEP({seconds}); ROLLBACK;")
    case.addCleanup(session.join)
    return session
