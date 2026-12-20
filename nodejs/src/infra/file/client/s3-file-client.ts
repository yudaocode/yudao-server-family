/**
 * S3 存储器，对应 Java S3FileClient（AWS SDK for Java v2）：MinIO、RustFS、阿里云、腾讯云、七牛云、华为云等 S3 兼容服务。
 * 客户端库是 `@aws-sdk/client-s3` 与 `@aws-sdk/s3-request-presigner`（与 Java 同为 AWS SDK）。
 */
import { DeleteObjectCommand, GetObjectCommand, PutObjectCommand, S3Client } from '@aws-sdk/client-s3';
import { getSignedUrl } from '@aws-sdk/s3-request-presigner';

import { SystemError } from '../../../framework/common/exception/service-exception.js';
import { decodeUrlPath, encodeUrlPath, removeUrlPathQueryAndFragment } from '../file-url.js';
import { detectByName, isScriptable } from '../filetype/filetype.js';
import type { ClientConfig } from './client-config.js';
import type { FileClient } from './file-client.js';

/** S3FileClient#EXPIRATION_DEFAULT：预签名地址的默认有效期 24 小时。 */
const PRESIGN_EXPIRES_SECONDS = 24 * 60 * 60;
/** 计算 presignDomain 时本地签名用的对象名（不访问存储）。 */
const PRESIGN_DOMAIN_KEY = 'presign-domain';
/** 配置与 endpoint 都推不出区域时的默认值。 */
const DEFAULT_REGION = 'us-east-1';

const ENDPOINT_QINIU = 'qiniucs.com';
const ENDPOINT_ALIYUN = 'aliyuncs.com';
const ENDPOINT_TENCENT = 'myqcloud.com';

/** 由配置推出的地址（S3FileClient#doInit）。 */
export interface S3Addresses {
  domain: string;
  endpoint: string;
  presignerEndpoint: string;
  region: string;
}

/** hutool HttpUtil.isHttp、isHttps：不区分大小写的 `http://`、`https://` 前缀。 */
function isHttpUrl(text: string): boolean {
  const lower = text.slice(0, 8).toLowerCase();
  return lower.startsWith('http://') || lower.startsWith('https://');
}

/** S3FileClient#buildDomain：endpoint 已带协议（MinIO、RustFS）时为 `endpoint/bucket`，否则为 `https://bucket.endpoint`。 */
export function buildS3Domain(endpoint: string, bucket: string): string {
  return isHttpUrl(endpoint) ? `${endpoint}/${bucket}` : `https://${bucket}.${endpoint}`;
}

/** S3FileClient#buildEndpoint：补全协议头。 */
export function buildS3Endpoint(endpoint: string): string {
  return isHttpUrl(endpoint) ? endpoint : `https://${endpoint}`;
}

/**
 * S3FileClient#buildPresignerEndpoint：阿里云 OSS、七牛云的自定义域名只用于访问，签名用服务商的 endpoint；其它按 domain 去掉
 * 桶：路径风格去掉结尾的 `/bucket`，虚拟主机风格把 `://bucket.` 换成 `://`。domain 是补全之后的值。
 */
export function buildS3PresignerEndpoint(endpoint: string, domain: string, bucket: string, pathStyle: boolean): string {
  if (endpoint.includes(ENDPOINT_ALIYUN) || endpoint.includes(ENDPOINT_QINIU)) {
    return buildS3Endpoint(endpoint);
  }
  if (pathStyle) {
    return domain.endsWith(`/${bucket}`) ? domain.slice(0, domain.length - bucket.length - 1) : domain;
  }
  return domain.replaceAll(`://${bucket}.`, '://');
}

/**
 * 取 host 从 begin 到 marker 第一次出现之前的部分；没有 marker 时为 undefined（Java 先判断 contains）。起点在终点之后时同 Java
 * `String#substring` 抛 StringIndexOutOfBoundsException（客户端建不出来，按系统异常）。
 */
function regionBetween(host: string, begin: number, marker: string): string | undefined {
  const end = host.indexOf(marker);
  if (end < 0) {
    return undefined;
  }
  if (begin > end) {
    throw new SystemError(`StringIndexOutOfBoundsException: begin ${begin}, end ${end}, length ${host.length}`);
  }
  return host.slice(begin, end);
}

/** S3FileClient#resolveRegion：优先级为配置的区域、从 endpoint 解析的区域、默认 us-east-1。 */
export function resolveS3Region(region: string, endpoint: string): string {
  if (region !== '') {
    return region;
  }
  if (endpoint === '') {
    return DEFAULT_REGION;
  }
  let host = endpoint;
  if (isHttpUrl(endpoint)) {
    try {
      host = new URL(endpoint).hostname;
    } catch {
      return DEFAULT_REGION;
    }
  }
  if (host === '') {
    return DEFAULT_REGION;
  }
  // AWS：s3.{region}.amazonaws.com，s3-accelerate 等其它前缀用默认值
  if (host.includes('amazonaws.com')) {
    if (host.startsWith('s3.')) {
      const part = regionBetween(host, 3, '.amazonaws.com');
      if (part !== undefined && part !== '' && part !== 'accelerate') {
        return part;
      }
    }
    return DEFAULT_REGION;
  }
  // 阿里云 OSS：oss-{region}.aliyuncs.com；腾讯云 COS：cos.{region}.myqcloud.com
  for (const [domain, prefix] of [
    [ENDPOINT_ALIYUN, 'oss-'],
    [ENDPOINT_TENCENT, 'cos.'],
  ] as const) {
    if (host.includes(domain) && host.startsWith(prefix)) {
      const part = regionBetween(host, prefix.length, `.${domain}`);
      if (part !== undefined && part !== '') {
        return part;
      }
    }
  }
  // MinIO、RustFS、七牛云等
  return DEFAULT_REGION;
}

/** 由配置推出访问域名、两个 endpoint 与区域。 */
export function planS3(endpoint: string, domain: string, bucket: string, region: string, pathStyle: boolean): S3Addresses {
  const resolvedRegion = resolveS3Region(region, endpoint);
  const fullDomain = domain === '' ? buildS3Domain(endpoint, bucket) : domain;
  return {
    domain: fullDomain,
    endpoint: buildS3Endpoint(endpoint),
    presignerEndpoint: buildS3PresignerEndpoint(endpoint, fullDomain, bucket, pathStyle),
    region: resolvedRegion,
  };
}

/** endpoint 须是 http、https 地址（Java URI.create 后交给 SDK），否则客户端建不出来（按系统异常）。 */
function checkEndpoint(endpoint: string): void {
  let parsed: URL;
  try {
    parsed = new URL(endpoint);
  } catch {
    throw new SystemError('S3 endpoint 必须是 http 或 https 地址');
  }
  if ((parsed.protocol !== 'http:' && parsed.protocol !== 'https:') || parsed.host === '') {
    throw new SystemError('S3 endpoint 必须是 http 或 https 地址');
  }
}

function failure(message: string, cause: unknown): SystemError {
  return new SystemError(message, { cause });
}

/**
 * S3FileClient。Java 每个配置各留一个 S3Client 与 S3Presigner；这里每次取客户端时按配置新建（构造不访问网络），没有跨请求共享的
 * 状态。presigner 与 client 是两个 S3Client：presigner 的地址与 client 不同（阿里云、七牛云的自定义域名只用于访问）。
 *
 * - 校验和：`@aws-sdk` 默认给上传加 `x-amz-checksum-crc32`、给预签名 PUT 加同名参数；Java 关闭了分块编码，这里设为
 *   WHEN_REQUIRED，不加这些头和参数；
 * - 超时：连接 2 秒、套接字空闲 30 秒（AWS SDK for Java v2 默认的 Apache 客户端），超时抛错而不是只打印警告。
 */
export class S3FileClient implements FileClient {
  private readonly bucket: string;
  private readonly addresses: S3Addresses;
  /** 公开访问：enablePublicAccess 不是 false（null 也算公开，兼容老版本）。 */
  private readonly publicAccess: boolean;
  private readonly client: S3Client;
  private readonly presigner: S3Client;
  private presignDomainValue: string | null = null;

  constructor(
    readonly id: bigint,
    config: ClientConfig,
  ) {
    const pathStyle = config.bool('enablePathStyleAccess') === true;
    this.publicAccess = config.bool('enablePublicAccess') !== false;
    this.bucket = config.str('bucket');
    this.addresses = planS3(config.str('endpoint'), config.str('domain'), this.bucket, config.str('region'), pathStyle);
    checkEndpoint(this.addresses.endpoint);
    checkEndpoint(this.addresses.presignerEndpoint);
    const options = (endpoint: string) =>
      new S3Client({
        endpoint,
        region: this.addresses.region,
        credentials: { accessKeyId: config.str('accessKey'), secretAccessKey: config.str('accessSecret') },
        forcePathStyle: pathStyle,
        requestChecksumCalculation: 'WHEN_REQUIRED',
        responseChecksumValidation: 'WHEN_REQUIRED',
        requestHandler: { connectionTimeout: 2_000, requestTimeout: 30_000, throwOnRequestTimeout: true },
      });
    this.client = options(this.addresses.endpoint);
    this.presigner = options(this.addresses.presignerEndpoint);
  }

  /** 预签名地址的域名：对任意对象名本地签名一次，去掉对象名与签名参数后剩下的部分。入库的预签名地址靠它识别并还原对象名。 */
  private async presignDomain(): Promise<string> {
    if (this.presignDomainValue === null) {
      const signed = await getSignedUrl(this.presigner, new GetObjectCommand({ Bucket: this.bucket, Key: PRESIGN_DOMAIN_KEY }), {
        expiresIn: PRESIGN_EXPIRES_SECONDS,
      });
      const base = removeUrlPathQueryAndFragment(signed);
      const suffix = `/${PRESIGN_DOMAIN_KEY}`;
      this.presignDomainValue = base.endsWith(suffix) ? base.slice(0, base.length - suffix.length) : base;
    }
    return this.presignDomainValue;
  }

  /**
   * S3FileClient#upload：可携带脚本的类型（SVG、HTML、XML）加 `Content-Disposition: attachment`，直链打开时按附件下载。返回
   * presignGet(path)：公开访问为拼接的地址，私有访问为 24 小时的预签名地址。
   */
  async upload(content: Buffer, path: string, contentType: string): Promise<string> {
    try {
      await this.client.send(
        new PutObjectCommand({
          Bucket: this.bucket,
          Key: path,
          Body: content,
          ContentType: contentType,
          ContentLength: content.length,
          ...(isScriptable(contentType) ? { ContentDisposition: 'attachment' } : {}),
        }),
      );
    } catch (error) {
      throw failure('上传到 S3 失败', error);
    }
    return this.presignGet(path);
  }

  /** S3FileClient#delete：S3 的删除对不存在的对象同样成功。 */
  async delete(path: string): Promise<void> {
    try {
      await this.client.send(new DeleteObjectCommand({ Bucket: this.bucket, Key: path }));
    } catch (error) {
      throw failure('删除 S3 对象失败', error);
    }
  }

  /** S3FileClient#getStream：对象不存在时 Java 的 SDK 抛 NoSuchKeyException（不返回 null），这里同样按系统异常，不是 404。 */
  async read(path: string): Promise<Buffer> {
    try {
      const response = await this.client.send(new GetObjectCommand({ Bucket: this.bucket, Key: path }));
      if (response.Body === undefined) {
        throw new Error('S3 响应没有内容');
      }
      return Buffer.from(await response.Body.transformToByteArray());
    } catch (error) {
      throw failure('读取 S3 对象失败', error);
    }
  }

  /** S3FileClient#presignPutUrl：PUT 预签名，24 小时。 */
  async presignPut(path: string): Promise<string> {
    try {
      return await getSignedUrl(this.presigner, new PutObjectCommand({ Bucket: this.bucket, Key: path }), { expiresIn: PRESIGN_EXPIRES_SECONDS });
    } catch (error) {
      throw failure('生成 S3 预签名上传地址失败', error);
    }
  }

  /**
   * S3FileClient#presignGetUrl 的第 1 步：以 domain、presignDomain 加 `/` 开头的完整地址去掉域名、查询串与片段，再按 URL 路径
   * 解码（`+` 保持字面）还原对象名；其它输入按已经是未编码的对象名。
   */
  private async objectName(url: string): Promise<string> {
    let domain: string | null = null;
    if (url.startsWith(`${this.addresses.domain}/`)) {
      domain = this.addresses.domain;
    } else {
      const presignDomain = await this.presignDomain();
      if (url.startsWith(`${presignDomain}/`)) {
        domain = presignDomain;
      }
    }
    return domain === null ? url : decodeUrlPath(removeUrlPathQueryAndFragment(url.slice(domain.length + 1)));
  }

  /**
   * S3FileClient#presignGetUrl：公开访问返回 `domain/按段编码的对象名`，不签名；私有访问返回 GET 预签名地址，有效期默认 24 小时，
   * 对象名的扩展名是 SVG、HTML、XML 等可携带脚本的类型时带 `response-content-disposition=attachment`。
   */
  async presignGet(url: string, expirationSeconds: number | null = null): Promise<string> {
    const path = await this.objectName(url);
    if (this.publicAccess) {
      return `${this.addresses.domain}/${encodeUrlPath(path)}`;
    }
    try {
      const command = new GetObjectCommand({
        Bucket: this.bucket,
        Key: path,
        ...(isScriptable(detectByName(path)) ? { ResponseContentDisposition: 'attachment' } : {}),
      });
      return await getSignedUrl(this.presigner, command, { expiresIn: expirationSeconds ?? PRESIGN_EXPIRES_SECONDS });
    } catch (error) {
      throw failure('生成 S3 预签名读取地址失败', error);
    }
  }
}
