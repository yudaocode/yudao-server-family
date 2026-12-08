<?php if ((($ctx->dbType === 'MYSQL') || ($ctx->dbType === 'OCEAN_BASE'))): ?>
-- 菜单 SQL
INSERT INTO system_menu(
    name, permission, type, sort, parent_id,
    path, icon, component, status, component_name
)
VALUES (
    '<?= $ctx->table->classComment ?>管理', '', 2, 0, <?= $ctx->parentMenuId ?>,
    '<?= $ctx->simpleClassNameStrikeCase ?>', '', '<?= $ctx->table->moduleName ?>/<?= $ctx->table->businessName ?>/index', 0, '<?= $ctx->table->className ?>'
);

-- 按钮父菜单ID
SELECT @parentId := LAST_INSERT_ID();

-- 按钮 SQL
<?php foreach ($ctx->functions as $f): ?>
INSERT INTO system_menu(
    name, permission, type, sort, parent_id,
    path, icon, component, status
)
VALUES (
    '<?= $ctx->table->classComment ?><?= $f->name ?>', '<?= $ctx->permissionPrefix ?>:<?= $f->op ?>', 3, <?= $f->count ?>, @parentId,
    '', '', '', 0
);
<?php endforeach ?>
<?php elseif ((($ctx->dbType === 'ORACLE') || ($ctx->dbType === 'DM') || ($ctx->dbType === 'OSCAR'))): ?>
-- 菜单 SQL
INSERT INTO system_menu(
    name, permission, type, sort, parent_id,
    path, icon, component, status, component_name
)
VALUES (
    '<?= $ctx->table->classComment ?>管理', '', 2, 0, <?= $ctx->parentMenuId ?>,
    '<?= $ctx->simpleClassNameStrikeCase ?>', '', '<?= $ctx->table->moduleName ?>/<?= $ctx->table->businessName ?>/index', 0, '<?= $ctx->table->className ?>'
);

-- 按钮父菜单ID
-- 说明：Oracle/达梦/神通 使用序列获取上一个插入的 ID
<?php if (($ctx->dbType === 'OSCAR')): ?>
-- 注意：神通需要 system_menu 的 id 默认使用 system_menu_seq 序列，参见 sql/tools/README.md 的神通部分
<?php endif ?>
DECLARE
    v_parent_id NUMBER;
BEGIN
    SELECT system_menu_seq.CURRVAL INTO v_parent_id FROM DUAL;
    -- 按钮 SQL
<?php foreach ($ctx->functions as $f): ?>
    INSERT INTO system_menu(
        name, permission, type, sort, parent_id,
        path, icon, component, status
    )
    VALUES (
        '<?= $ctx->table->classComment ?><?= $f->name ?>', '<?= $ctx->permissionPrefix ?>:<?= $f->op ?>', 3, <?= $f->count ?>, v_parent_id,
        '', '', '', 0
    );
<?php endforeach ?>
END;
/
<?php elseif ((($ctx->dbType === 'POSTGRE_SQL') || ($ctx->dbType === 'KINGBASE_ES'))): ?>
-- 菜单 SQL
INSERT INTO system_menu(
    name, permission, type, sort, parent_id,
    path, icon, component, status, component_name
)
VALUES (
    '<?= $ctx->table->classComment ?>管理', '', 2, 0, <?= $ctx->parentMenuId ?>,
    '<?= $ctx->simpleClassNameStrikeCase ?>', '', '<?= $ctx->table->moduleName ?>/<?= $ctx->table->businessName ?>/index', 0, '<?= $ctx->table->className ?>'
);

-- 按钮父菜单ID
-- 说明：PostgreSQL/KingbaseES 使用 lastval() 获取上一个插入的序列值
DO $$
DECLARE
    v_parent_id BIGINT;
BEGIN
    v_parent_id := lastval();
    -- 按钮 SQL
<?php foreach ($ctx->functions as $f): ?>
    INSERT INTO system_menu(
        name, permission, type, sort, parent_id,
        path, icon, component, status
    )
    VALUES (
        '<?= $ctx->table->classComment ?><?= $f->name ?>', '<?= $ctx->permissionPrefix ?>:<?= $f->op ?>', 3, <?= $f->count ?>, v_parent_id,
        '', '', '', 0
    );
<?php endforeach ?>
END $$;
<?php elseif ((($ctx->dbType === 'SQL_SERVER') || ($ctx->dbType === 'SQL_SERVER2005'))): ?>
-- 菜单 SQL
INSERT INTO system_menu(
    name, permission, type, sort, parent_id,
    path, icon, component, status, component_name
)
VALUES (
    '<?= $ctx->table->classComment ?>管理', '', 2, 0, <?= $ctx->parentMenuId ?>,
    '<?= $ctx->simpleClassNameStrikeCase ?>', '', '<?= $ctx->table->moduleName ?>/<?= $ctx->table->businessName ?>/index', 0, '<?= $ctx->table->className ?>'
);

-- 按钮父菜单ID
-- 说明：SQL Server 使用 SCOPE_IDENTITY() 获取上一个插入的自增 ID
DECLARE @parentId BIGINT;
SET @parentId = SCOPE_IDENTITY();

-- 按钮 SQL
<?php foreach ($ctx->functions as $f): ?>
INSERT INTO system_menu(
    name, permission, type, sort, parent_id,
    path, icon, component, status
)
VALUES (
    '<?= $ctx->table->classComment ?><?= $f->name ?>', '<?= $ctx->permissionPrefix ?>:<?= $f->op ?>', 3, <?= $f->count ?>, @parentId,
    '', '', '', 0
);
<?php endforeach ?>
<?php else: ?>
-- !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!
-- 注意：当前数据库类型 <?= $ctx->dbType ?> 暂不支持自动生成菜单 SQL
-- 请参考以下 MySQL 语法，手动修改为您的数据库对应的语法
-- !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!

-- 菜单 SQL
INSERT INTO system_menu(
    name, permission, type, sort, parent_id,
    path, icon, component, status, component_name
)
VALUES (
    '<?= $ctx->table->classComment ?>管理', '', 2, 0, <?= $ctx->parentMenuId ?>,
    '<?= $ctx->simpleClassNameStrikeCase ?>', '', '<?= $ctx->table->moduleName ?>/<?= $ctx->table->businessName ?>/index', 0, '<?= $ctx->table->className ?>'
);

-- 按钮父菜单ID
-- TODO: 请根据您的数据库类型，修改获取上一个插入 ID 的方式
-- MySQL: SELECT @parentId := LAST_INSERT_ID();
-- Oracle: SELECT system_menu_seq.CURRVAL INTO v_parent_id FROM DUAL;
-- PostgreSQL: SELECT lastval() INTO v_parent_id;
-- SQL Server: SET @parentId = SCOPE_IDENTITY();
SELECT @parentId := LAST_INSERT_ID();

-- 按钮 SQL
<?php foreach ($ctx->functions as $f): ?>
INSERT INTO system_menu(
    name, permission, type, sort, parent_id,
    path, icon, component, status
)
VALUES (
    '<?= $ctx->table->classComment ?><?= $f->name ?>', '<?= $ctx->permissionPrefix ?>:<?= $f->op ?>', 3, <?= $f->count ?>, @parentId,
    '', '', '', 0
);
<?php endforeach ?>
<?php endif ?>
