/**
 * 验证码的图像合成与字体渲染（@napi-rs/canvas）。像素运算在 RGBA 数组上做，文字用 canvas 绘制。
 *
 * 底图原样取自 Java 基线 yudao-module-system/src/main/resources/images（MIT 许可，原版权与许可文本在
 * resources/captcha/LICENSE-images.txt）；字体为 Noto Sans SC Bold、Noto Sans Bold 的子集（SIL OFL 1.1，
 * 许可文本在 resources/captcha/fonts/），只含验证码用到的汉字、水印「芋道源码」与可打印 ASCII，最小镜像不需要系统字体。
 */
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { Canvas, GlobalFonts, ImageData, loadImage } from '@napi-rs/canvas';

import { readCoveredCodePoints } from './font-glyphs.js';

/** resources/captcha：源码（src/framework/captcha）与产物（dist/framework/captcha）到包根的层级相同。 */
export const CAPTCHA_RESOURCES = fileURLToPath(new URL('../../../resources/captcha/', import.meta.url));

export const CJK_FONT = 'YudaoCaptchaCJK';
export const LATIN_FONT = 'YudaoCaptchaLatin';

/** 解码后的 RGBA 图像。 */
export interface Raster {
  readonly width: number;
  readonly height: number;
  readonly data: Uint8ClampedArray;
}

export interface CaptchaImages {
  readonly originals: Raster[];
  readonly blocks: Raster[];
  readonly picClicks: Raster[];
}

let fontsRegistered = false;

/** 注册随包字体（进程内一次），返回中文字体覆盖的码点，供水印字形检查。 */
export function registerFonts(): Set<number> {
  const cjkPath = join(CAPTCHA_RESOURCES, 'fonts', 'NotoSansSC-Bold-captcha.ttf');
  const latinPath = join(CAPTCHA_RESOURCES, 'fonts', 'NotoSans-Bold-captcha.ttf');
  if (!fontsRegistered) {
    if (!GlobalFonts.registerFromPath(cjkPath, CJK_FONT) || !GlobalFonts.registerFromPath(latinPath, LATIN_FONT)) {
      throw new Error('注册验证码字体失败');
    }
    fontsRegistered = true;
  }
  return readCoveredCodePoints(readFileSync(cjkPath));
}

/** 读取一个目录下的 png（只看顶层文件，按文件名排序）。 */
async function loadDirectory(dir: string): Promise<Raster[]> {
  const path = join(CAPTCHA_RESOURCES, dir);
  const names = readdirSync(path, { withFileTypes: true })
    .filter((entry) => entry.isFile() && entry.name.endsWith('.png'))
    .map((entry) => entry.name)
    .sort();
  const rasters: Raster[] = [];
  for (const name of names) {
    const image = await loadImage(readFileSync(join(path, name)));
    const canvas = new Canvas(image.width, image.height);
    const context = canvas.getContext('2d');
    context.drawImage(image, 0, 0);
    const pixels = context.getImageData(0, 0, image.width, image.height);
    rasters.push({ width: image.width, height: image.height, data: new Uint8ClampedArray(pixels.data) });
  }
  if (rasters.length === 0) {
    throw new Error(`验证码图片目录 ${dir} 为空`);
  }
  return rasters;
}

export async function loadCaptchaImages(): Promise<CaptchaImages> {
  return {
    originals: await loadDirectory('jigsaw/original'),
    blocks: await loadDirectory('jigsaw/slidingBlock'),
    picClicks: await loadDirectory('pic-click'),
  };
}

export function cloneRaster(source: Raster): Raster {
  return { width: source.width, height: source.height, data: new Uint8ClampedArray(source.data) };
}

export function blankRaster(width: number, height: number): Raster {
  return { width, height, data: new Uint8ClampedArray(width * height * 4) };
}

/** 一段文字的绘制参数：size 为字号（1pt = 1px），(x, y) 为基线起点，angle 为绕起点的旋转角（弧度，顺时针为正）。 */
export interface TextStroke {
  readonly text: string;
  readonly font: string;
  readonly size: number;
  readonly x: number;
  readonly y: number;
  readonly angle: number;
  readonly rgb: readonly [number, number, number];
}

/** 在图像上绘制文字（Java2D drawString 的语义：基线起点、字形随 AffineTransform 绕起点旋转）。 */
export function drawTexts(target: Raster, strokes: readonly TextStroke[]): void {
  if (strokes.length === 0) {
    return;
  }
  const canvas = new Canvas(target.width, target.height);
  const context = canvas.getContext('2d');
  context.putImageData(new ImageData(target.data, target.width, target.height), 0, 0);
  for (const stroke of strokes) {
    context.save();
    context.font = `${stroke.size}px ${stroke.font}`;
    context.fillStyle = `rgb(${stroke.rgb[0]}, ${stroke.rgb[1]}, ${stroke.rgb[2]})`;
    context.textBaseline = 'alphabetic';
    context.translate(stroke.x, stroke.y);
    context.rotate(stroke.angle);
    context.fillText(stroke.text, 0, 0);
    context.restore();
  }
  target.data.set(context.getImageData(0, 0, target.width, target.height).data);
}

/** AJ getEnOrChLength：多字节字符按「中文」计，(HAN_ZI_SIZE / 2) * 中文数 + 5 + 英文数 * 8。 */
export function waterMarkWidth(text: string, halfSize: number): number {
  let chinese = 0;
  let english = 0;
  for (const char of text) {
    if (Buffer.byteLength(char, 'utf8') > 1) {
      chinese++;
    } else {
      english++;
    }
  }
  return halfSize * chinese + 5 + english * 8;
}

/** 水印：白色、HAN_ZI_SIZE / 2 字号，位于右下角。 */
export function waterMarkStroke(target: Raster, text: string, halfSize: number): TextStroke | null {
  if (text === '') {
    return null;
  }
  return {
    text,
    font: CJK_FONT,
    size: halfSize,
    x: target.width - waterMarkWidth(text, halfSize),
    y: target.height - halfSize + 7,
    angle: 0,
    rgb: [255, 255, 255],
  };
}

export function setPixel(target: Raster, x: number, y: number, rgb: readonly [number, number, number]): void {
  if (x < 0 || y < 0 || x >= target.width || y >= target.height) {
    return;
  }
  const offset = (y * target.width + x) * 4;
  target.data[offset] = rgb[0];
  target.data[offset + 1] = rgb[1];
  target.data[offset + 2] = rgb[2];
  target.data[offset + 3] = 255;
}

/** Bresenham 直线（Java2D drawLine，1px）。 */
export function drawLine(
  target: Raster,
  fromX: number,
  fromY: number,
  toX: number,
  toY: number,
  rgb: readonly [number, number, number],
): void {
  let x = fromX;
  let y = fromY;
  const dx = Math.abs(toX - x);
  const dy = -Math.abs(toY - y);
  const sx = x < toX ? 1 : -1;
  const sy = y < toY ? 1 : -1;
  let error = dx + dy;
  for (;;) {
    setPixel(target, x, y, rgb);
    if (x === toX && y === toY) {
      return;
    }
    const doubled = 2 * error;
    if (doubled >= dy) {
      error += dy;
      x += sx;
    }
    if (doubled <= dx) {
      error += dx;
      y += sy;
    }
  }
}

/** 凹槽色：3×3 邻域按列读取，跳过每列中间一行，6 个像素求和后除以 8（AJ readNeighborPixel）。 */
function grooveColor(source: Raster, x: number, y: number): [number, number, number] {
  let r = 0;
  let g = 0;
  let b = 0;
  for (let tx = x - 1; tx <= x + 1; tx++) {
    for (let row = 0, ty = y - 1; ty <= y + 1; row++, ty++) {
      if (row === 1) {
        continue;
      }
      let px = tx;
      let py = ty;
      if (px < 0) {
        px = -px;
      } else if (px >= source.width) {
        px = x;
      }
      if (py < 0) {
        py = -py;
      } else if (py >= source.height) {
        py = y;
      }
      const offset = (py * source.width + px) * 4;
      r += source.data[offset] ?? 0;
      g += source.data[offset + 1] ?? 0;
      b += source.data[offset + 2] ?? 0;
    }
  }
  return [Math.trunc(r / 8), Math.trunc(g / 8), Math.trunc(b / 8)];
}

/** AJ cutByTemplate：模板不透明处抠出滑块并在底图留下凹槽，半透明边缘与白色混合。 */
export function cutByTemplate(original: Raster, template: Raster, jigsaw: Raster, x: number): void {
  for (let i = 0; i < template.width; i++) {
    for (let j = 0; j < template.height; j++) {
      const ox = x + i;
      if (ox < 0 || ox >= original.width || j >= original.height) {
        continue;
      }
      const alpha = template.data[(j * template.width + i) * 4 + 3] ?? 0;
      const sourceOffset = (j * original.width + ox) * 4;
      const jigsawOffset = (j * jigsaw.width + i) * 4;
      const r = original.data[sourceOffset] ?? 0;
      const g = original.data[sourceOffset + 1] ?? 0;
      const b = original.data[sourceOffset + 2] ?? 0;
      if (alpha > 200) {
        jigsaw.data[jigsawOffset] = r;
        jigsaw.data[jigsawOffset + 1] = g;
        jigsaw.data[jigsawOffset + 2] = b;
        jigsaw.data[jigsawOffset + 3] = alpha;
        const groove = grooveColor(original, ox, j);
        original.data[sourceOffset] = groove[0];
        original.data[sourceOffset + 1] = groove[1];
        original.data[sourceOffset + 2] = groove[2];
        original.data[sourceOffset + 3] = 255;
      } else if (alpha > 0) {
        const ratio = alpha / 255;
        const blend = (channel: number): number => Math.trunc(channel * (1 - ratio) + 255 * ratio);
        original.data[sourceOffset] = blend(r);
        original.data[sourceOffset + 1] = blend(g);
        original.data[sourceOffset + 2] = blend(b);
        original.data[sourceOffset + 3] = 255;
        jigsaw.data[jigsawOffset] = 255;
        jigsaw.data[jigsawOffset + 1] = 255;
        jigsaw.data[jigsawOffset + 2] = 255;
        jigsaw.data[jigsawOffset + 3] = alpha;
      }
    }
  }
}

function toCanvas(raster: Raster, opaque: boolean): Canvas {
  const canvas = new Canvas(raster.width, raster.height);
  const data = new Uint8ClampedArray(raster.data);
  if (opaque) {
    for (let i = 3; i < data.length; i += 4) {
      data[i] = 255;
    }
  }
  canvas.getContext('2d').putImageData(new ImageData(data, raster.width, raster.height), 0, 0);
  return canvas;
}

export async function pngBase64(raster: Raster): Promise<string> {
  return (await toCanvas(raster, false).encode('png')).toString('base64');
}

/** JPG 没有透明通道，先铺成不透明（ImageIO 默认质量约 0.75）。 */
export async function jpgBase64(raster: Raster): Promise<string> {
  return (await toCanvas(raster, true).encode('jpeg', 75)).toString('base64');
}
