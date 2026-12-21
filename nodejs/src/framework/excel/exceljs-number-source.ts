/**
 * 数值单元格的 `<v>` 原文。
 *
 * Fesod 2.1.0 `CellTagHandler#endElement` 对数值单元格（t 缺省或为 n，含公式的数值缓存值）取 `<v>` 原文
 * `new BigDecimal(原文).round(15 位有效数字、HALF_UP)`，再交给转换器。ExcelJS 4.4.0 在 `CellXform#parseClose` 里 `parseFloat`，
 * 公开 API 只给 double：从第 16 位有效数字起，double 的舍入或它的最短十进制表示就可能改动舍入位。所以在 `parseFloat` 之前
 * 取下原文，随单元格模型经 `Cell#model` 记到该单元格上（nodejs/AGENTS.md 第 11 节，样板 `test/excel-compat/exceljs-user.mjs`）。
 *
 * 依赖 ExcelJS 4.4.0 的内部结构（package.json 固定版本），版本不符或结构不符时导入本模块即报错，不退回 double。
 * 导入本模块会改动 ExcelJS 的两个原型方法（进程内一次，幂等）。
 */
import { createRequire } from 'node:module';

import type { Cell } from 'exceljs';

const require = createRequire(import.meta.url);

const EXPECTED_VERSION = '4.4.0';
const version = (require('exceljs/package.json') as { version: string }).version;
if (version !== EXPECTED_VERSION) {
  throw new Error(`数值原文的读取依赖 ExcelJS ${EXPECTED_VERSION} 内部结构，当前是 ${version}`);
}

const NUMBER_SOURCE = Symbol('numberSource');

interface CellXformState {
  t?: string;
  model: { value?: unknown; [NUMBER_SOURCE]?: string };
}

interface CellXformPrototype {
  parseClose(this: CellXformState, name: string): boolean;
}

interface CellPrototype {
  model?: unknown;
}

/** 单元格 → 读取时 `<v>` 的原文（只有 ExcelJS 按数值 parseFloat 的单元格才有）。 */
const numberSources = new WeakMap<object, string>();

const CellXform = require('exceljs/lib/xlsx/xform/sheet/cell-xform.js') as { prototype: CellXformPrototype };
const CellClass = require('exceljs/lib/doc/cell.js') as { prototype: CellPrototype };

const PATCHED = Symbol.for('yudao.excel.numberSourcePatched');
const patchedFlags = CellXform.prototype as unknown as Record<symbol, boolean | undefined>;

if (patchedFlags[PATCHED] !== true) {
  const parseClose = CellXform.prototype.parseClose;
  if (typeof parseClose !== 'function') {
    throw new Error('ExcelJS CellXform#parseClose 不存在，无法记录数值原文');
  }
  CellXform.prototype.parseClose = function parseCloseKeepingNumberText(this: CellXformState, name: string): boolean {
    // 进入 parseClose('c') 时 model.value 仍是 <v> 的原文（saxes 已解码实体）；t 缺省或为 n 时原实现按数值 parseFloat
    const source =
      name === 'c' && (this.t === undefined || this.t === 'n') && typeof this.model.value === 'string' ? this.model.value : undefined;
    const result = parseClose.call(this, name);
    if (source !== undefined) {
      this.model[NUMBER_SOURCE] = source;
    }
    return result;
  };
  const descriptor = Object.getOwnPropertyDescriptor(CellClass.prototype, 'model');
  if (!descriptor?.set) {
    throw new Error('ExcelJS Cell#model 不是访问器，无法记录数值原文');
  }
  const originalSet = descriptor.set;
  Object.defineProperty(CellClass.prototype, 'model', {
    ...descriptor,
    set(this: object, value: { [NUMBER_SOURCE]?: string } | undefined) {
      originalSet.call(this, value);
      const source = value?.[NUMBER_SOURCE];
      if (source === undefined) {
        numberSources.delete(this);
      } else {
        numberSources.set(this, source);
      }
    },
  });
  patchedFlags[PATCHED] = true;
}

/** 数值单元格读取时的 `<v>` 原文；不是按数值解析的单元格为 undefined。 */
export function numberSourceOf(cell: Cell): string | undefined {
  return numberSources.get(cell);
}
