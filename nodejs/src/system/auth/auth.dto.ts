import { Field, inEnum, length, mobile, notBlank, notEmpty, notNull, pattern, type SelfChecking } from '../../framework/web/binding/dto.js';
import { SMS_SCENE_TEMPLATE_CODES, SOCIAL_TYPES } from '../enums/index.js';
import { checkAuthParamLen } from '../social/social.dto.js';

/**
 * 校验注解与文案取自 Java AuthLoginReqVO（含父类 CaptchaVerificationReqVO；captchaVerification 只在开启验证码时
 * 按 CodeEnableGroup 校验，见 AuthService#validateCaptcha）。
 */
export class AuthLoginReqVO implements SelfChecking {
  @Field('string')
  captchaVerification!: string | null;

  @Field(
    'string',
    notEmpty('登录账号不能为空'),
    length(4, 30, '账号长度为 4-30 位'),
    pattern(/[a-zA-Z0-9]{4,30}/, '账号格式为数字以及字母'),
  )
  username!: string | null;

  @Field('string', notEmpty('密码不能为空'), length(4, 16, '密码长度为 4-16 位'))
  password!: string | null;

  @Field('integer', inEnum(SOCIAL_TYPES))
  socialType!: number | null;

  @Field('string')
  socialCode!: string | null;

  @Field('string')
  socialState!: string | null;

  /** Java @AssertTrue isSocialCodeValid、isSocialState，再加授权码与 state 的长度限制（同 Go）。 */
  check(): string | null {
    if (this.socialType !== null && (this.socialCode === null || this.socialCode === '')) {
      return '授权码不能为空';
    }
    if (this.socialType !== null && (this.socialState === null || this.socialState === '')) {
      return '授权 state 不能为空';
    }
    return checkAuthParamLen(this.socialCode, this.socialState);
  }
}

export class AuthSmsSendReqVO {
  /** 父类 CaptchaVerificationReqVO；只在找回密码场景、开启验证码时校验（AuthService#sendSmsCode）。 */
  @Field('string')
  captchaVerification!: string | null;

  @Field('string', notEmpty('手机号不能为空'), mobile('手机号格式不正确'))
  mobile!: string | null;

  @Field('integer', notNull('发送场景不能为空'), inEnum([...SMS_SCENE_TEMPLATE_CODES.keys()]))
  scene!: number | null;
}

export class AuthSmsLoginReqVO {
  @Field('string', notEmpty('手机号不能为空'), mobile('手机号格式不正确'))
  mobile!: string | null;

  @Field('string', notEmpty('验证码不能为空'))
  code!: string | null;
}

export class AuthResetPasswordReqVO {
  @Field('string', notEmpty('密码不能为空'), length(4, 16, '密码长度为 4-16 位'))
  password!: string | null;

  @Field('string', notEmpty('手机号不能为空'), mobile('手机号格式不正确'))
  mobile!: string | null;

  @Field('string', notEmpty('手机手机短信验证码不能为空'))
  code!: string | null;
}

/** AuthRegisterReqVO（含父类 CaptchaVerificationReqVO，captchaVerification 见 AuthService#validateRegisterCaptcha）。 */
export class AuthRegisterReqVO {
  @Field('string')
  captchaVerification!: string | null;

  // 同一字段多条违规时取长度先于格式（同 Go；Hibernate 不保证注解间的顺序，第 13 节）
  @Field(
    'string',
    notBlank('用户账号不能为空'),
    length(4, 30, '用户账号长度为 4-30 个字符'),
    pattern(/[a-zA-Z0-9]{4,30}/, '用户账号由 数字、字母 组成'),
  )
  username!: string | null;

  @Field('string', notBlank('用户昵称不能为空'), length(0, 30, '用户昵称长度不能超过 30 个字符'))
  nickname!: string | null;

  @Field('string', notEmpty('密码不能为空'), length(4, 16, '密码长度为 4-16 位'))
  password!: string | null;
}

export class AuthQrcodeConfirmReqVO {
  @Field('string', notEmpty('二维码编号不能为空'), pattern(/[a-f0-9]{32}/, '二维码编号格式不正确'))
  qrcodeId!: string | null;
}

/** AuthQrcodePollReqVO（继承 AuthQrcodeConfirmReqVO，父类字段在前）。 */
export class AuthQrcodePollReqVO {
  @Field('string', notEmpty('二维码编号不能为空'), pattern(/[a-f0-9]{32}/, '二维码编号格式不正确'))
  qrcodeId!: string | null;

  @Field('string', notEmpty('领取凭证不能为空'), pattern(/[a-f0-9]{32}/, '领取凭证格式不正确'))
  secret!: string | null;
}

/** 扫码登录结果：login 只在确认成功时返回，等待时为 null。 */
export interface AuthQrcodePollRespVO {
  status: number;
  login: AuthLoginRespVO | null;
}

export interface AuthLoginRespVO {
  userId: bigint;
  accessToken: string;
  refreshToken: string;
  expiresTime: Date;
}

export interface UserVO {
  id: bigint;
  nickname: string;
  avatar: string | null;
  deptId: bigint | null;
  username: string;
  email: string | null;
}

/** 没有子菜单时 children 为 null。 */
export interface MenuVO {
  id: bigint;
  parentId: bigint;
  name: string;
  path: string | null;
  component: string | null;
  componentName: string | null;
  icon: string | null;
  visible: boolean;
  keepAlive: boolean;
  alwaysShow: boolean;
  children: MenuVO[] | null;
}

export interface AuthPermissionInfoRespVO {
  user: UserVO;
  roles: string[];
  permissions: string[];
  menus: MenuVO[];
}
