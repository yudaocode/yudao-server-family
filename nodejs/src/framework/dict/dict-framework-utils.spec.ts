import { describe, expect, it } from 'vitest';

import type { DictDataItem, DictDataSource } from './dict-data-source.js';
import { DictFrameworkUtils } from './dict-framework-utils.js';

/** 内存里的字典数据来源（system 的真实实现读 system_dict_data，由 E2E 覆盖），记录每个类型被取了几次。 */
class MemorySource implements DictDataSource {
  readonly calls: string[] = [];
  constructor(private readonly data: Record<string, readonly DictDataItem[]>) {}

  getDictDataList(dictType: string): Promise<readonly DictDataItem[]> {
    this.calls.push(dictType);
    return Promise.resolve(this.data[dictType] ?? []);
  }
}

const DATA = {
  common_status: [
    { value: '0', label: '开启' },
    { value: '1', label: '关闭' },
    // 同值同标签的重复数据：取第一条
    { value: '0', label: '重复开启' },
    { value: '2', label: '开启' },
  ],
  infra_boolean_string: [
    { value: 'true', label: '是' },
    { value: 'false', label: '否' },
  ],
};

describe('DictFrameworkUtils', () => {
  it('按值取第一条数据的标签，值按 String.valueOf 比较（整数、Long、布尔、字符串）', async () => {
    const dicts = new DictFrameworkUtils(new MemorySource(DATA)).session();
    expect(await dicts.parseDictDataLabel('common_status', 0)).toBe('开启');
    expect(await dicts.parseDictDataLabel('common_status', '1')).toBe('关闭');
    expect(await dicts.parseDictDataLabel('common_status', 2n)).toBe('开启');
    expect(await dicts.parseDictDataLabel('infra_boolean_string', true)).toBe('是');
    expect(await dicts.parseDictDataLabel('infra_boolean_string', false)).toBe('否');
  });

  it('找不到值、找不到字典类型时为 null', async () => {
    const dicts = new DictFrameworkUtils(new MemorySource(DATA)).session();
    expect(await dicts.parseDictDataLabel('common_status', 9)).toBeNull();
    expect(await dicts.parseDictDataLabel('no_such_type', 0)).toBeNull();
    // 值是文本比较：'00' 不等于 '0'
    expect(await dicts.parseDictDataLabel('common_status', '00')).toBeNull();
  });

  it('按标签取第一条数据的值，标签区分大小写与空白，标签为 null 时为 null', async () => {
    const dicts = new DictFrameworkUtils(new MemorySource(DATA)).session();
    expect(await dicts.parseDictDataValue('common_status', '开启')).toBe('0');
    expect(await dicts.parseDictDataValue('common_status', '重复开启')).toBe('0');
    expect(await dicts.parseDictDataValue('common_status', '开启 ')).toBeNull();
    expect(await dicts.parseDictDataValue('common_status', '不存在')).toBeNull();
    expect(await dicts.parseDictDataValue('common_status', null)).toBeNull();
  });

  it('一次导出或导入内同一字典类型只取一次，不同会话各取各的（不跨请求缓存）', async () => {
    const source = new MemorySource(DATA);
    const utils = new DictFrameworkUtils(source);
    const first = utils.session();
    await Promise.all([first.parseDictDataLabel('common_status', 0), first.parseDictDataValue('common_status', '关闭')]);
    await first.parseDictDataLabel('common_status', 1);
    expect(source.calls).toEqual(['common_status']);
    await utils.session().parseDictDataLabel('common_status', 1);
    expect(source.calls).toEqual(['common_status', 'common_status']);
  });

  it('取数失败不缓存，下一次重新取', async () => {
    let attempts = 0;
    const flaky: DictDataSource = {
      getDictDataList: () => {
        attempts++;
        return attempts === 1 ? Promise.reject(new Error('数据库暂时不可用')) : Promise.resolve([{ value: '1', label: '是' }]);
      },
    };
    const dicts = new DictFrameworkUtils(flaky).session();
    await expect(dicts.parseDictDataLabel('t', 1)).rejects.toThrow('数据库暂时不可用');
    expect(await dicts.parseDictDataLabel('t', 1)).toBe('是');
  });
});
