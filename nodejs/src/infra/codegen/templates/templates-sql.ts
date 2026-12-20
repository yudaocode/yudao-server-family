/**
 * codegen/sql/sql.vm：菜单与按钮的 SQL，按数据库类型选择取上一个插入编号的写法。
 */
import type { GenContext, GenFunction } from '../engine/engine.js';

/** 菜单 SQL（各数据库相同）与「按钮父菜单ID」标题。 */
function menu(ctx: GenContext): string {
  const { table } = ctx;
  return (
    '-- 菜单 SQL\n' +
    'INSERT INTO system_menu(\n' +
    '    name, permission, type, sort, parent_id,\n' +
    '    path, icon, component, status, component_name\n' +
    ')\n' +
    'VALUES (\n' +
    `    '${table.classComment}管理', '', 2, 0, ${ctx.parentMenuId},\n` +
    `    '${ctx.simpleClassNameStrikeCase}', '', '${table.moduleName}/${table.businessName}/index', 0, '${table.className}'\n` +
    ');\n' +
    '\n' +
    '-- 按钮父菜单ID\n'
  );
}

/** 一个按钮的 INSERT；indent 为整体缩进，parent 为父菜单编号的写法。 */
function button(ctx: GenContext, fn: GenFunction, indent: string, parent: string): string {
  return (
    `${indent}INSERT INTO system_menu(\n` +
    `${indent}    name, permission, type, sort, parent_id,\n` +
    `${indent}    path, icon, component, status\n` +
    `${indent})\n` +
    `${indent}VALUES (\n` +
    `${indent}    '${ctx.table.classComment}${fn.name}', '${ctx.permissionPrefix}:${fn.op}', 3, ${fn.count}, ${parent},\n` +
    `${indent}    '', '', '', 0\n` +
    `${indent});\n`
  );
}

function buttons(ctx: GenContext, indent: string, parent: string): string {
  return ctx.functions.map((fn) => button(ctx, fn, indent, parent)).join('');
}

export function sqlTemplate(ctx: GenContext): string {
  switch (ctx.dbType) {
    case 'MYSQL':
    case 'OCEAN_BASE':
      return menu(ctx) + 'SELECT @parentId := LAST_INSERT_ID();\n\n-- 按钮 SQL\n' + buttons(ctx, '', '@parentId');
    case 'ORACLE':
    case 'DM':
    case 'OSCAR':
      return (
        menu(ctx) +
        '-- 说明：Oracle/达梦/神通 使用序列获取上一个插入的 ID\n' +
        (ctx.dbType === 'OSCAR' ? '-- 注意：神通需要 system_menu 的 id 默认使用 system_menu_seq 序列，参见 sql/tools/README.md 的神通部分\n' : '') +
        'DECLARE\n' +
        '    v_parent_id NUMBER;\n' +
        'BEGIN\n' +
        '    SELECT system_menu_seq.CURRVAL INTO v_parent_id FROM DUAL;\n' +
        '    -- 按钮 SQL\n' +
        buttons(ctx, '    ', 'v_parent_id') +
        'END;\n' +
        '/\n'
      );
    case 'POSTGRE_SQL':
    case 'KINGBASE_ES':
      return (
        menu(ctx) +
        '-- 说明：PostgreSQL/KingbaseES 使用 lastval() 获取上一个插入的序列值\n' +
        'DO $$\n' +
        'DECLARE\n' +
        '    v_parent_id BIGINT;\n' +
        'BEGIN\n' +
        '    v_parent_id := lastval();\n' +
        '    -- 按钮 SQL\n' +
        buttons(ctx, '    ', 'v_parent_id') +
        'END $$;\n'
      );
    case 'SQL_SERVER':
    case 'SQL_SERVER2005':
      return (
        menu(ctx) +
        '-- 说明：SQL Server 使用 SCOPE_IDENTITY() 获取上一个插入的自增 ID\n' +
        'DECLARE @parentId BIGINT;\n' +
        'SET @parentId = SCOPE_IDENTITY();\n' +
        '\n' +
        '-- 按钮 SQL\n' +
        buttons(ctx, '', '@parentId')
      );
    default:
      return (
        '-- !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!\n' +
        `-- 注意：当前数据库类型 ${ctx.dbType} 暂不支持自动生成菜单 SQL\n` +
        '-- 请参考以下 MySQL 语法，手动修改为您的数据库对应的语法\n' +
        '-- !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!\n' +
        '\n' +
        menu(ctx) +
        '-- TODO: 请根据您的数据库类型，修改获取上一个插入 ID 的方式\n' +
        '-- MySQL: SELECT @parentId := LAST_INSERT_ID();\n' +
        '-- Oracle: SELECT system_menu_seq.CURRVAL INTO v_parent_id FROM DUAL;\n' +
        '-- PostgreSQL: SELECT lastval() INTO v_parent_id;\n' +
        '-- SQL Server: SET @parentId = SCOPE_IDENTITY();\n' +
        'SELECT @parentId := LAST_INSERT_ID();\n' +
        '\n' +
        '-- 按钮 SQL\n' +
        buttons(ctx, '', '@parentId')
      );
  }
}
