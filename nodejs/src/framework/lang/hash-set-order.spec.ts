import { describe, expect, it } from 'vitest';

import { hashSetOrder } from './hash-set-order.js';

describe('hashSetOrder', () => {
  it('与 Java HashSet<Long> 的遍历顺序一致并去重', () => {
    const cases: Array<[number[], number[]]> = [
      [
        [1, 2, 17, 3, 33],
        [1, 17, 33, 2, 3],
      ],
      [
        [100, 5, 1024, 2048, 7, 16, 32, 48, 64],
        [1024, 2048, 16, 32, 48, 64, 100, 5, 7],
      ],
      [
        [25, 24, 23, 22, 21, 20, 19, 18, 17, 16, 15, 14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1],
        [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25],
      ],
      [
        [5000000000, 1, -1, 65536, 65537, 131072],
        [-1, 65537, 1, 65536, 131072, 5000000000],
      ],
      [
        [3, 3, 1, 1],
        [1, 3],
      ],
    ];
    for (const [input, want] of cases) {
      expect(hashSetOrder(input.map(BigInt))).toEqual(want.map(BigInt));
    }
  });

  it('null 成员按 hash 0 放在 0 号桶（同桶按插入顺序）', () => {
    expect(hashSetOrder([139n, null])).toEqual([null, 139n]);
    expect(hashSetOrder([16n, null, 1n])).toEqual([16n, null, 1n]);
    expect(hashSetOrder([null, null])).toEqual([null]);
  });
});
