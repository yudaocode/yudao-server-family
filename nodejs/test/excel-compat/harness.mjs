// 样板脚本共用：本轮输出目录（run.sh 每次新建，经 EXCEL_COMPAT_OUT 传入，不复用旧产物）与精确 JSON。
// Long 字段（deptId、id）一律按十进制文本对照：写出时 bigint 转文本；读入时这些字段的 JSON 数字按原文（context.source）
// 转文本，其它整数字面量超出 ±(2^53-1) 时报错，避免 JSON.parse 先把 Java 的 Long 舍入成 double 再比较。
import { isAbsolute, join } from 'node:path';

export const LONG_KEYS = new Set(['deptId', 'id']);

/** 本轮输出目录下的路径；未经 run.sh 设置时报错，不回退到共享目录。 */
export function outPath(...names) {
  const dir = process.env.EXCEL_COMPAT_OUT;
  if (!dir || !isAbsolute(dir)) {
    throw new Error('需要 EXCEL_COMPAT_OUT（本轮输出目录的绝对路径，由 run.sh 设置）');
  }
  return join(dir, ...names);
}

export function stringifyExact(value, space) {
  return JSON.stringify(value, (_key, v) => (typeof v === 'bigint' ? v.toString() : v), space);
}

export function parseExact(text) {
  return JSON.parse(text, (key, value, context) => {
    if (typeof value !== 'number') {
      return value;
    }
    const source = context?.source;
    if (source === undefined) {
      throw new Error('当前 Node 的 JSON.parse 不提供 context.source，无法精确读取整数');
    }
    const integral = /^-?\d+$/.test(source);
    if (LONG_KEYS.has(key)) {
      if (!integral) {
        throw new Error(`Long 字段 ${key} 不是整数：${source}`);
      }
      return source;
    }
    if (integral && !Number.isSafeInteger(value)) {
      throw new Error(`字段 ${key} 的整数 ${source} 超出 ±(2^53-1)，按 number 读会丢精度`);
    }
    return value;
  });
}

/** 行数据转成对照形式：bigint 为十进制文本。 */
export function exactRows(rows) {
  return parseExact(stringifyExact(rows));
}
