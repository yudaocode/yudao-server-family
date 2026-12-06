import { describe, expect, it } from 'vitest';

import { joinWebsites, splitWebsites } from './tenant-admin.repository.js';

describe('websites 列（StringListTypeHandler）', () => {
  it('读取按 StrUtil.splitTrim：去首尾空白（含全角空格）、丢弃空项，NULL 为 null', () => {
    expect(splitWebsites(' a.com ,, b.com,　,c.com ')).toEqual(['a.com', 'b.com', 'c.com']);
    expect(splitWebsites('')).toEqual([]);
    expect(splitWebsites(null)).toBeNull();
  });

  it('写入按 CollUtil.join：null 成员写成文本 null', () => {
    expect(joinWebsites(['a.com', null, 'b.com'])).toBe('a.com,null,b.com');
    expect(joinWebsites([])).toBe('');
  });
});
