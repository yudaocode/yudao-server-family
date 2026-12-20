import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

import { compareMagic, javaCompareStrings, type Magic } from './clause.js';
import { parseUri } from './uri-utils.js';
import {
  MEDIA_TYPE_APPLICATION_XML,
  MEDIA_TYPE_OCTET_STREAM,
  MEDIA_TYPE_TEXT_HTML,
  MEDIA_TYPE_TEXT_PLAIN,
  parseMediaType,
  type MediaType,
} from './media-type.js';
import { MimeTypesReader } from './mime-types-reader.js';
import { MimeType } from './mime-type.js';
import { Patterns } from './patterns.js';
import { MediaTypeRegistry } from './registry.js';
import { detectText } from './text-detector.js';
import { extractRootElement } from './xml-root.js';

/** resources/tika：源码（src/infra/file/filetype）与产物（dist/infra/file/filetype）到包根的层级相同。 */
const TIKA_RESOURCES = fileURLToPath(new URL('../../../../resources/tika/', import.meta.url));

/** 对应 MimeTypes.getMinLength()：magic 与 XML 根元素只看文件头部 64KB。 */
const MAGIC_HEADER_LENGTH = 64 * 1024;

/** 对应 MimeTypeException。 */
export class MimeTypeError extends Error {
  constructor(message: string) {
    super(`filetype: ${message}`);
    this.name = 'MimeTypeError';
  }
}

/** 对应 Tika 的 MimeTypes（在只有 tika-core、没有额外 Detector 服务时，DefaultDetector 等价于它）。 */
export class MimeTypes {
  readonly registry = new MediaTypeRegistry();
  readonly types = new Map<string, MimeType>();
  readonly patterns = new Patterns(this.registry);
  readonly rootMimeType = new MimeType(MEDIA_TYPE_OCTET_STREAM);
  readonly textMimeType = new MimeType(MEDIA_TYPE_TEXT_PLAIN);
  readonly htmlMimeType = new MimeType(MEDIA_TYPE_TEXT_HTML);
  readonly xmlMimeType = new MimeType(MEDIA_TYPE_APPLICATION_XML);
  magics: Magic[] = [];
  xmls: MimeType[] = [];

  constructor() {
    this.add(this.rootMimeType);
    this.add(this.textMimeType);
    this.add(this.xmlMimeType);
  }

  add(t: MimeType): void {
    this.registry.addType(t.type);
    this.types.set(t.type.toString(), t);
  }

  /** 对应 MimeTypes.forName：按规范化后的名字查找，没有则新建并登记。仅用于载入 XML。 */
  forNameRegister(name: string): MimeType {
    const t = parseMediaType(name);
    if (t === null) throw new MimeTypeError(`Invalid media type name: ${name}`);
    const existing = this.types.get(this.registry.normalize(t).toString());
    if (existing !== undefined) return existing;
    const mime = new MimeType(t);
    this.add(mime);
    return mime;
  }

  /**
   * 对应 MimeTypes.forName 的查询语义，但不登记新类型（Java 会把未知类型登记进全局表，
   * 这里是并发读，登记只会让表无限增长，且不影响任何识别结果）。
   */
  forName(name: string): MimeType {
    const t = parseMediaType(name);
    if (t === null) throw new MimeTypeError(`Invalid media type name: ${name}`);
    return this.types.get(this.registry.normalize(t).toString()) ?? new MimeType(t);
  }

  /** 对应 MimeTypes.init：汇总所有类型的 magic 与 root-XML，并排序。 */
  init(): void {
    const names = [...this.types.keys()].sort();
    this.magics = [];
    this.xmls = [];
    for (const n of names) {
      const t = this.types.get(n) as MimeType;
      this.magics.push(...t.magics);
      if (t.rootXml.length > 0) this.xmls.push(t);
    }
    this.magics.sort(compareMagic);
    this.xmls.sort((a, b) => javaCompareStrings(a.name(), b.name()));
    this.patterns.finish();
  }

  /** 对应 MimeTypes.getMimeType(String)：先按原名，再按小写名，都不匹配则为 octet-stream。 */
  getMimeTypeByName(name: string): MimeType {
    return (
      this.patterns.matches(name) ?? this.patterns.matches(javaToLowerEnglish(name)) ?? this.rootMimeType
    );
  }

  /**
   * 对应 MimeTypes.getMimeType(byte[])：按 magic 优先级匹配，XML 与 HTML 再按根元素细分，
   * 没有任何 magic 命中时按文本统计兜底。data 最多 64KB。
   */
  getMimeTypes(data: Uint8Array): MimeType[] {
    if (data.length === 0) return [this.rootMimeType];
    const result: MimeType[] = [];
    let currentPriority = -1;
    for (const mg of this.magics) {
      if (currentPriority > 0 && currentPriority > mg.priority) break;
      if (mg.eval(data)) {
        result.push(mg.type);
        currentPriority = mg.priority;
      }
    }
    if (result.length > 0) {
      result.forEach((matched, i) => {
        const name = matched.name();
        if (name !== 'application/xml' && name !== 'text/html') return;
        const root = extractRootElement(data);
        if (root !== null) {
          const hit = this.xmls.find((t) => t.matchesXml(root.ns, root.local));
          if (hit !== undefined) result[i] = hit;
        } else if (name === 'application/xml') {
          // XML 的 magic 优先级高于 HTML：走到这里可能是不合法 XML 的 HTML（TIKA-2419），先单独试 HTML 的 magic，
          // 否则判为格式不正确的 XML，降为 text/plain
          const isHtml = this.magics.some((mg) => mg.type.type.equals(this.htmlMimeType.type) && mg.eval(data));
          result[i] = isHtml ? this.htmlMimeType : this.textMimeType;
        }
      });
      return result;
    }
    if (detectText(data, MAGIC_HEADER_LENGTH)) return [this.textMimeType];
    return [this.rootMimeType];
  }

  /** 对应 MimeTypes.applyHint：线索类型与某个候选相同或是其子类型时，用线索替换；否则保持候选。 */
  applyHint(possible: MimeType[], hint: MimeType): MimeType[] {
    if (possible.length === 0) return [hint];
    for (const t of possible) {
      if (hint.type.equals(t.type) || this.registry.isSpecializationOf(hint.type, t.type)) return [hint];
    }
    return possible;
  }

  /**
   * 对应 Tika.detect(byte[], name) 经 CompositeDetector 到 MimeTypes.detect 的全过程：
   * 读取头部 64KB 做 magic 匹配，再把文件名当线索细分。resourceName 为 null 表示不带文件名。
   */
  detect(input: Uint8Array, resourceName: string | null): MediaType {
    const data = input.length > MAGIC_HEADER_LENGTH ? input.subarray(0, MAGIC_HEADER_LENGTH) : input;
    let possible = this.getMimeTypes(data);

    if (resourceName !== null) {
      const hintName = resourceNameForHint(resourceName);
      if (hintName !== null) {
        const hint = this.getMimeTypeByName(hintName.name);
        // 服务端脚本（php、jsp 等）的扩展名在 http(s) 地址里不可信
        if (!(hintName.isHttp && hint.interpreted)) possible = this.applyHint(possible, hint);
      }
    }

    const detected = possible.length === 0 ? MEDIA_TYPE_OCTET_STREAM : possible[0].type;
    // CompositeDetector：只有比 octet-stream 更具体的结果才采用
    if (this.registry.isSpecializationOf(detected, MEDIA_TYPE_OCTET_STREAM)) return detected;
    return MEDIA_TYPE_OCTET_STREAM;
  }
}

/** 近似 String.toLowerCase(Locale.ENGLISH)：JS 的 toLowerCase 与 Java 一样处理 U+0130 展开与词尾 sigma。 */
function javaToLowerEnglish(s: string): string {
  return s.toLowerCase();
}

/**
 * 对应 MimeTypes.detect 里从 resourceName 取文件名的步骤：
 * 先当 URI 解析，取解码后 path 的最后一段；不合法的 URI 直接用原字符串。没有可用的文件名时返回 null。
 */
function resourceNameForHint(resourceName: string): { name: string; isHttp: boolean } | null {
  const res = parseUri(resourceName);
  if (res === null) return { name: resourceName, isHttp: false };
  const isHttp = res.scheme !== null && res.scheme.startsWith('http');
  if (res.path === null) return null;
  const slash = res.path.lastIndexOf('/');
  if (slash + 1 < res.path.length) return { name: res.path.slice(slash + 1), isHttp };
  return null;
}

let defaultMimeTypes: MimeTypes | undefined;
let defaultMimeTypesError: unknown;

/** 解析内嵌的 tika-mimetypes.xml（tika-core 3.3.1 jar 里的原文，见同目录 NOTICE），对应 MimeTypesFactory.create。 */
export function loadMimeTypes(xml: string): MimeTypes {
  const m = new MimeTypes();
  new MimeTypesReader(m).read(xml);
  m.init();
  return m;
}

/** 对应 MimeTypes.getDefaultMimeTypes()：首次调用时从 resources/tika 读取并解析，结果（含失败）缓存。 */
export function getDefaultMimeTypes(): MimeTypes {
  if (defaultMimeTypes === undefined && defaultMimeTypesError === undefined) {
    try {
      defaultMimeTypes = loadMimeTypes(readFileSync(`${TIKA_RESOURCES}tika-mimetypes.xml`, 'utf8'));
    } catch (error) {
      defaultMimeTypesError = error;
    }
  }
  if (defaultMimeTypes === undefined) throw defaultMimeTypesError;
  return defaultMimeTypes;
}
