-- 导入根 sql/sqlserver/ruoyi-vue-pro.sql 之后、首次经接口创建租户之前，由部署方显式执行一次（服务启动时不执行）。
-- 原因同 postgresql-after-import.sql：种子 system_role 已有 tenant_id 为 167～172 的「租户管理员」角色，而 system_tenant 的自增值停在 166，
-- 新租户取到这些编号时报 1_002_002_001，回滚后自增值照样前移。
-- 做法：把 system_tenant 的自增值推到它自己与当前 schema 里所有带整数 tenant_id 列的表已用的最大编号，只前移、可重复执行；根 SQL 保持原样。
-- 执行前提：导入已提交，会建租户或写带 tenant_id 表的程序都已停止。执行账号要能读这些表，并且是 system_tenant 的所有者或 db_ddladmin、db_owner
-- 成员（DBCC CHECKIDENT）；需要 SQL Server 2017 以上（STRING_AGG）。
-- 执行：sqlcmd -b -h -1 -W -d <库名> -i dotnet/scripts/sqlserver-after-import.sql（scripts/testdb.sh 导入后执行同一文件）。
-- 最后一行是 自增值|租户最大编号|角色所属租户最大编号：原样导入为 166|166|172，执行后为 172|166|172（下一次取号 173）。
SET NOCOUNT ON;
SET XACT_ABORT ON;
DECLARE @used bigint, @sql nvarchar(max);
IF OBJECT_ID(QUOTENAME(SCHEMA_NAME()) + N'.system_tenant') IS NULL
BEGIN
    THROW 50000, N'当前账号的默认 schema 里没有 system_tenant，没有改动', 1;
END;
SELECT @sql = N'SELECT @used = MAX(id) FROM (SELECT MAX(id) AS id FROM ' + QUOTENAME(SCHEMA_NAME()) + N'.system_tenant'
    + STRING_AGG(CAST(N' UNION ALL SELECT MAX(tenant_id) FROM ' + QUOTENAME(SCHEMA_NAME()) + N'.' + QUOTENAME(t.name) AS nvarchar(max)), N'') + N') AS ids'
FROM sys.tables t
    JOIN sys.columns c ON c.object_id = t.object_id
WHERE t.schema_id = SCHEMA_ID() AND c.name = N'tenant_id' AND TYPE_NAME(c.user_type_id) IN (N'bigint', N'int', N'smallint');
EXEC sp_executesql @sql, N'@used bigint OUTPUT', @used = @used OUTPUT;
IF @used > IDENT_CURRENT(N'system_tenant')
BEGIN
    DBCC CHECKIDENT (N'system_tenant', RESEED, @used) WITH NO_INFOMSGS;
END;
IF @used IS NULL OR IDENT_CURRENT(N'system_tenant') < @used
BEGIN
    THROW 50000, N'system_tenant 的自增值仍小于已用的最大租户编号', 1;
END;
SELECT CONCAT(CAST(IDENT_CURRENT(N'system_tenant') AS bigint), '|', (SELECT MAX(id) FROM system_tenant), '|', (SELECT MAX(tenant_id) FROM system_role));
GO
