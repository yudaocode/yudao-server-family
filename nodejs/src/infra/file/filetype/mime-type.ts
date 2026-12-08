import type { Magic } from './clause.js';
import type { MediaType } from './media-type.js';

/** 对应 MimeType.RootXML：按根元素的命名空间与本地名匹配 XML 类型。 */
export class RootXml {
  constructor(
    readonly namespaceURI: string,
    readonly localName: string,
  ) {}

  /** 空的命名空间与空串等价，本地名要求完全相等。 */
  matches(namespaceURI: string, localName: string): boolean {
    if (this.namespaceURI !== '') {
      if (this.namespaceURI !== namespaceURI) return false;
    } else if (namespaceURI !== '') {
      return false;
    }
    if (this.localName !== '') return this.localName === localName;
    return localName === '';
  }
}

/** 对应 Tika 的 MimeType：一个媒体类型及其 magic、root-XML、扩展名。 */
export class MimeType {
  readonly magics: Magic[] = [];
  readonly rootXml: RootXml[] = [];
  readonly extensions: string[] = [];
  interpreted = false;

  constructor(readonly type: MediaType) {}

  name(): string {
    return this.type.toString();
  }

  /** 对应 MimeType.addExtension：保持登记顺序，重复的不再加入。 */
  addExtension(ext: string): void {
    if (!this.extensions.includes(ext)) this.extensions.push(ext);
  }

  /** 对应 MimeType.getExtension：第一个登记的扩展名（含点），没有则空串。 */
  getExtension(): string {
    return this.extensions.length === 0 ? '' : this.extensions[0];
  }

  addRootXml(namespaceURI: string, localName: string): void {
    if (namespaceURI === '' && localName === '') {
      throw new Error('filetype: Both namespaceURI and localName cannot be empty');
    }
    this.rootXml.push(new RootXml(namespaceURI, localName));
  }

  /** 对应 MimeType.matchesXML。 */
  matchesXml(namespaceURI: string, localName: string): boolean {
    return this.rootXml.some((x) => x.matches(namespaceURI, localName));
  }

  addMagic(magic: Magic | null): void {
    if (magic !== null) this.magics.push(magic);
  }
}
