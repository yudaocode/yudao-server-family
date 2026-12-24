import { describe, expect, it, vi } from 'vitest';

import { dispatchOperateLogs, OperateLogDiff, type OperateLogRequest, type OperateLogWriter } from './operate-log.js';

describe('OperateLogDiff', () => {
  it('按 mzt-biz-log 的 _DIFF 格式输出', () => {
    const diff = new OperateLogDiff()
      .scalar('name', '角色名称', 'a', 'b')
      .scalar('code', '角色标志', 'x', 'x')
      .scalar('remark', '备注', '旧', null)
      .scalar('sort', '显示顺序', null, '3')
      .scalarShown('deptId', '部门', '1', '2', '研发', '测试')
      .set('postIds', '岗位', ['董事长', 'CEO'], ['员工']);
    expect(diff.toString()).toBe(
      '【部门】从【研发】修改为【测试】；【角色名称】从【a】修改为【b】；【岗位】添加了【董事长，CEO】删除了【员工】；' +
        '删除了【备注】：【旧】；【显示顺序】从【空】修改为【3】',
    );
  });

  it('集合元素都是空串时按空内容处理', () => {
    expect(new OperateLogDiff().set('postIds', '岗位', [''], []).toString()).toBe('');
    expect(new OperateLogDiff().set('postIds', '岗位', ['', ''], []).toString()).toBe('【岗位】添加了【，】');
  });
});

describe('dispatchOperateLogs', () => {
  const request: OperateLogRequest = { userId: 7n, userType: 2, method: 'POST', url: '/x', userIp: '127.0.0.1', userAgent: 'ua' };
  const record = { type: 'T', subType: 'S', bizId: 1n, action: 'a' };

  it('匿名请求、没有租户或没有记录时不写', async () => {
    const writer: OperateLogWriter = { createOperateLog: vi.fn(() => Promise.resolve()) };
    await dispatchOperateLogs(writer, 1n, { ...request, userId: null }, record);
    await dispatchOperateLogs(writer, null, request, record);
    await dispatchOperateLogs(writer, 1n, request);
    expect(writer.createOperateLog).not.toHaveBeenCalled();
  });

  it('写入失败只丢这一条，不抛出，也不影响后面的记录', async () => {
    const createOperateLog = vi.fn(() => Promise.resolve()).mockRejectedValueOnce(new Error('Data too long'));
    const second = { ...record, bizId: 2n };
    await expect(dispatchOperateLogs({ createOperateLog }, 1n, request, record, second)).resolves.toBeUndefined();
    expect(createOperateLog.mock.calls).toEqual([
      [1n, request, record],
      [1n, request, second],
    ]);
  });
});
