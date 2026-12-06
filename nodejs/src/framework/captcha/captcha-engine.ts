/**
 * 图片验证码引擎，按 AJ-Captcha 2.0.0 的 BlockPuzzleCaptchaServiceImpl、ClickWordCaptchaServiceImpl 与 yudao 的
 * PictureWordCaptchaServiceImpl 自实现：挑战生成、距离或坐标判定、过期与原子消费、登录票据。
 *
 * 键格式与 Java 一致：一级 `RUNNING:CAPTCHA:{token}`（120 秒），二级 `RUNNING:CAPTCHA:second-{AES(token---明文)}`
 * （180 秒，值为 token）。与 AJ 不同的防御性处理（响应格式不变，记在 nodejs/AGENTS.md「与 Java 的差异」）：
 *   - 一级挑战用 GETDEL 原子取出、二级票据用 DEL 的结果判断，并发请求只有一个能通过；
 *   - token 必须是本引擎生成的 32 位小写十六进制，一级与二级键不会互相顶替；
 *   - 坐标限制在 310×155 的图片内；文字点选的点数必须与挑战一致。
 * 未实现 AJ 的请求频率限制（Java 基线 req-frequency-limit-enable: false）。
 *
 * 引擎只依赖 CaptchaStore，Redis 适配在 framework/redis；HTTP 接口、配置和登录时的二次校验在 system。
 */
import { randomUUID } from 'node:crypto';

import { type CaptchaStore } from './captcha-store.js';
import {
  AesError,
  decrypt,
  encrypt,
  generateKey,
  parsePoint,
  parsePoints,
  type Point,
  pointJson,
  randomInt,
  randomRange,
} from './codec.js';
import {
  blankRaster,
  type CaptchaImages,
  CJK_FONT,
  cloneRaster,
  cutByTemplate,
  drawLine,
  drawTexts,
  jpgBase64,
  LATIN_FONT,
  loadCaptchaImages,
  pngBase64,
  type Raster,
  registerFonts,
  setPixel,
  type TextStroke,
  waterMarkStroke,
} from './draw.js';
import { missingGlyphs } from './font-glyphs.js';

/** 验证码类型，对应前端 captchaType 与 aj.captcha.type。 */
export type CaptchaType = 'blockPuzzle' | 'clickWord' | 'pictureWord';

export const CAPTCHA_TYPES: readonly CaptchaType[] = ['blockPuzzle', 'clickWord', 'pictureWord'];

export function parseCaptchaType(value: string): CaptchaType | null {
  return (CAPTCHA_TYPES as readonly string[]).includes(value) ? (value as CaptchaType) : null;
}

const KEY_PREFIX = 'RUNNING:CAPTCHA:';
const SECOND_KEY_PREFIX = 'RUNNING:CAPTCHA:second-';
const EXPIRES_SECONDS = 120;
const SECOND_EXPIRES_SECONDS = 180;
/** slip-offset 默认 5。 */
const SLIP_OFFSET = 5;
/** font-size 默认 25，水印字号为其一半。 */
const HAN_ZI_SIZE = 25;
const HAN_ZI_SIZE_HALF = Math.trunc(HAN_ZI_SIZE / 2);
const IMAGE_WIDTH = 310;
const IMAGE_HEIGHT = 155;
const WORD_COUNT = 4;
const PICTURE_CHARS = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
/** RepCodeEnum.API_CAPTCHA_INVALID 的文案。 */
export const CAPTCHA_INVALID = '验证码已失效，请重新获取';

/** AJ ClickWordCaptchaServiceImpl.HAN_ZI。 */
const HAN_ZI =
  '的一了是我不在人们有来他这上着个地到大里说就去子得也和那要下看天时过出小么起你都把好还多没为又可家学只以主会样年想生同老中十从自面前头道它后然走很像见两用她国动进成回什边作对开而己些现山民候经发工向事命给长水几义三声于高手知理眼志点心战二问但身方实吃做叫当住听革打呢真全才四已所敌之最光产情路分总条白话东席次亲如被花口放儿常气五第使写军吧文运再果怎定许快明行因别飞外树物活部门无往船望新带队先力完却站代员机更九您每风级跟笑啊孩万少直意夜比阶连车重便斗马哪化太指变社似士者干石满日决百原拿群究各六本思解立河村八难早论吗根共让相研今其书坐接应关信觉步反处记将千找争领或师结块跑谁草越字加脚紧爱等习阵怕月青半火法题建赶位唱海七女任件感准张团屋离色脸片科倒睛利世刚且由送切星导晚表够整认响雪流未场该并底深刻平伟忙提确近亮轻讲农古黑告界拉名呀土清阳照办史改历转画造嘴此治北必服雨穿内识验传业菜爬睡兴形量咱观苦体众通冲合破友度术饭公旁房极南枪读沙岁线野坚空收算至政城劳落钱特围弟胜教热展包歌类渐强数乡呼性音答哥际旧神座章帮啦受系令跳非何牛取入岸敢掉忽种装顶急林停息句区衣般报叶压慢叔背细';

/** AJ RepCodeEnum 的失败响应。 */
export interface RepError {
  readonly code: string;
  readonly msg: string;
}

export const repBlank = (field: string): RepError => ({ code: '0011', msg: `${field}不能为空` });
const repInvalid = (): RepError => ({ code: '6110', msg: CAPTCHA_INVALID });
const repCoordinate = (): RepError => ({ code: '6111', msg: '验证失败' });
const repFailed = (): RepError => ({ code: '6112', msg: '获取验证码失败,请联系管理员' });
const repError = (msg: string): RepError => ({ code: '0001', msg });

/** get 的结果（repData 中有值的字段）。 */
export interface GeneratedCaptcha {
  readonly originalImageBase64: string;
  readonly jigsawImageBase64: string | null;
  readonly wordList: string[] | null;
  readonly token: string;
  readonly secretKey: string;
}

/** 二次校验的结果：通过，或不通过时的 repMsg。 */
export type VerificationResult = { readonly passed: true } | { readonly passed: false; readonly message: string };

export interface CaptchaEngineOptions {
  readonly type: CaptchaType;
  readonly waterMark: string;
}

function newToken(): string {
  return randomUUID().replaceAll('-', '');
}

/** 本引擎生成的挑战 token：32 位小写十六进制。 */
export function isGeneratedToken(token: string): boolean {
  return /^[0-9a-f]{32}$/.test(token);
}

/** 坐标在图片范围内，且与挑战的差值不超过容差。滑块只比较 x，y 必须相同。 */
export function pointMatches(type: CaptchaType, actual: Point, expected: Point, tolerance: number): boolean {
  if (actual.x < 0 || actual.x > IMAGE_WIDTH || actual.y < 0 || actual.y > IMAGE_HEIGHT) {
    return false;
  }
  if (type === 'blockPuzzle') {
    return Math.abs(actual.x - expected.x) <= tolerance && actual.y === expected.y;
  }
  return Math.abs(actual.x - expected.x) <= tolerance && Math.abs(actual.y - expected.y) <= tolerance;
}

/** 一次部署一种类型的验证码引擎。 */
export class CaptchaEngine {
  private constructor(
    readonly type: CaptchaType,
    private readonly waterMark: string,
    private readonly images: CaptchaImages,
    private readonly store: CaptchaStore,
  ) {}

  /** 加载内置素材与字体。返回水印里字体缺字形的字符，供调用方告警。 */
  static async create(
    options: CaptchaEngineOptions,
    store: CaptchaStore,
  ): Promise<{ engine: CaptchaEngine; missing: string[] }> {
    const covered = registerFonts();
    const images = await loadCaptchaImages();
    return {
      engine: new CaptchaEngine(options.type, options.waterMark, images, store),
      missing: missingGlyphs(covered, options.waterMark),
    };
  }

  /** 生成挑战并写入一级键。 */
  async get(): Promise<GeneratedCaptcha | RepError> {
    let generated: { result: GeneratedCaptcha; stored: string } | RepError;
    switch (this.type) {
      case 'blockPuzzle':
        generated = await this.blockPuzzle();
        break;
      case 'clickWord':
        generated = await this.clickWord();
        break;
      case 'pictureWord':
        generated = await this.pictureWord();
        break;
    }
    if ('code' in generated) {
      return generated;
    }
    await this.store.set(KEY_PREFIX + generated.result.token, generated.stored, EXPIRES_SECONDS);
    return generated.result;
  }

  /** 滑块拼图：x ∈ [200, W-w)，y 随机（模板与底图同高时固定为 5）。干扰项 interference-options 基线为 0，不绘制。 */
  private async blockPuzzle(): Promise<{ result: GeneratedCaptcha; stored: string } | RepError> {
    const original = cloneRaster(this.pick(this.images.originals));
    const template = this.pick(this.images.blocks);
    const mark = waterMarkStroke(original, this.waterMark, HAN_ZI_SIZE_HALF);
    drawTexts(original, mark ? [mark] : []);
    let x = 5;
    if (original.width - template.width > 0) {
      const span = original.width - template.width - 200;
      if (span <= 0) {
        return repFailed();
      }
      x = randomInt(span) + 200;
    }
    let y = 5;
    if (original.height - template.height > 0) {
      y = randomInt(original.height - template.height) + 5;
    }
    const jigsaw = blankRaster(template.width, template.height);
    cutByTemplate(original, template, jigsaw, x);
    const secretKey = generateKey();
    return {
      result: {
        originalImageBase64: await jpgBase64(original),
        jigsawImageBase64: await pngBase64(jigsaw),
        wordList: null,
        token: newToken(),
        secretKey,
      },
      stored: pointJson({ secretKey, x, y }),
    };
  }

  /** 文字点选：4 个字按列分布，随机去掉前 3 个中的一个，其余 3 个按从左到右的顺序作为答案。 */
  private async clickWord(): Promise<{ result: GeneratedCaptcha; stored: string }> {
    const canvas = cloneRaster(this.pick(this.images.picClicks));
    const skip = randomRange(1, WORD_COUNT) - 1;
    const chars = [...HAN_ZI];
    const picked: string[] = [];
    while (picked.length < WORD_COUNT) {
      const char = chars[randomInt(chars.length)] ?? '的';
      if (!picked.includes(char)) {
        picked.push(char);
      }
    }
    const secretKey = generateKey();
    const average = Math.trunc(canvas.width / (WORD_COUNT + 1));
    const words: string[] = [];
    const points: string[] = [];
    const strokes: TextStroke[] = [];
    picked.forEach((word, i) => {
      const x =
        i === 0
          ? randomRange(HAN_ZI_SIZE_HALF + 1, average - HAN_ZI_SIZE_HALF)
          : randomRange(average * i + HAN_ZI_SIZE_HALF, average * i + average - HAN_ZI_SIZE_HALF);
      const y = randomRange(HAN_ZI_SIZE, canvas.height - HAN_ZI_SIZE);
      const rgb: [number, number, number] = [randomRange(1, 255), randomRange(1, 255), randomRange(1, 255)];
      const angle = (randomRange(-45, 45) * Math.PI) / 180;
      strokes.push({ text: word, font: CJK_FONT, size: HAN_ZI_SIZE, x, y, angle, rgb });
      if (i !== skip) {
        words.push(word);
        points.push(pointJson({ secretKey, x, y }));
      }
    });
    const mark = waterMarkStroke(canvas, this.waterMark, HAN_ZI_SIZE_HALF);
    if (mark) {
      strokes.push(mark);
    }
    drawTexts(canvas, strokes);
    return {
      result: {
        originalImageBase64: await pngBase64(canvas),
        jigsawImageBase64: null,
        wordList: words,
        token: newToken(),
        secretKey,
      },
      stored: `[${points.join(',')}]`,
    };
  }

  /** 图片文字：4 位大写字母数字，120×40，干扰线与噪点（yudao PictureWordCaptchaServiceImpl）。 */
  private async pictureWord(): Promise<{ result: GeneratedCaptcha; stored: string }> {
    let text = '';
    for (let i = 0; i < 4; i++) {
      text += PICTURE_CHARS[randomInt(PICTURE_CHARS.length)];
    }
    const width = 120;
    const height = 40;
    const randomColor = (min: number, max: number): [number, number, number] => [
      randomRange(min, max),
      randomRange(min, max),
      randomRange(min, max),
    ];
    const canvas = blankRaster(width, height);
    const background = randomColor(200, 250);
    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        setPixel(canvas, x, y, background);
      }
    }
    for (let i = 0; i < 10; i++) {
      drawLine(canvas, randomInt(width), randomInt(height), randomInt(width), randomInt(height), randomColor(100, 200));
    }
    const strokes: TextStroke[] = [...text].map((char, i) => ({
      text: char,
      font: LATIN_FONT,
      size: 24,
      x: 20 + 20 * i,
      y: 24 + randomInt(8),
      angle: (randomRange(-45, 45) * Math.PI) / 180,
      rgb: randomColor(20, 130),
    }));
    drawTexts(canvas, strokes);
    for (let i = 0; i < 100; i++) {
      setPixel(canvas, randomInt(width), randomInt(height), randomColor(0, 255));
    }
    const secretKey = generateKey();
    return {
      result: {
        originalImageBase64: await pngBase64(canvas),
        jigsawImageBase64: null,
        wordList: null,
        token: newToken(),
        secretKey,
      },
      stored: `${text},${secretKey}`,
    };
  }

  private pick(list: readonly Raster[]): Raster {
    const item = list[randomInt(list.length)];
    if (!item) {
      throw new Error('验证码素材为空');
    }
    return item;
  }

  /**
   * 一次校验：原子取出一级挑战并判定，通过后写入二级票据。返回 null 表示通过；返回 RepError 为 AJ 的失败响应。
   * Java 侧会落入 500 的情况（解密结果为空后 NPE、缓存或坐标格式不对）抛 Error。
   */
  async check(token: string, pointJsonText: string | null): Promise<RepError | null> {
    if (!isGeneratedToken(token)) {
      return repInvalid();
    }
    const stored = await this.store.take(KEY_PREFIX + token);
    if (stored === null) {
      return repInvalid();
    }
    let plain: string;
    let secretKey: string;
    if (this.type === 'pictureWord') {
      const comma = stored.indexOf(',');
      const code = comma >= 0 ? stored.slice(0, comma) : stored;
      secretKey = comma >= 0 ? stored.slice(comma + 1) : '';
      if (pointJsonText === null || code.toLowerCase() !== pointJsonText.toLowerCase()) {
        return repCoordinate();
      }
      plain = pointJsonText;
    } else {
      const expected = this.type === 'blockPuzzle' ? [parsePoint(stored)] : parsePoints(stored);
      const first = expected[0];
      if (!first) {
        throw new Error('验证码缓存格式不正确');
      }
      secretKey = first.secretKey;
      let decrypted: string | null;
      try {
        decrypted = decrypt(pointJsonText ?? '', secretKey);
      } catch (error) {
        if (error instanceof AesError) {
          return repError(error.message);
        }
        throw error;
      }
      if (decrypted === null) {
        throw new Error('验证码坐标为空');
      }
      const actual = this.type === 'blockPuzzle' ? [parsePoint(decrypted)] : parsePoints(decrypted);
      if (actual.length !== expected.length) {
        return repCoordinate();
      }
      const tolerance = this.type === 'blockPuzzle' ? SLIP_OFFSET : HAN_ZI_SIZE;
      for (let i = 0; i < expected.length; i++) {
        const expectedPoint = expected[i];
        const actualPoint = actual[i];
        if (!expectedPoint) {
          throw new Error('验证码缓存格式不正确');
        }
        if (!actualPoint) {
          throw new Error('验证码坐标格式不正确');
        }
        if (!pointMatches(this.type, actualPoint, expectedPoint, tolerance)) {
          return repCoordinate();
        }
      }
      plain = decrypted;
    }
    let ticket: string;
    try {
      ticket = encrypt(`${token}---${plain}`, secretKey);
    } catch (error) {
      if (error instanceof AesError) {
        return repError(error.message);
      }
      throw error;
    }
    await this.store.set(SECOND_KEY_PREFIX + ticket, token, SECOND_EXPIRES_SECONDS);
    return null;
  }

  /**
   * 二次校验（AbstractCaptchaService#verification）：二级票据存在即删除并通过。用删除结果判断，并发重放时只有一个
   * 请求能通过（Java 是 EXISTS + DEL 两步）。
   */
  async verification(captchaVerification: string): Promise<VerificationResult> {
    if (captchaVerification.trim() === '') {
      return { passed: false, message: 'captchaVerification不能为空' };
    }
    if (!(await this.store.delete(SECOND_KEY_PREFIX + captchaVerification))) {
      return { passed: false, message: CAPTCHA_INVALID };
    }
    return { passed: true };
  }
}
