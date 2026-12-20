import { describe, expect, it } from 'vitest';

import { SystemError } from '../../framework/common/exception/service-exception.js';
import { buildCommandStats } from './redis-monitor.js';

describe('RedisConvert#build', () => {
  it('command 去掉 cmdstat_，calls、usec 按 Long#valueOf 解析', () => {
    expect(
      buildCommandStats([
        { key: 'cmdstat_info', value: 'calls=12,usec=345,usec_per_call=28.75,rejected_calls=0,failed_calls=0' },
        { key: 'cmdstat_config|get', value: 'calls=+3,usec=-0,usec_per_call=1.00' },
        { key: 'other', value: 'calls=1,usec=2,' },
      ]),
    ).toEqual([
      { command: 'info', calls: 12n, usec: 345n },
      { command: 'config|get', calls: 3n, usec: 0n },
      { command: '', calls: 1n, usec: 2n },
    ]);
  });

  it('取不到或不是整数时按系统异常（NumberFormatException）', () => {
    const cases: Array<[string, string]> = [
      ['calls=1', 'Cannot parse null string: null'],
      ['usec=1,calls=x,', 'For input string: "x"'],
      ['calls=9223372036854775808,usec=1,', 'For input string: "9223372036854775808"'],
      ['calls=,usec=1,', 'For input string: ""'],
    ];
    for (const [value, message] of cases) {
      expect(() => buildCommandStats([{ key: 'cmdstat_x', value }]), value).toThrow(SystemError);
      expect(() => buildCommandStats([{ key: 'cmdstat_x', value }]), value).toThrow(message);
    }
  });
});
