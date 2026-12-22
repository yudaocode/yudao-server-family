import { ApiBody, ApiOkResponse } from '@nestjs/swagger';
import { Controller, Inject } from '@nestjs/common';

import { CaptchaEngine, type RepError } from '../../framework/captcha/captcha-engine.js';
import { Field } from '../../framework/web/binding/dto.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { PERMIT_ALL_TENANT_IGNORE, Route } from '../../framework/web/route.js';

/** AJ CaptchaVO 的请求字段：按 Java 字段类型转换，point、pointList 等结构字段不读取。 */
export class CaptchaReqVO {
  @Field('string') captchaId!: string | null;
  @Field('string') projectCode!: string | null;
  @Field('string') captchaType!: string | null;
  @Field('string') captchaOriginalPath!: string | null;
  @Field('string') captchaFontType!: string | null;
  @Field('integer') captchaFontSize!: number | null;
  @Field('string') secretKey!: string | null;
  @Field('string') originalImageBase64!: string | null;
  @Field('any') point!: unknown;
  @Field('string') jigsawImageBase64!: string | null;
  @Field('any') wordList!: unknown;
  @Field('any') pointList!: unknown;
  @Field('string') pointJson!: string | null;
  @Field('string') token!: string | null;
  @Field('boolean') result!: boolean | null;
  @Field('string') captchaVerification!: string | null;
  @Field('string') clientUid!: string | null;
  @Field('long') ts!: bigint | null;
  @Field('string') browserInfo!: string | null;
}

/** AJ CaptchaVO 的输出：字段顺序与 Java 声明一致，空值输出 null。 */
interface CaptchaVO {
  captchaId: string | null;
  projectCode: string | null;
  captchaType: string | null;
  captchaOriginalPath: string | null;
  captchaFontType: string | null;
  captchaFontSize: number | null;
  secretKey: string | null;
  originalImageBase64: string | null;
  point: null;
  jigsawImageBase64: string | null;
  wordList: string[] | null;
  pointList: null;
  pointJson: string | null;
  token: string | null;
  result: boolean;
  captchaVerification: string | null;
  clientUid: string | null;
  ts: bigint | null;
  browserInfo: string | null;
}

/** AJ ResponseModel：{repCode, repMsg, repData, success}，HTTP 200，不包 CommonResult。 */
interface ResponseModel {
  repCode: string;
  repMsg: string | null;
  repData: CaptchaVO | null;
  success: boolean;
}

function emptyVO(): CaptchaVO {
  return {
    captchaId: null,
    projectCode: null,
    captchaType: null,
    captchaOriginalPath: null,
    captchaFontType: null,
    captchaFontSize: null,
    secretKey: null,
    originalImageBase64: null,
    point: null,
    jigsawImageBase64: null,
    wordList: null,
    pointList: null,
    pointJson: null,
    token: null,
    result: false,
    captchaVerification: null,
    clientUid: null,
    ts: null,
    browserInfo: null,
  };
}

function successData(data: CaptchaVO): ResponseModel {
  return { repCode: '0000', repMsg: null, repData: data, success: true };
}

function failure(rep: RepError): ResponseModel {
  return { repCode: rep.code, repMsg: rep.msg, repData: null, success: false };
}

const text = { type: 'string', nullable: true };

/** 接口文档里的 ResponseModel，repData 只列前端用到的字段。 */
const ApiResponseModel = (): MethodDecorator =>
  ApiOkResponse({
    schema: {
      type: 'object',
      properties: {
        repCode: { type: 'string' },
        repMsg: text,
        repData: {
          type: 'object',
          nullable: true,
          properties: {
            secretKey: text,
            originalImageBase64: text,
            jigsawImageBase64: text,
            wordList: { type: 'array', items: { type: 'string' }, nullable: true },
            token: text,
            result: { type: 'boolean' },
          },
        },
        success: { type: 'boolean' },
      },
    },
  });

/** 管理后台 - 验证码。Java CaptchaController（@PermitAll + @TenantIgnore），返回 AJ-Captcha 原生的 ResponseModel。 */
@Controller()
export class CaptchaController {
  constructor(@Inject(CaptchaEngine) private readonly engine: CaptchaEngine) {}

  /** 获得验证码。一次部署只启用一种类型（aj.captcha.type），请求里的 captchaType 不参与分发。 */
  @ApiResponseModel()
  @ApiBody({ type: CaptchaReqVO })
  @Route('POST', '/system/captcha/get', PERMIT_ALL_TENANT_IGNORE)
  async get(@JsonBody(CaptchaReqVO) _body: CaptchaReqVO): Promise<ResponseModel> {
    const generated = await this.engine.get();
    if ('code' in generated) {
      return failure(generated);
    }
    return successData({
      ...emptyVO(),
      secretKey: generated.secretKey,
      originalImageBase64: generated.originalImageBase64,
      jigsawImageBase64: generated.jigsawImageBase64,
      wordList: generated.wordList,
      token: generated.token,
    });
  }

  /**
   * 校验验证码。成功时回显请求并置 result=true，清空 browserInfo 与 clientUid（resetClientFlag）。
   * 单一类型模式没有前置的 token 判空：token 为 null 时按 `RUNNING:CAPTCHA:null` 查不到处理。
   */
  @ApiResponseModel()
  @ApiBody({ type: CaptchaReqVO })
  @Route('POST', '/system/captcha/check', PERMIT_ALL_TENANT_IGNORE)
  async check(@JsonBody(CaptchaReqVO) body: CaptchaReqVO): Promise<ResponseModel> {
    const rep = await this.engine.check(body.token ?? 'null', body.pointJson);
    if (rep !== null) {
      return failure(rep);
    }
    return successData({
      ...emptyVO(),
      captchaId: body.captchaId,
      projectCode: body.projectCode,
      captchaType: body.captchaType,
      captchaOriginalPath: body.captchaOriginalPath,
      captchaFontType: body.captchaFontType,
      captchaFontSize: body.captchaFontSize,
      secretKey: body.secretKey,
      originalImageBase64: body.originalImageBase64,
      jigsawImageBase64: body.jigsawImageBase64,
      pointJson: body.pointJson,
      token: body.token,
      result: true,
      captchaVerification: body.captchaVerification,
      ts: body.ts,
    });
  }
}
