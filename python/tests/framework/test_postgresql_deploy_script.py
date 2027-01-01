"""PostgreSQL 序列部署脚本在 PostgreSQL 兼容库上的系统目录边界。"""

from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "postgresql-after-import.sql"


def test_after_import_script_uses_pg_inherits_for_partition_detection() -> None:
    """MogDB 没有 relispartition 与 pg_partition_root，脚本不能引用它们。"""
    script = SCRIPT.read_text(encoding="utf-8")
    assert "pg_catalog.pg_inherits" in script
    assert "relispartition" not in script
    assert "pg_partition_root" not in script
