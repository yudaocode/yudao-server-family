import { describe, expect, it } from 'vitest';

import { loadConfig } from './config.js';

const base = { YUDAO_DATABASE_URL: 'mysql://u:p@127.0.0.1:3306/db' };

describe('loadConfig', () => {
  it('默认值与 Go、Rust 一致', () => {
    const config = loadConfig(base);
    expect(config).toMatchObject({
      host: '127.0.0.1',
      port: 48080,
      timeZone: 'Asia/Shanghai',
      captchaEnable: true,
      captchaType: 'blockPuzzle',
      captchaWaterMark: '芋道源码',
      logLevel: 'info',
      databaseMaxOpenConns: 20,
    });
  });

  it('随机端口、IPv6 与大小写不敏感的日志级别', () => {
    expect(loadConfig({ ...base, YUDAO_SERVER_ADDR: '127.0.0.1:0' }).port).toBe(0);
    expect(loadConfig({ ...base, YUDAO_SERVER_ADDR: '[::1]:8080' }).host).toBe('::1');
    expect(loadConfig({ ...base, YUDAO_LOG_LEVEL: 'WARN' }).logLevel).toBe('warn');
  });

  it('非法取值启动失败', () => {
    expect(() => loadConfig({})).toThrow(/YUDAO_DATABASE_URL/);
    expect(() => loadConfig({ ...base, YUDAO_CAPTCHA_TYPE: 'slider' })).toThrow(/YUDAO_CAPTCHA_TYPE/);
    expect(loadConfig({ ...base, YUDAO_CAPTCHA_ENABLE: ' OFF ' }).captchaEnable).toBe(false);
    expect(() => loadConfig({ ...base, YUDAO_CAPTCHA_ENABLE: 't' })).toThrow(/YUDAO_CAPTCHA_ENABLE/);
    expect(() => loadConfig({ ...base, YUDAO_TIME_ZONE: 'Mars/Base' })).toThrow(/YUDAO_TIME_ZONE/);
    expect(() => loadConfig({ ...base, YUDAO_SERVER_ADDR: 'localhost' })).toThrow(/YUDAO_SERVER_ADDR/);
  });
});
