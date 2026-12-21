import { describe, expect, it } from 'vitest';

import { ZoneClock } from '../../db/zone-clock.js';
import { ServiceException, SystemError } from '../../common/exception/service-exception.js';
import { coerceField, type DateTimeInput, decodeJsonBytes, javaParseInteger, JsonNumber, localDateTimeText, requireObject } from './json-decode.js';

const decode = (text: string) => decodeJsonBytes(Buffer.from(text, 'utf8'));

function messageOf(action: () => unknown): string {
  try {
    action();
  } catch (error) {
    if (error instanceof ServiceException) {
      return `${error.code}:${error.message}`;
    }
    if (error instanceof SystemError) {
      return 'system';
    }
    throw error;
  }
  return 'ok';
}

describe('decodeJsonBytes', () => {
  it('保留数字原文，跳过 BOM，忽略根值之后的输入', () => {
    const value = requireObject(decode('\uFEFF{"id": 9007199254740993, "x": 1.50} trailing'));
    expect(value.id).toEqual(new JsonNumber('9007199254740993'));
    expect(value.x).toEqual(new JsonNumber('1.50'));
  });

  it('请求体缺失、只有空白、语法错误、根值不是对象', () => {
    expect(messageOf(() => decode(''))).toBe('400:请求参数类型错误: request body 缺失');
    expect(messageOf(() => decode('null'))).toBe('400:请求参数类型错误: request body 缺失');
    expect(messageOf(() => decode(' \n'))).toBe('400:请求参数类型错误');
    expect(messageOf(() => decode('{"a":'))).toBe('system');
    expect(messageOf(() => requireObject(decode('[1]')))).toBe('400:请求参数类型错误');
  });
});

describe('coerceField', () => {
  it('字符串字段接受数字与布尔的原文，拒绝对象', () => {
    expect(coerceField('string', new JsonNumber('1.0'), 'name')).toBe('1.0');
    expect(coerceField('string', true, 'name')).toBe('true');
    expect(messageOf(() => coerceField('string', { a: null }, 'name'))).toBe('400:请求参数类型错误:name');
  });

  it('整数字段按 Jackson：字符串去空白解析，小数截断，越界为系统异常', () => {
    expect(coerceField('integer', ' 12 ', 'n')).toBe(12);
    expect(coerceField('integer', '', 'n')).toBeNull();
    expect(coerceField('integer', new JsonNumber('3.9'), 'n')).toBe(3);
    expect(messageOf(() => coerceField('integer', 'abc', 'n'))).toBe('400:请求参数类型错误:abc');
    expect(messageOf(() => coerceField('integer', new JsonNumber('2147483648'), 'n'))).toBe('system');
    expect(messageOf(() => coerceField('integer', false, 'n'))).toBe('400:请求参数类型错误:n');
  });

  it('长整数字段保留 bigint 精度', () => {
    expect(coerceField('long', new JsonNumber('9223372036854775807'), 'id')).toBe(9223372036854775807n);
  });

  it('布尔字段', () => {
    expect(coerceField('boolean', 'TRUE', 'b')).toBe(true);
    expect(coerceField('boolean', new JsonNumber('0'), 'b')).toBe(false);
    expect(messageOf(() => coerceField('boolean', 'yes', 'b'))).toBe('400:请求参数类型错误:yes');
  });

  it('List<String> 只接受数组，成员按字符串转换并保留 null', () => {
    expect(coerceField('stringList', ['a', null, new JsonNumber('1'), true], 'w')).toEqual(['a', null, '1', 'true']);
    expect(coerceField('stringList', null, 'w')).toBeNull();
    expect(messageOf(() => coerceField('stringList', 'a', 'w'))).toBe('400:请求参数类型错误:w');
    expect(messageOf(() => coerceField('stringList', [{}], 'w'))).toBe('400:请求参数类型错误:w[0]');
  });

  it('LocalDateTime：毫秒时间戳与带偏移的 ISO 是时刻，其余是本地时间文本', () => {
    expect(coerceField('dateTime', new JsonNumber('1700000000000'), 't')).toEqual(new Date(1700000000000));
    expect(coerceField('dateTime', ' -1 ', 't')).toEqual(new Date(-1));
    expect(coerceField('dateTime', '2026-01-02T03:04:05.123Z', 't')).toEqual(new Date(Date.UTC(2026, 0, 2, 3, 4, 5, 123)));
    expect(coerceField('dateTime', '2026-01-02T03:04+08:00', 't')).toEqual(new Date(Date.UTC(2026, 0, 1, 19, 4)));
    expect(coerceField('dateTime', '2026-01-02T03:04', 't')).toBe('2026-01-02 03:04:00');
    expect(coerceField('dateTime', '2026-01-02T03:04:05.123456789', 't')).toBe('2026-01-02 03:04:05.123456789');
    expect(coerceField('dateTime', '2026-01-02 03:04:05', 't')).toBe('2026-01-02 03:04:05');
    expect(coerceField('dateTime', '2026-01-02 03:04', 't')).toBe('2026-01-02 03:04:00');
    expect(coerceField('dateTime', '2026-01-02', 't')).toBe('2026-01-02 00:00:00');
    expect(coerceField('dateTime', '2026/01/02', 't')).toBe('2026-01-02 00:00:00');
    expect(coerceField('dateTime', '2026/01/02 03:04:05', 't')).toBe('2026-01-02 03:04:05');
    expect(coerceField('dateTime', '  ', 't')).toBeNull();
    expect(coerceField('dateTime', null, 't')).toBeNull();
  });

  it('LocalDateTime 无法解析、越界与非标量为系统异常', () => {
    for (const value of ['2026-02-30', '2026-01-02T24:00', '2026/01/02 03:04', 'abc', '9223372036854775808', '2026-1-2', true]) {
      expect(messageOf(() => coerceField('dateTime', value, 't'))).toBe('system');
    }
    expect(messageOf(() => coerceField('dateTime', [], 't'))).toBe('system');
    expect(messageOf(() => coerceField('dateTime', new JsonNumber('1.5'), 't'))).toBe('system');
  });

  it('LocalDateTime ISO_DATE_TIME 的区域名与大小写（e2e test_binding_regressions.test_expire_time）', () => {
    const instant = new Date(Date.UTC(2099, 0, 1, 2, 20, 30));
    expect(coerceField('dateTime', '2099-01-01T07:50:30+05:30[Asia/Kolkata]', 't')).toEqual(instant);
    expect(coerceField('dateTime', '2099-01-01T07:50:30+05:30[Asia/Calcutta]', 't')).toEqual(instant);
    expect(coerceField('dateTime', '2099-01-01t11:20:30+09:00[Asia/Tokyo]', 't')).toEqual(instant);
    expect(coerceField('dateTime', '2099-01-01T02:20:30z', 't')).toEqual(instant);
    // 区域名区分大小写、须跟在偏移后；只有小写 t 的文本不进 ISO 分支
    for (const value of ['2099-01-01T02:20:30z[utc]', '2099-01-01T02:20:30[Asia/Tokyo]', '2099-01-01T02:20:30Z[Foo/Bar]', '2099-01-01t02:20:30']) {
      expect(messageOf(() => coerceField('dateTime', value, 't'))).toBe('system');
    }
  });

  it('LocalDateTime 偏移以 ±18:00 为界（ZoneOffset）', () => {
    expect(coerceField('dateTime', '2026-01-02T03:04:05+18:00', 't')).toEqual(new Date(Date.UTC(2026, 0, 1, 9, 4, 5)));
    expect(coerceField('dateTime', '2026-01-02T03:04:05-18:00', 't')).toEqual(new Date(Date.UTC(2026, 0, 2, 21, 4, 5)));
    expect(coerceField('dateTime', '2026-01-02T03:04:05+17:59:59', 't')).toEqual(new Date(Date.UTC(2026, 0, 1, 9, 4, 6)));
    for (const value of ['2026-01-02T03:04:05+18:01', '2026-01-02T03:04:05-18:01', '2026-01-02T03:04:05+18:00:01', '2026-01-02T03:04:05+19:00']) {
      expect(messageOf(() => coerceField('dateTime', value, 't'))).toBe('system');
    }
  });

  it('LocalDateTime 只含 hutool 空白字符（全角空格等）时为缺值', () => {
    for (const value of ['\u3000', ' \u3000\t', '\u00a0', '\ufeff']) {
      expect(coerceField('dateTime', value, 't')).toBeNull();
    }
  });

  it.each([
    ['2099-01-01T02:20:30.654321Z', '2099-01-01 10:20:30.654321'],
    ['2099-01-01T10:20:30.123456789+08:00', '2099-01-01 10:20:30.123457'],
    ['2099-01-01T02:20:30.999999900Z', '2099-01-01 10:20:31.000'],
    ['2099-12-31T23:59:59.999999500+08:00', '2100-01-01 00:00:00.000'],
    ['2099-01-01T02:20:30.000000500Z', '2099-01-01 10:20:30.000001'],
  ])('带偏移的 LocalDateTime 按 JDBC 舍入到微秒：%s', (value, expected) => {
    const input = coerceField('dateTime', value, 'expireTime') as DateTimeInput;
    expect(localDateTimeText(input, new ZoneClock('Asia/Shanghai'))).toBe(expected);
  });

  it('localDateTimeText 按时区换算时刻', () => {
    const clock = new ZoneClock('Asia/Shanghai');
    expect(localDateTimeText(new Date(Date.UTC(2026, 0, 1, 16)), clock)).toBe('2026-01-02 00:00:00.000');
    expect(localDateTimeText('2026-01-02 03:04:05', clock)).toBe('2026-01-02 03:04:05');
  });
});

describe('javaParseInteger', () => {
  it('接受 Unicode 十进制数字与符号', () => {
    expect(javaParseInteger('+١٢', -100n, 100n)).toBe(12n);
    expect(javaParseInteger('-', -100n, 100n)).toBeNull();
    expect(javaParseInteger('101', -100n, 100n)).toBeNull();
  });
});
