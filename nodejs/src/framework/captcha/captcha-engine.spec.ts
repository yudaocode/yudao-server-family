import { describe, expect, it } from 'vitest';

import { CaptchaEngine, type CaptchaType, type GeneratedCaptcha } from './captcha-engine.js';
import { MemoryCaptchaStore } from './captcha-store.js';
import { decrypt, encrypt, parsePoint, parsePoints, pointJson } from './codec.js';

async function setup(type: CaptchaType) {
  const store = new MemoryCaptchaStore();
  const { engine, missing } = await CaptchaEngine.create({ type, waterMark: '芋道源码' }, store);
  expect(missing).toEqual([]);
  const generated = await engine.get();
  if ('code' in generated) {
    throw new Error(`生成失败 ${generated.code}`);
  }
  const stored = store.values.get(`RUNNING:CAPTCHA:${generated.token}`)?.value;
  if (stored === undefined) {
    throw new Error('一级键未写入');
  }
  return { store, engine, generated, stored };
}

function secondKeys(store: MemoryCaptchaStore): string[] {
  return [...store.values.keys()].filter((key) => key.startsWith('RUNNING:CAPTCHA:second-'));
}

function ticketOf(generated: GeneratedCaptcha, plain: string): string {
  return encrypt(`${generated.token}---${plain}`, generated.secretKey);
}

describe('codec', () => {
  it('AES-ECB 加解密互逆，密钥为空白时原样返回', () => {
    const encrypted = encrypt('{"x":1,"y":5}', 'abcdefghijklmnop');
    expect(decrypt(encrypted, 'abcdefghijklmnop')).toBe('{"x":1,"y":5}');
    expect(encrypt('plain', ' ')).toBe('plain');
  });

  it('PointVO#parse 的宽松解析', () => {
    expect(parsePoint('{"secretKey":"k","x":12.9,"y":5}')).toEqual({ secretKey: 'k', x: 12, y: 5 });
    expect(parsePoint('{"x":"1e2"}')).toEqual({ secretKey: '', x: 100, y: 0 });
    expect(parsePoint('{"x":abc}')).toBeNull();
    expect(parsePoints('[{"x":1,"y":2},{"x":3,"y":4}]').map((point) => point && [point.x, point.y])).toEqual([
      [1, 2],
      [3, 4],
    ]);
  });
});

describe('CaptchaEngine blockPuzzle', () => {
  it('正确坐标通过一次，二级票据只能消费一次', async () => {
    const { store, engine, generated, stored } = await setup('blockPuzzle');
    expect(generated.token).toMatch(/^[0-9a-f]{32}$/);
    expect(generated.jigsawImageBase64).not.toBeNull();
    expect(generated.wordList).toBeNull();
    const answer = parsePoint(stored);
    expect(answer?.y).toBe(5);
    const plain = JSON.stringify({ x: (answer?.x ?? 0) + 3, y: 5 });
    expect(await engine.check(generated.token, encrypt(plain, generated.secretKey))).toBeNull();
    const ticket = ticketOf(generated, plain);
    expect(secondKeys(store)).toEqual([`RUNNING:CAPTCHA:second-${ticket}`]);
    expect(await engine.verification(ticket)).toEqual({ passed: true });
    expect(await engine.verification(ticket)).toEqual({ passed: false, message: '验证码已失效，请重新获取' });
  });

  it('偏差超过 5 时验证失败，挑战随之作废', async () => {
    const { engine, generated, stored } = await setup('blockPuzzle');
    const answer = parsePoint(stored);
    const wrong = encrypt(JSON.stringify({ x: (answer?.x ?? 0) + 6, y: 5 }), generated.secretKey);
    expect(await engine.check(generated.token, wrong)).toEqual({ code: '6111', msg: '验证失败' });
    expect(await engine.check(generated.token, wrong)).toEqual({ code: '6110', msg: '验证码已失效，请重新获取' });
  });

  it('非本引擎生成的 token 与一级键不可互换', async () => {
    const { engine, generated } = await setup('blockPuzzle');
    expect((await engine.check('null', 'x'))?.code).toBe('6110');
    expect((await engine.check(generated.token.toUpperCase(), 'x'))?.code).toBe('6110');
    expect(await engine.verification(generated.token)).toEqual({ passed: false, message: '验证码已失效，请重新获取' });
  });

  it('二次校验只判空串：纯空白查不到票据，按验证码已失效（AbstractCaptchaService#verification）', async () => {
    const { engine } = await setup('blockPuzzle');
    expect(await engine.verification('')).toEqual({ passed: false, message: 'captchaVerification不能为空' });
    expect(await engine.verification(' ')).toEqual({ passed: false, message: '验证码已失效，请重新获取' });
  });

  it('密文不是 Base64 时按 AESUtil 的异常文案返回 0001', async () => {
    const { engine, generated } = await setup('blockPuzzle');
    expect(await engine.check(generated.token, '@@@')).toEqual({ code: '0001', msg: 'Illegal base64 character' });
  });
});

describe('CaptchaEngine clickWord', () => {
  it('三个点都在容差内时通过，顺序错位时失败', async () => {
    const { engine, generated, stored } = await setup('clickWord');
    expect(generated.wordList).toHaveLength(3);
    expect(generated.jigsawImageBase64).toBeNull();
    const points = parsePoints(stored).map((point) => ({ x: (point?.x ?? 0) + 10, y: (point?.y ?? 0) - 10 }));
    const plain = JSON.stringify(points);
    expect(await engine.check(generated.token, encrypt(plain, generated.secretKey))).toBeNull();

    const second = await setup('clickWord');
    const reversed = parsePoints(second.stored)
      .map((point) => ({ x: point?.x ?? 0, y: point?.y ?? 0 }))
      .reverse();
    const result = await second.engine.check(
      second.generated.token,
      encrypt(JSON.stringify(reversed), second.generated.secretKey),
    );
    expect(result?.code).toBe('6111');
  });

  it('多交的点忽略，但前三点必须都对', async () => {
    for (const extra of [1, 100]) {
      const { engine, generated, stored } = await setup('clickWord');
      const right = parsePoints(stored).map((point) => ({ x: point?.x ?? 0, y: point?.y ?? 0 }));
      const plain = JSON.stringify([...right, ...Array.from({ length: extra }, () => ({ x: 1, y: 1 }))]);
      expect(await engine.check(generated.token, encrypt(plain, generated.secretKey))).toBeNull();
      expect(await engine.verification(ticketOf(generated, plain))).toEqual({ passed: true });
    }

    const { store, engine, generated, stored } = await setup('clickWord');
    const right = parsePoints(stored).map((point) => ({ x: point?.x ?? 0, y: point?.y ?? 0 }));
    const plain = JSON.stringify([{ x: (right[0]?.x ?? 0) + 60, y: right[0]?.y ?? 0 }, ...right]);
    expect((await engine.check(generated.token, encrypt(plain, generated.secretKey)))?.code).toBe('6111');
    expect(secondKeys(store)).toEqual([]);
  });

  it('少交点时按系统异常，挑战作废，不签发票据', async () => {
    for (const count of [0, 1, 2]) {
      const { store, engine, generated, stored } = await setup('clickWord');
      const right = parsePoints(stored).map((point) => ({ x: point?.x ?? 0, y: point?.y ?? 0 }));
      const submit = (points: typeof right) =>
        engine.check(generated.token, encrypt(JSON.stringify(points), generated.secretKey));
      await expect(submit(right.slice(0, count))).rejects.toThrow('验证码坐标格式不正确');
      expect(secondKeys(store)).toEqual([]);
      expect((await submit(right))?.code).toBe('6110');
    }
  });
});

describe('坐标容差（Java 为闭区间，不限制坐标范围）', () => {
  const token = '0'.repeat(32);
  const secretKey = 'abcdefghijklmnop';

  async function codes(type: CaptchaType, expected: string, answers: string[]): Promise<Array<string | undefined>> {
    const { store, engine } = await setup(type);
    const result: Array<string | undefined> = [];
    for (const answer of answers) {
      await store.set(`RUNNING:CAPTCHA:${token}`, expected, 120);
      result.push((await engine.check(token, encrypt(answer, secretKey)))?.code);
    }
    return result;
  }

  it('滑块：x 差 5 以内，小数截断，y 必须相同', async () => {
    const answers = [[225, 5], [235, 5], [235.9, 5], [224, 5], [236, 5], [230, 4], [230, 6]];
    expect(
      await codes('blockPuzzle', pointJson({ secretKey, x: 230, y: 5 }), answers.map(([x, y]) => JSON.stringify({ x, y }))),
    ).toEqual([undefined, undefined, undefined, '6111', '6111', '6111', '6111']);
  });

  it('点选：两轴都差 25 以内，图片以外的坐标同样只比较容差', async () => {
    const answers = [[35, 115], [-15, 165], [36, 140], [10, 114], [-16, 140], [10, 166]];
    expect(
      await codes('clickWord', `[${pointJson({ secretKey, x: 10, y: 140 })}]`, answers.map(([x, y]) => JSON.stringify([{ x, y }]))),
    ).toEqual([undefined, undefined, '6111', '6111', '6111', '6111']);
  });
});

describe('CaptchaEngine pictureWord', () => {
  it('不区分大小写比对验证码文字', async () => {
    const { engine, generated, stored } = await setup('pictureWord');
    const [code = ''] = stored.split(',');
    expect(code).toMatch(/^[A-Z2-9]{4}$/);
    expect(await engine.check(generated.token, code.toLowerCase())).toBeNull();
    const ticket = ticketOf(generated, code.toLowerCase());
    expect(await engine.verification(ticket)).toEqual({ passed: true });
  });

  it('文字不符时验证失败', async () => {
    const { engine, generated } = await setup('pictureWord');
    expect((await engine.check(generated.token, '0000'))?.code).toBe('6111');
  });
});

describe('pointJson', () => {
  it('与 PointVO#toJsonString 一致', () => {
    expect(pointJson({ secretKey: 'k', x: 1, y: 2 })).toBe('{"secretKey":"k","x":1,"y":2}');
  });
});
