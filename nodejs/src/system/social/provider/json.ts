/**
 * 平台 JSON 的解析与输出，以及令牌与原始数据的脱敏（同 Go provider/sanitize.go）。数字保留输入里的原文（V8 的
 * `JSON.parse` source 与 `JSON.rawJSON`）；对象的键按 UTF-8 字节序输出（同 Go map 的编码），不转义 `<`、`>`、`&`，
 * U+2028、U+2029 写成转义（同 Go encoding/json）。
 */
import type { AuthToken } from './types.js';

/** JSON.rawJSON 的结果：输出时原样写入的数字文本。 */
export interface RawNumber {
  readonly rawJSON: string;
}

interface JsonWithSource {
  parse(text: string, reviver: (this: unknown, key: string, value: unknown, context: { source?: string }) => unknown): unknown;
  rawJSON(text: string): RawNumber;
  isRawJSON(value: unknown): value is RawNumber;
}

const JSONX = JSON as unknown as JsonWithSource;

export function isRawNumber(value: unknown): value is RawNumber {
  return JSONX.isRawJSON(value);
}

/** 平台 JSON 的对象：键为字符串，值为 null、布尔、字符串、RawNumber、数组或对象。 */
export type JsonObject = Record<string, unknown>;

export function isJsonObject(value: unknown): value is JsonObject {
  return typeof value === 'object' && value !== null && !Array.isArray(value) && !isRawNumber(value);
}

/**
 * 解析 JSON（Go json.Decoder + UseNumber）：数字保留原文，字符串里不成对的代理项换成 U+FFFD（Go 解码时同样替换），
 * 值之后只允许空白。不合法时抛错。
 */
export function parseJson(text: string): unknown {
  const value = JSONX.parse(text, function reviver(this: unknown, key, raw, context) {
    if (typeof raw === 'number') {
      return JSONX.rawJSON(context.source ?? String(raw));
    }
    if (typeof raw === 'string') {
      return raw.toWellFormed();
    }
    if (isJsonObject(raw)) {
      // 键里的代理项同样换掉（键重复时后者覆盖，同 Go）
      let changed = false;
      for (const name of Object.keys(raw)) {
        if (!name.isWellFormed()) {
          changed = true;
          break;
        }
      }
      if (changed) {
        const fixed: JsonObject = {};
        for (const [name, item] of Object.entries(raw)) {
          fixed[name.toWellFormed()] = item;
        }
        return fixed;
      }
    }
    return raw;
  });
  return value;
}

function compareUtf8(a: string, b: string): number {
  return Buffer.compare(Buffer.from(a, 'utf8'), Buffer.from(b, 'utf8'));
}

function quote(text: string): string {
  return JSON.stringify(text.toWellFormed()).replace(/\u2028/g, '\\u2028').replace(/\u2029/g, '\\u2029');
}

/** 紧凑 JSON：对象的键按 UTF-8 字节序（同 Go map），数字为原文，undefined 为 null。 */
export function marshal(value: unknown): string {
  if (value === null || value === undefined) {
    return 'null';
  }
  if (isRawNumber(value)) {
    return value.rawJSON;
  }
  if (typeof value === 'string') {
    return quote(value);
  }
  if (typeof value === 'boolean') {
    return value ? 'true' : 'false';
  }
  if (typeof value === 'number') {
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) {
    return `[${value.map((item) => marshal(item)).join(',')}]`;
  }
  const object = value as JsonObject;
  const keys = Object.keys(object).sort(compareUtf8);
  return `{${keys.map((key) => `${quote(key)}:${marshal(object[key])}`).join(',')}}`;
}

/** 原始数据列（raw_token_info、raw_user_info）保存的最大字符数。 */
export const RAW_INFO_MAX_CHARS = 1024;

const TRUNCATED_JSON = '{"truncated":true}';

/** 令牌与原始数据里不保存、不返回的凭据字段（比较时忽略大小写与下划线）。 */
const CREDENTIAL_KEYS = new Set([
  'accesstoken',
  'refreshtoken',
  'idtoken',
  'accesscode',
  'code',
  'oauthtoken',
  'oauthtokensecret',
  'sessionkey',
  'mackey',
  'userticket',
  'token',
  'secret',
]);

function isCredentialKey(key: string): boolean {
  return CREDENTIAL_KEYS.has(key.replaceAll('_', '').toLowerCase());
}

/** 递归删除凭据字段，原地修改。 */
function scrubValue(value: unknown): void {
  if (Array.isArray(value)) {
    for (const item of value) {
      scrubValue(item);
    }
    return;
  }
  if (isJsonObject(value)) {
    for (const key of Object.keys(value)) {
      if (isCredentialKey(key)) {
        delete value[key];
      } else {
        scrubValue(value[key]);
      }
    }
  }
}

/** Unicode 字符数（Go utf8.RuneCountInString）。 */
function runeCount(text: string): number {
  let count = 0;
  for (const _ of text) {
    count++;
  }
  return count;
}

/** 超过列宽（RAW_INFO_MAX_CHARS 个字符）时返回 {"truncated":true}，不存截断后不合法的半个 JSON。 */
export function fitColumn(text: string): string {
  return runeCount(text) > RAW_INFO_MAX_CHARS ? TRUNCATED_JSON : text;
}

/** Jackson 顺序的令牌 JSON（null 也输出）。 */
export function tokenJson(token: AuthToken): string {
  const fields: Array<[string, unknown]> = [
    ['accessToken', token.accessToken],
    ['expireIn', token.expireIn],
    ['refreshToken', token.refreshToken],
    ['refreshTokenExpireIn', token.refreshTokenExpireIn],
    ['uid', token.uid],
    ['openId', token.openId],
    ['accessCode', token.accessCode],
    ['unionId', token.unionId],
    ['scope', token.scope],
    ['tokenType', token.tokenType],
    ['idToken', token.idToken],
    ['macAlgorithm', token.macAlgorithm],
    ['macKey', token.macKey],
    ['code', token.code],
    ['snapshotUser', token.snapshotUser],
    ['oauthToken', token.oauthToken],
    ['oauthTokenSecret', token.oauthTokenSecret],
    ['userId', token.userId],
    ['screenName', token.screenName],
    ['oauthCallbackConfirmed', token.oauthCallbackConfirmed],
    ['username', token.username],
    ['corpId', token.corpId],
  ];
  return `{${fields.map(([key, value]) => `${quote(key)}:${marshal(value)}`).join(',')}}`;
}

/**
 * 保存用的令牌 JSON（raw_token_info）：访问令牌、刷新令牌、idToken、accessCode、code、oauthToken(Secret)、macKey 置为
 * null，字段按 Jackson 顺序且输出 null，超过列宽存 {"truncated":true}。
 */
export function rawTokenJson(token: AuthToken): string {
  return fitColumn(
    tokenJson({
      ...token,
      accessToken: null,
      refreshToken: null,
      idToken: null,
      accessCode: null,
      code: null,
      oauthToken: null,
      oauthTokenSecret: null,
      macKey: null,
    }),
  );
}

/** 保存用的用户数据 JSON（raw_user_info）：递归删除凭据字段，键按字节序，undefined 为 null，超过列宽存 {"truncated":true}。不修改入参。 */
export function rawUserInfoJson(value: unknown): string {
  const copied = parseJson(marshal(value));
  scrubValue(copied);
  return fitColumn(marshal(copied));
}

/** 返回给管理端的原始数据：是合法 JSON 时去掉凭据字段，否则为 null（库里可能有 Java 写入的完整令牌）。 */
export function scrubJson(text: string): string | null {
  let value: unknown;
  try {
    value = parseJson(text);
  } catch {
    return null;
  }
  scrubValue(value);
  return marshal(value);
}
