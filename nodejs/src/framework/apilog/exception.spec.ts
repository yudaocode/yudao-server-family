import { describe, expect, it } from 'vitest';

import { exceptionColumns, parseFrame } from './exception.js';

/** V8 只截取出错位置附近的原文，探针要短，保证消息里完整出现。 */
const PROBE = 'zqk7';

function syntaxErrorOf(text: string): SyntaxError {
  try {
    JSON.parse(text);
  } catch (error) {
    if (error instanceof SyntaxError) {
      return error;
    }
  }
  throw new Error('应当是语法错误');
}

describe('exceptionColumns', () => {
  it('SyntaxError 的请求体原文不进入任何异常列', () => {
    const syntax = syntaxErrorOf(`{"a":${PROBE}}`);
    // 前提：V8 的消息确实带了原文
    expect(syntax.message).toContain(PROBE);
    const columns = exceptionColumns(new Error('请求体 JSON 格式不正确', { cause: syntax }));
    expect(JSON.stringify(columns)).not.toContain(PROBE);
    expect(columns.message).toBe('Error: 请求体 JSON 格式不正确');
    expect(columns.rootCauseMessage).toMatch(/^SyntaxError: \[已省略语法错误原文\]/);
    expect(columns.stackTrace).toContain('\nCaused by: SyntaxError: [已省略语法错误原文]');
  });

  it('调用帧只留文件名、行与列，不带部署目录', () => {
    expect(parseFrame('    at Foo.bar (/srv/app/dist/infra/foo.js:12:34)')).toEqual({
      function: 'Foo.bar',
      location: 'foo.js:12:34',
      file: 'foo.js',
      line: 12,
    });
    expect(parseFrame('    at C:\\app\\dist\\main.js:3:5')).toEqual({ function: '', location: 'main.js:3:5', file: 'main.js', line: 3 });
    const columns = exceptionColumns(new Error('boom'));
    expect(columns.fileName).toBe('exception.spec.ts');
    for (const line of columns.stackTrace.split('\n').filter((item) => item.startsWith('\tat '))) {
      expect(line).not.toMatch(/[/\\]/);
    }
  });

  it('消息里以 at 开头的行不当作调用帧', () => {
    const columns = exceptionColumns(new Error('第一行\n    at Evil.frame (/x/evil.js:1:1)'));
    expect(columns.className).not.toBe('Evil');
    expect(columns.fileName).toBe('exception.spec.ts');
  });
});
