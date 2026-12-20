/**
 * 小程序订阅消息：SocialClientApiImpl#sendWxaSubscribeMessage 与 SocialClientServiceImpl 的 getSubscribeTemplateList、
 * sendSubscribeMessage、getWxMaService、buildMessageSendReqDTO。微信请求在 social-wxa.client.ts。
 *
 * - 小程序凭据：本租户该用户类型已启用的 WECHAT_MINI_PROGRAM 社交客户端优先，否则用默认配置（Java 的 application.yaml
 *   `wx.miniapp.appid`、`secret`；这里读环境变量 YUDAO_WXA_APPID、YUDAO_WXA_SECRET，默认空，不内置示例密钥）。
 * - 模板列表缓存对应 Java `@Cacheable(wxa_subscribe_template, key = #userType)`：键 `wxa_subscribe_template:{租户}:{用户类型}`
 *   （TenantRedisCacheManager 追加租户后缀，该缓存不在 ignore-caches 里），一小时过期（spring.cache.redis.time-to-live）。
 *   值是模板数组的 JSON，不是 Java 的 GenericJackson2JsonRedisSerializer 带类型信息的格式，不与 Java 共用同一个 Redis 库。
 * - 找不到模板或 openid 缺失只记日志、不发送、不报错。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource } from 'typeorm';

import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { exception, SystemError } from '../../framework/common/exception/service-exception.js';
import { isBlank } from '../../framework/common/util/string/string.js';
import { getLogger } from '../../framework/config/logger.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { REDIS_CLIENT, type RedisClient } from '../../framework/redis/redis.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { SocialType } from './provider/types.js';
import { addData, adaptRedis, type SubscribeMessage, type TemplateInfo, WxaClient, type WxaCredentials, WxaError, type WxaRedis } from './social-wxa.client.js';
import { SocialWxaRepository } from './social-wxa.repository.js';
import { SocialRepository } from './social.repository.js';

const logger = getLogger('social');

/** 订阅消息客户端的注入标识。 */
export const WXA_CLIENT = Symbol('WXA_CLIENT');

/** 订阅消息配置的注入标识。 */
export const WXA_OPTIONS = Symbol('WXA_OPTIONS');

/** SOCIAL_CLIENT_WEIXIN_MINI_APP_SUBSCRIBE_TEMPLATE_ERROR、SOCIAL_CLIENT_WEIXIN_MINI_APP_SUBSCRIBE_MESSAGE_ERROR。 */
export const WXA_ERROR_CODES = {
  SUBSCRIBE_TEMPLATE_ERROR: { code: 1_002_018_202, msg: '获得小程序订阅消息模版失败' },
  SUBSCRIBE_MESSAGE_ERROR: { code: 1_002_018_203, msg: '发送小程序订阅消息失败' },
} as const;

/** RedisKeyConstants.WXA_SUBSCRIBE_TEMPLATE。 */
export const WXA_SUBSCRIBE_TEMPLATE_CACHE = 'wxa_subscribe_template';

/** spring.cache.redis.time-to-live: 1h。 */
export const WXA_SUBSCRIBE_TEMPLATE_TTL_SECONDS = 3600;

/** wx.miniapp.config-storage.key-prefix。 */
export const WXA_REDIS_KEY_PREFIX = 'wa';

export interface WxaOptions {
  /** 默认小程序（Java application.yaml 的 wx.miniapp）；没有配置时为空串。 */
  defaultAppid: string;
  defaultSecret: string;
  /** yudao.wxa-subscribe-message.miniprogram-state，默认 formal。 */
  miniprogramState: string;
}

/** 从环境变量读配置：YUDAO_WXA_APPID、YUDAO_WXA_SECRET、YUDAO_WXA_SUBSCRIBE_MINIPROGRAM_STATE（默认 formal）。 */
export function wxaOptionsFromEnv(env: Readonly<Record<string, string | undefined>>): WxaOptions {
  const pick = (name: string, fallback: string): string => {
    const value = env[name];
    return value === undefined || value === '' ? fallback : value;
  };
  return {
    defaultAppid: pick('YUDAO_WXA_APPID', ''),
    defaultSecret: pick('YUDAO_WXA_SECRET', ''),
    miniprogramState: pick('YUDAO_WXA_SUBSCRIBE_MINIPROGRAM_STATE', 'formal'),
  };
}

/** 发送订阅消息的请求（SocialWxaSubscribeMessageSendReqDTO，字段都可能为 null）。 */
export interface SubscribeMessageRequest {
  userId: bigint | null;
  userType: number | null;
  templateTitle: string | null;
  page: string | null;
  messages: ReadonlyMap<string, string | null> | null;
}

/** 模板缓存键：Spring 缓存名 + 租户后缀 + `:` + 用户类型。 */
export function templateCacheKey(ts: TenantScope, userType: number): string {
  const tenant = ts.id === null ? '' : `:${ts.id}`;
  return `${WXA_SUBSCRIBE_TEMPLATE_CACHE}${tenant}:${userType}`;
}

function parseTemplates(text: string): TemplateInfo[] | null {
  try {
    const value: unknown = JSON.parse(text);
    return Array.isArray(value) ? (value as TemplateInfo[]) : null;
  } catch {
    return null;
  }
}

/** StrUtil.isBlankIfStr：null 或只有 CharUtil#isBlankChar 字符的字符串。 */
function isBlankText(value: string | null): boolean {
  return isBlank(value);
}

@Injectable()
export class SocialWxaService {
  private readonly redis: WxaRedis;

  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(SocialRepository) private readonly repository: SocialRepository,
    @Inject(SocialWxaRepository) private readonly wxaRepository: SocialWxaRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
    @Inject(REDIS_CLIENT) redis: RedisClient,
    @Inject(WXA_CLIENT) private readonly client: WxaClient,
    @Inject(WXA_OPTIONS) private readonly options: WxaOptions,
  ) {
    this.redis = adaptRedis(redis);
  }

  /**
   * getWxMaService：本租户该用户类型已启用的小程序客户端优先，否则用默认配置。同一用户类型库里有多行时按系统异常
   * （Java selectOne 的 TooManyResultsException）。
   */
  private async credentials(ts: TenantScope, userType: number): Promise<WxaCredentials> {
    const found = await this.repository.selectOneClient(this.dataSource.manager, ts, this.clock, userType, SocialType.WECHAT_MINI);
    if (found !== null && found.status === CommonStatus.ENABLE) {
      return { appid: found.clientId, secret: found.clientSecret };
    }
    return { appid: this.options.defaultAppid, secret: this.options.defaultSecret };
  }

  /**
   * getSubscribeTemplateList：先查缓存，未命中再请求微信并缓存（含空列表）。微信报错时报 1_002_018_202。用户类型为 null 时
   * Spring 缓存键为 null，抛 IllegalArgumentException，按系统异常。
   */
  async getSubscribeTemplateList(ts: TenantScope, userType: number | null): Promise<TemplateInfo[]> {
    if (userType === null) {
      throw new SystemError('Null key returned for cache operation');
    }
    const key = templateCacheKey(ts, userType);
    const cachedText = await this.redis.get(key);
    if (cachedText !== null) {
      const cached = parseTemplates(cachedText);
      if (cached !== null) {
        return cached;
      }
      logger.warn({ userType }, '[getSubscribeTemplateList] 缓存的模板列表格式不正确，重新获取');
    }
    const credentials = await this.credentials(ts, userType);
    let list: TemplateInfo[];
    try {
      list = await this.client.getTemplateList(credentials);
    } catch (error) {
      if (error instanceof WxaError) {
        logger.error({ userType, errcode: error.errcode }, '[getSubscribeTemplate] 获得小程序订阅消息模版失败');
        throw exception(WXA_ERROR_CODES.SUBSCRIBE_TEMPLATE_ERROR);
      }
      throw error;
    }
    await this.redis.setEx(key, JSON.stringify(list), WXA_SUBSCRIBE_TEMPLATE_TTL_SECONDS);
    return list;
  }

  /** SocialClientApiImpl#sendWxaSubscribeMessage：按标题找模板，取用户的小程序 openid，再发送。 */
  async sendWxaSubscribeMessage(ts: TenantScope, req: SubscribeMessageRequest): Promise<void> {
    // 1. 模板
    const templates = await this.getSubscribeTemplateList(ts, req.userType);
    if (templates.length === 0) {
      logger.warn({ userId: req.userId?.toString() ?? null, userType: req.userType, templateTitle: req.templateTitle }, '[sendSubscribeMessage] 发送订阅消息失败，原因：没有找到订阅模板');
      return;
    }
    const template = templates.find((item) => (item.title ?? null) === req.templateTitle);
    if (template === undefined) {
      logger.warn({ userId: req.userId?.toString() ?? null, userType: req.userType, templateTitle: req.templateTitle }, '[sendWxaSubscribeMessage] 发送订阅消息失败，原因：没有找到订阅模板');
      return;
    }

    // 2. 社交用户（getSocialUserByUserId）。userType 非 null 已在上面保证
    const userType = req.userType as number;
    const openid = await this.getOpenid(ts, req.userId, userType);
    if (isBlankText(openid)) {
      logger.warn({ userId: req.userId?.toString() ?? null, userType, templateTitle: req.templateTitle }, '[sendWxaSubscribeMessage] 发送订阅消息失败，原因：会员 openid 缺失');
      return;
    }

    // 3. 发送
    await this.sendSubscribeMessage(ts, req, template.priTmplId, openid as string);
  }

  /** getSocialUserByUserId：用户在小程序平台的绑定 → 社交用户的 openid。有绑定而社交用户不存在时 Java 的 Assert 抛 IllegalArgumentException。 */
  private async getOpenid(ts: TenantScope, userId: bigint | null, userType: number): Promise<string | null> {
    if (userId === null) {
      // user_id = NULL 查不到
      return null;
    }
    const socialUserId = await this.wxaRepository.selectOneBindSocialUserId(this.dataSource.manager, ts, userId, userType, SocialType.WECHAT_MINI);
    if (socialUserId === null) {
      return null;
    }
    const socialUser = await this.repository.selectUserById(this.dataSource.manager, ts, this.clock, socialUserId);
    if (socialUser === null) {
      throw new SystemError('社交用户不能为空');
    }
    return socialUser.openid;
  }

  /** sendSubscribeMessage：微信报错时报 1_002_018_203。 */
  private async sendSubscribeMessage(ts: TenantScope, req: SubscribeMessageRequest, templateId: string | null, openid: string): Promise<void> {
    const userType = req.userType as number;
    const credentials = await this.credentials(ts, userType);
    const message: SubscribeMessage = {
      toUser: openid,
      templateId,
      page: req.page,
      miniprogramState: this.options.miniprogramState,
      lang: 'zh_CN',
      data: null,
    };
    // buildMessageSendReqDTO：值为 null 的项跳过
    for (const [name, value] of req.messages ?? []) {
      if (value !== null) {
        addData(message, name, value);
      }
    }
    try {
      await this.client.sendSubscribeMessage(credentials, message);
    } catch (error) {
      if (error instanceof WxaError) {
        logger.error({ userId: req.userId?.toString() ?? null, userType, templateTitle: req.templateTitle, errcode: error.errcode }, '[sendSubscribeMessage] 发送小程序订阅消息失败');
        throw exception(WXA_ERROR_CODES.SUBSCRIBE_MESSAGE_ERROR);
      }
      throw error;
    }
  }
}
