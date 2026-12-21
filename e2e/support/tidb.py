"""TiDB 并发测试用的锁与等待诊断。"""

from support.fixtures import env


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
