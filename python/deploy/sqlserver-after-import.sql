-- Python 服务部署到 SQL Server 时由部署方执行的自增值校准，用途同 postgresql-after-import.sql：根 SQL 不改，服务启动不改库、不执行。
-- 导入根 sql/sqlserver/ruoyi-vue-pro.sql 之后、首次经接口创建租户之前执行一次；只前移、可重复执行。
--
-- system_tenant 的自增值停在 166，而种子 system_role 已有租户编号 167～172 的「租户管理员」：不执行时前六次创建租户都报
-- 1_002_002_001「已经存在名为【租户管理员】的角色」，整体回滚而自增值照样前移。脚本把自增值推到 system_tenant 与当前 schema
-- 里所有整数 tenant_id 列已用的最大编号。令牌表各用自己的自增主键，不需要处理。
--
-- 前提：导入已提交，会创建租户或写带 tenant_id 表的程序都已停止。账号要能读这些表，并且是 db_owner、db_ddladmin 成员或
-- system_tenant 的所有者（DBCC CHECKIDENT 的要求）。
--
-- 执行：sqlcmd -b -h -1 -W -d <库名> -i python/deploy/sqlserver-after-import.sql
-- 输出「system_tenant next=<下一个编号> used=<已用的最大编号>」，原样导入后执行为 next=173 used=172。
SET NOCOUNT ON;
SET XACT_ABORT ON;
DECLARE @schema nvarchar(258) = QUOTENAME(SCHEMA_NAME()), @used bigint, @sql nvarchar(max);
SELECT @sql = N'SELECT @used = MAX(id) FROM (SELECT MAX(id) AS id FROM ' + @schema + N'.system_tenant'
    + STRING_AGG(CAST(N' UNION ALL SELECT MAX(tenant_id) FROM ' + @schema + N'.' + QUOTENAME(t.name) AS nvarchar(max)), N'') + N') AS ids'
FROM sys.tables t
    JOIN sys.columns c ON c.object_id = t.object_id
WHERE t.schema_id = SCHEMA_ID() AND c.name = N'tenant_id' AND TYPE_NAME(c.user_type_id) IN (N'bigint', N'int', N'smallint');
EXEC sp_executesql @sql, N'@used bigint OUTPUT', @used = @used OUTPUT;
IF @used > IDENT_CURRENT(N'system_tenant')
    DBCC CHECKIDENT (N'system_tenant', RESEED, @used) WITH NO_INFOMSGS;
SELECT CONCAT('system_tenant next=', CAST(IDENT_CURRENT(N'system_tenant') + IDENT_INCR(N'system_tenant') AS bigint), ' used=', @used);
GO
