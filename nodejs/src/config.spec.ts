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
      jobCluster: false,
      accessLogEnable: true,
      openAPIEnable: false,
    });
    expect(loadConfig({ ...base, YUDAO_JOB_CLUSTER_ENABLE: 'true' }).jobCluster).toBe(true);
    expect(loadConfig({ ...base, YUDAO_OPENAPI_ENABLE: 'true' }).openAPIEnable).toBe(true);
    expect(loadConfig({ ...base, YUDAO_ACCESS_LOG_ENABLE: 'false' }).accessLogEnable).toBe(false);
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

  it('WebSocket 与 SSE 的默认值', () => {
    const config = loadConfig(base);
    expect(config.websocket).toEqual({ enable: true, credentialCheckIntervalMs: 25_000 });
    expect(config.sse).toEqual({
      enable: false,
      heartbeatIntervalMs: 25_000,
      emitterTimeoutMs: 1_800_000,
      retryIntervalMs: 5_000,
      sendTimeoutMs: 3_000,
      maxSendFailures: 3,
    });
  });

  it('时长接受毫秒整数与 Go 写法，越界与非法写法启动失败', () => {
    const sse = (value: string) => loadConfig({ ...base, YUDAO_SSE_HEARTBEAT_INTERVAL: value }).sse.heartbeatIntervalMs;
    expect(sse('1500')).toBe(1500);
    expect(sse('500ms')).toBe(500);
    expect(sse('1m30s')).toBe(90_000);
    expect(sse('1h')).toBe(3_600_000);
    expect(sse('2147483647')).toBe(2_147_483_647);
    for (const bad of ['0', '0s', '-1s', '1.5s', '1d', 's', '2147483648', '1 s', '25S']) {
      expect(() => sse(bad), bad).toThrow(/YUDAO_SSE_HEARTBEAT_INTERVAL/);
    }
    expect(loadConfig({ ...base, YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL: '1s' }).websocket.credentialCheckIntervalMs).toBe(1000);
    expect(loadConfig({ ...base, YUDAO_SSE_ENABLE: 'yes', YUDAO_WEBSOCKET_ENABLE: 'off' })).toMatchObject({
      sse: { enable: true },
      websocket: { enable: false },
    });
    expect(() => loadConfig({ ...base, YUDAO_SSE_MAX_SEND_FAILURES: '0' })).toThrow(/YUDAO_SSE_MAX_SEND_FAILURES/);
  });
});
