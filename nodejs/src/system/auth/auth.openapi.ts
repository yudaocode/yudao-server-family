import { ApiOkResponse, type SchemaObject } from '@nestjs/swagger';

// 响应 VO 是 TypeScript 接口，运行时没有字段元数据。时间为毫秒，超出 JS 安全范围的 Long 按字符串返回。
const id = { oneOf: [{ type: 'integer', format: 'int64' }, { type: 'string' }] };
const text = { type: 'string' };
const tokens = {
  type: 'object',
  properties: { userId: id, accessToken: text, refreshToken: text, expiresTime: { type: 'integer', format: 'int64' } },
};
const strings = { type: 'array', items: text };

const responses = {
  tokens,
  done: { type: 'boolean' },
  redirect: text,
  permission: {
    type: 'object',
    properties: {
      user: { type: 'object', properties: { id, username: text, nickname: text, avatar: text, deptId: id, email: text } },
      roles: strings,
      permissions: strings,
      menus: { type: 'array', items: { type: 'object' } },
    },
  },
  qrcode: {
    type: 'object',
    properties: { qrcodeId: text, secret: text, qrContent: text, expiresIn: { type: 'integer' } },
  },
  poll: { type: 'object', properties: { status: { type: 'integer' }, login: { ...tokens, nullable: true } } },
} satisfies Record<string, SchemaObject>;

export function AuthResponse(kind: keyof typeof responses): MethodDecorator {
  return ApiOkResponse({
    schema: { type: 'object', properties: { code: { type: 'integer' }, msg: text, data: responses[kind] } },
  });
}
