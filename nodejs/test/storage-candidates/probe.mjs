/**
 * S3（@aws-sdk/client-s3、minio）、FTP（basic-ftp）、SFTP（ssh2-sftp-client）候选在 run.sh 起的本机替身上的检查。
 *
 * 每个候选包成同样的存储器（upload、read、remove、close），检查：
 * - 上传后读回字节一致（5 MiB 随机内容与带中文、空格、#?&%+ 的对象名），另经 docker exec 在容器文件系统上核对（S3 用匿名的
 *   预签名地址读回）；
 * - 对象不存在时的错误形态（Java：S3、SFTP 按系统异常，FTP 的 550 按 404）；
 * - 删除后读不到、再删不报错（删除幂等）；
 * - 先写对象再登记、登记失败按写入前的状态补偿（nodejs/AGENTS.md 第 11 节「外置存储样板」）：写入前确认不存在的（新建）删除本次对象；
 *   写入前已存在的（覆盖，Java 同一天同名上传得到同一路径）先在旁边备份，失败后恢复旧内容、不碰原登记，绝不删除；探测失败
 *   （连接、权限、父目录或桶不可访问）不写入。另用受控交错记录远端并发写入时的实际限制（NOTE）；
 * - 错误凭据、不可达地址的失败形态与用时；同一个客户端的并发调用；各自的协议边界（S3 分块编码与校验和、预签名、虚拟主机风格；
 *   FTP 主动模式；SFTP 主机密钥）。
 * 结果逐条打印 CHECK OK / CHECK FAIL / NOTE，汇总写 $SC_OUT/result.json；有 FAIL 时退出码 1。
 */
import { execFileSync } from 'node:child_process';
import { createHash, randomBytes } from 'node:crypto';
import { writeFileSync } from 'node:fs';
import { request as httpRequest } from 'node:http';
import { createServer } from 'node:net';
import { join } from 'node:path';
import { PassThrough, Readable, Writable } from 'node:stream';

import {
  CopyObjectCommand,
  CreateBucketCommand,
  DeleteObjectCommand,
  GetObjectCommand,
  HeadBucketCommand,
  HeadObjectCommand,
  PutBucketPolicyCommand,
  PutObjectCommand,
  S3Client,
} from '@aws-sdk/client-s3';
import { getSignedUrl } from '@aws-sdk/s3-request-presigner';
import { Client as FtpClient, FTPError } from 'basic-ftp';
import * as Minio from 'minio';
import SftpClient from 'ssh2-sftp-client';

const env = (name) => {
  const value = process.env[name];
  if (!value) throw new Error(`缺少环境变量 ${name}（由 run.sh 设置）`);
  return value;
};

const results = [];
let current = '';
const sha = (buf) => createHash('sha256').update(buf).digest('hex');
const BIG = randomBytes(5 * 1024 * 1024);
const PNG = Buffer.from('89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489', 'hex');
const SVG = Buffer.from('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>');
const UNICODE_NAME = '中 文#?&%+.png';
const tag = () => randomBytes(4).toString('hex');

function record(status, name, detail = '') {
  results.push({ candidate: current, status, name, detail });
  console.log(`${status === 'NOTE' ? 'NOTE' : `CHECK ${status}`} [${current}] ${name}${detail ? `：${detail}` : ''}`);
}

async function check(name, fn) {
  try {
    const detail = await fn();
    record('OK', name, typeof detail === 'string' ? detail : '');
  } catch (error) {
    record('FAIL', name, `${error?.name ?? ''} ${error?.code ?? ''} ${error?.message ?? error}`.trim());
  }
}

/** 只记录观察结果的检查：fn 返回的说明记为 NOTE，执行出错记为 FAIL。 */
async function note(name, fn) {
  try {
    record('NOTE', name, await fn());
  } catch (error) {
    record('FAIL', name, `${error?.name ?? ''} ${error?.code ?? ''} ${error?.message ?? error}`.trim());
  }
}

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

function assertBytes(actual, expected, what) {
  assert(actual !== null && actual !== undefined, `${what}：读不到`);
  assert(Buffer.compare(Buffer.from(actual), expected) === 0, `${what}：字节不一致（${actual.length} 对 ${expected.length}）`);
}

/** 期望 fn 失败，返回错误；成功则报错。 */
async function rejects(fn, what) {
  try {
    await fn();
  } catch (error) {
    return error;
  }
  throw new Error(`${what}：应失败却成功`);
}

function errorShape(error) {
  return `${error?.constructor?.name ?? ''} name=${error?.name ?? ''} code=${error?.code ?? ''} status=${error?.$metadata?.httpStatusCode ?? error?.statusCode ?? ''} message=${String(error?.message ?? error).slice(0, 160)}`;
}

async function timed(fn) {
  const start = performance.now();
  try {
    return { value: await fn(), ms: Math.round(performance.now() - start) };
  } catch (error) {
    return { error, ms: Math.round(performance.now() - start) };
  }
}

function docker(...args) {
  return execFileSync('docker', ['--context', env('SC_DOCKER_CONTEXT'), ...args], {
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'ignore'],
  });
}

/**
 * 本机静默服务器：接受 TCP 连接但不发任何数据（FTP 问候、SSH 版本串、HTTP 响应都没有），用来确定性地测各客户端的超时。
 * 本机网络对 TEST-NET 地址会有代理接受连接，黑洞地址测不到真实的连接超时。
 */
async function silentServer() {
  const sockets = new Set();
  const server = createServer((socket) => {
    sockets.add(socket);
    socket.on('error', () => {});
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  return {
    port: server.address().port,
    close() {
      for (const socket of sockets) socket.destroy();
      server.close();
    },
  };
}

/** fn 在 capMs 内没有结束时记为未返回（之后的结果丢弃）。 */
async function timedCapped(fn, capMs) {
  const start = performance.now();
  const promise = Promise.resolve().then(fn);
  promise.catch(() => {});
  let timer;
  const cap = new Promise((resolve) => {
    timer = setTimeout(() => resolve({ hung: true }), capMs);
  });
  const outcome = await Promise.race([
    promise.then(
      (value) => ({ value }),
      (error) => ({ error }),
    ),
    cap,
  ]);
  clearTimeout(timer);
  return { ...outcome, ms: Math.round(performance.now() - start) };
}

const describeTimed = (outcome) =>
  outcome.hung ? `${outcome.ms} ms 内未返回（没有超时）` : `${outcome.ms} ms，${outcome.error ? errorShape(outcome.error) : '成功'}`;

/**
 * 容器里的文件：存在时返回 sha256，确认不存在时返回 null。先确认父目录存在且可进入，再区分「是普通文件」「不存在」；父目录
 * 不可访问、同名项不是普通文件、docker 命令本身失败（容器不在、连不上守护进程）都抛错，不当作不存在。
 */
function containerSha(container, path) {
  const proof = docker(
    'exec',
    container,
    'sh',
    '-ec',
    'test -d "$2" && test -x "$2" || exit 3; if test -f "$1"; then sha256sum -- "$1"; elif test ! -e "$1"; then echo ABSENT; else exit 4; fi',
    'probe',
    path,
    path.slice(0, path.lastIndexOf('/')),
  ).trim();
  if (proof === 'ABSENT') return null;
  const digest = proof.split(' ')[0];
  assert(/^[0-9a-f]{64}$/.test(digest), `容器内核对的输出不是 sha256：${proof.slice(0, 120)}`);
  return digest;
}

async function streamToBuffer(stream) {
  const chunks = [];
  for await (const chunk of stream) chunks.push(chunk);
  return Buffer.concat(chunks);
}

async function anonymousGet(url) {
  const response = await fetch(url);
  return { status: response.status, headers: response.headers, body: Buffer.from(await response.arrayBuffer()) };
}

/** 覆盖时的备份：同一目录下的隐藏名，带本次随机串。 */
function backupPathOf(path) {
  const at = path.lastIndexOf('/');
  return `${path.slice(0, at + 1)}.${path.slice(at + 1)}.backup-${tag()}`;
}

/**
 * 先写对象再登记，登记失败时按写入前的状态补偿（nodejs/AGENTS.md 第 11 节「外置存储样板」）。store.stat 只返回 present、absent，其它情况
 * （连接、权限、父目录或桶不可访问）抛错，此时什么都不写。
 * - 新建（写入前 absent）：写入或登记失败时删除本次写入的对象；
 * - 覆盖（写入前 present）：先复制一份备份，再写新内容并登记；写入或登记失败时用备份恢复旧内容后删除备份，原登记不碰。
 *   恢复失败时备份保留（error.backupPath、error.restoreError），绝不删除；成功后删除备份，删不掉只在结果里报出。
 * 补偿失败不掩盖原错误（error.compensationError）；error.uploadMode 记录走的分支。探测与写入、恢复之间没有远端原子条件，
 * 只在没有他方同时写同一路径时成立（见 concurrencyNotes）。hooks.afterProbe 只供受控交错检查使用。
 */
async function uploadThenRegister(store, path, content, type, register, hooks = {}) {
  const state = await store.stat(path);
  assert(state === 'present' || state === 'absent', `stat 返回了意外的状态：${state}`);
  await hooks.afterProbe?.();
  if (state === 'absent') {
    try {
      await store.upload(path, content, type);
      await register('create');
    } catch (error) {
      error.uploadMode = 'create';
      try {
        await store.remove(path);
      } catch (compensation) {
        error.compensationError = compensation;
      }
      throw error;
    }
    return { mode: 'create' };
  }
  const backupPath = backupPathOf(path);
  await store.copy(path, backupPath);
  try {
    await store.upload(path, content, type);
    await register('overwrite');
  } catch (error) {
    error.uploadMode = 'overwrite';
    error.backupPath = backupPath;
    try {
      await store.copy(backupPath, path);
    } catch (restore) {
      error.restoreError = restore;
      throw error;
    }
    try {
      await store.remove(backupPath);
    } catch (compensation) {
      error.compensationError = compensation;
    }
    throw error;
  }
  try {
    await store.remove(backupPath);
  } catch (backupRemoveError) {
    return { mode: 'overwrite', backupPath, backupRemoveError };
  }
  return { mode: 'overwrite', backupPath };
}

/** 模拟的 infra_file 登记：路径 → 已登记的记录（编号与内容摘要）。fail 为真时抛出 failure，不写入。 */
function fakeRegistry() {
  const rows = new Map();
  let nextId = 1;
  return {
    rows,
    register(path, content, failure) {
      return async () => {
        if (failure) throw failure;
        const list = rows.get(path) ?? [];
        list.push({ id: nextId++, sha: sha(content) });
        rows.set(path, list);
      };
    },
    snapshot: (path) => JSON.stringify(rows.get(path) ?? []),
  };
}

/** 首次写入尚未创建的基础目录；由存储器创建目录，测试不提前上传。 */
async function firstUpload(store, exists) {
  await check('基础目录不存在时先探测，再首次上传并登记', async () => {
    const path = 'first.txt';
    const registry = fakeRegistry();
    const result = await uploadThenRegister(store, path, NEW_DOC, 'text/plain', registry.register(path, NEW_DOC));
    assert(result.mode === 'create', '首传应为新建');
    assert((await exists(path)) === sha(NEW_DOC), '文件内容不符');
    assert(registry.rows.get(path)?.length === 1, '登记数不符');
  });
}

/**
 * 各候选共用的读写、删除幂等与补偿检查。exists(path) 为独立核对（容器文件系统或匿名地址）；unreachable 见 registrationChecks。
 */
async function commonChecks(store, exists, readMissing, unreachable) {
  const dir = `sc/${tag()}`;
  await check('上传 5 MiB 后读回一致，独立核对一致', async () => {
    const path = `${dir}/big.bin`;
    await store.upload(path, BIG, 'application/octet-stream');
    assertBytes(await store.read(path), BIG, '客户端读回');
    assert((await exists(path)) === sha(BIG), '独立核对的 sha256 不一致或不存在');
  });
  await check('中文、空格与 #?&%+ 的对象名上传读回', async () => {
    const path = `${dir}/目录/${UNICODE_NAME}`;
    await store.upload(path, PNG, 'image/png');
    assertBytes(await store.read(path), PNG, '客户端读回');
    assert((await exists(path)) === sha(PNG), '独立核对的 sha256 不一致或不存在');
  });
  await check('同名覆盖后读到新内容', async () => {
    const path = `${dir}/same.png`;
    await store.upload(path, BIG.subarray(0, 1000), 'image/png');
    await store.upload(path, PNG, 'image/png');
    assertBytes(await store.read(path), PNG, '覆盖后读回');
  });
  await check('不存在的对象：读取的错误形态', async () => readMissing(`${dir}/none-${tag()}/a.png`));
  await check('删除后读不到、独立核对不在，再删不报错（幂等）', async () => {
    const path = `${dir}/del.png`;
    await store.upload(path, PNG, 'image/png');
    await store.remove(path);
    assert((await exists(path)) === null, '删除后独立核对仍存在');
    await store.remove(path);
    await store.remove(`${dir}/never-${tag()}/x.png`);
  });
  await registrationChecks(store, exists, `${dir}/reg`, unreachable);
}

/** 受控小文件：旧内容、新内容与并发检查里他方写入的内容。 */
const OLD_DOC = Buffer.from('previously registered object\n旧内容\n', 'utf8');
const NEW_DOC = Buffer.from('Yudao stored document\n中文资料\n', 'utf8');
const OTHER_DOC = Buffer.from('written by another uploader\n他方内容\n', 'utf8');

/**
 * 先写后登记的补偿：新建与覆盖分开，模拟的 infra_file 登记（fakeRegistry）代替数据库。exists 为独立核对（FTP、SFTP 先确认
 * 父目录可访问）；unreachable 是同一远端但凭据错误或连接已断开的存储器，用来确认探测失败时不写入。
 */
async function registrationChecks(store, exists, dir, unreachable) {
  const registerError = () => new Error('模拟 infra_file 登记失败');
  await check('新建：写入前不存在，登记失败后本次对象已删除，抛出登记的错误、没有登记', async () => {
    const registry = fakeRegistry();
    const path = `${dir}/新建 ${tag()}.txt`;
    assert((await store.stat(path)) === 'absent', '写入前应为 absent');
    const failure = registerError();
    let seen = null;
    const error = await rejects(
      () =>
        uploadThenRegister(store, path, NEW_DOC, 'text/plain', async (mode) => {
          seen = { mode, sha: await exists(path) };
          throw failure;
        }),
      '登记失败',
    );
    assert(error === failure && error.uploadMode === 'create', `抛出的不是登记的错误或分支不对：${errorShape(error)} ${error.uploadMode}`);
    assert(error.compensationError === undefined, `补偿删除失败：${errorShape(error.compensationError)}`);
    assert(seen?.mode === 'create' && seen.sha === sha(NEW_DOC), '登记时对象还不在（应先写对象再登记）');
    assert((await exists(path)) === null && registry.snapshot(path) === '[]', '补偿后对象仍在或留下登记');
    assert((await store.stat(path)) === 'absent', '客户端探测仍为 present');
  });
  await check('新建：登记成功时对象保留并登记一次', async () => {
    const registry = fakeRegistry();
    const path = `${dir}/kept ${tag()}.txt`;
    const result = await uploadThenRegister(store, path, NEW_DOC, 'text/plain', registry.register(path, NEW_DOC));
    assert(result.mode === 'create', `分支 ${result.mode}`);
    assert((await exists(path)) === sha(NEW_DOC), '登记成功后对象不在');
    assert(registry.rows.get(path)?.length === 1, `登记 ${registry.snapshot(path)}`);
  });
  await check('覆盖：已登记的同名对象，新内容登记失败后恢复旧内容，原登记不变，备份已清理', async () => {
    const registry = fakeRegistry();
    const path = `${dir}/同名 ${tag()}.txt`;
    await uploadThenRegister(store, path, OLD_DOC, 'text/plain', registry.register(path, OLD_DOC));
    const before = registry.snapshot(path);
    assert((await exists(path)) === sha(OLD_DOC) && registry.rows.get(path)?.length === 1, '原有对象或登记未确认');
    const failure = registerError();
    let seen = null;
    const error = await rejects(
      () =>
        uploadThenRegister(store, path, NEW_DOC, 'text/plain', async (mode) => {
          seen = { mode, sha: await exists(path) };
          throw failure;
        }),
      '同名登记失败',
    );
    assert(error === failure && error.uploadMode === 'overwrite', `抛出的不是登记的错误或分支不对：${errorShape(error)} ${error.uploadMode}`);
    assert(error.restoreError === undefined, `恢复失败：${errorShape(error.restoreError)}（备份 ${error.backupPath}）`);
    assert(error.compensationError === undefined, `删除备份失败：${errorShape(error.compensationError)}`);
    assert(seen?.mode === 'overwrite' && seen.sha === sha(NEW_DOC), '登记时应已是新内容（先写对象再登记，同 Java 的可见顺序）');
    assert((await exists(path)) === sha(OLD_DOC), '失败后独立核对不是旧内容');
    assertBytes(await store.read(path), OLD_DOC, '失败后客户端读回');
    assert(registry.snapshot(path) === before, `原登记被改动：${registry.snapshot(path)}`);
    assert((await exists(error.backupPath)) === null, `备份仍在：${error.backupPath}`);
    return `备份 ${error.backupPath.slice(dir.length + 1)} 已删除`;
  });
  await check('覆盖：登记成功后为新内容、追加一条登记，备份已清理', async () => {
    const registry = fakeRegistry();
    const path = `${dir}/覆盖成功 ${tag()}.txt`;
    await uploadThenRegister(store, path, OLD_DOC, 'text/plain', registry.register(path, OLD_DOC));
    const result = await uploadThenRegister(store, path, NEW_DOC, 'text/plain', registry.register(path, NEW_DOC));
    assert(result.mode === 'overwrite' && result.backupRemoveError === undefined, `分支 ${result.mode} ${errorShape(result.backupRemoveError)}`);
    assert((await exists(path)) === sha(NEW_DOC), '覆盖成功后不是新内容');
    assert((await exists(result.backupPath)) === null, `备份仍在：${result.backupPath}`);
    assert(registry.rows.get(path)?.length === 2, `登记 ${registry.snapshot(path)}`);
  });
  await check('探测失败（错误凭据或连接已断开）：抛出原错误，不写入、不登记、不当作不存在', async () => {
    const path = `${dir}/探测 ${tag()}.txt`;
    let registered = false;
    const error = await rejects(
      () =>
        uploadThenRegister(unreachable, path, NEW_DOC, 'text/plain', async () => {
          registered = true;
        }),
      '探测失败',
    );
    assert(!registered && error.uploadMode === undefined, `探测失败后仍进入了写入分支 ${error.uploadMode}`);
    assert((await exists(path)) === null, '探测失败后对象被写入');
    return errorShape(error);
  });
  await check('覆盖：登记失败且恢复失败时保留旧备份，原登记不变', async () => {
    const registry = fakeRegistry();
    const path = `${dir}/恢复失败 ${tag()}.txt`;
    await uploadThenRegister(store, path, OLD_DOC, 'text/plain', registry.register(path, OLD_DOC));
    const before = registry.snapshot(path);
    const failure = registerError();
    const restore = new Error('模拟恢复失败');
    const fault = {
      ...store,
      async copy(from, to) {
        if (to === path) throw restore;
        await store.copy(from, to);
      },
    };
    const error = await rejects(
      () => uploadThenRegister(fault, path, NEW_DOC, 'text/plain', registry.register(path, NEW_DOC, failure)),
      '登记与恢复均失败',
    );
    assert(error === failure && error.restoreError === restore, '未同时报告登记和恢复错误');
    assert(registry.snapshot(path) === before, '原登记被改动');
    assert((await exists(path)) === sha(NEW_DOC), '恢复失败后新内容应仍在原路径');
    assert((await exists(error.backupPath)) === sha(OLD_DOC), '旧内容的备份丢失');
  });
  await concurrencyNotes(store, exists, dir);
}

/**
 * 受控交错，只记录不断言（NOTE）：本进程顺序执行时上面的检查成立；他方（另一实例、前端预签名直传、其它系统）在探测之后、
 * 补偿之前写同一路径时，四种协议都没有被本样板使用的原子条件，结果如下。
 */
async function concurrencyNotes(store, exists, dir) {
  const describe = (digest) =>
    digest === null ? '对象不存在' : digest === sha(OTHER_DOC) ? '他方内容' : digest === sha(OLD_DOC) ? '旧内容' : digest === sha(NEW_DOC) ? '本次内容' : `其它 ${digest}`;
  await note('并发：探测为不存在之后他方写入同名对象，本次登记失败后的清理', async () => {
    const path = `${dir}/并发新建 ${tag()}.txt`;
    await rejects(
      () =>
        uploadThenRegister(
          store,
          path,
          NEW_DOC,
          'text/plain',
          async () => {
            throw new Error('模拟登记失败');
          },
          { afterProbe: () => store.upload(path, OTHER_DOC, 'text/plain') },
        ),
      '并发新建',
    );
    return `结束时${describe(await exists(path))}`;
  });
  await note('并发：覆盖的登记期间他方再次覆盖，本次登记失败后的恢复', async () => {
    const path = `${dir}/并发覆盖 ${tag()}.txt`;
    await store.upload(path, OLD_DOC, 'text/plain');
    await rejects(
      () =>
        uploadThenRegister(store, path, NEW_DOC, 'text/plain', async () => {
          await store.upload(path, OTHER_DOC, 'text/plain');
          throw new Error('模拟登记失败');
        }),
      '并发覆盖',
    );
    return `结束时${describe(await exists(path))}`;
  });
}

// ---------------------------------------------------------------- S3

const S3_ENDPOINT = () => env('SC_S3_ENDPOINT');
const s3Credentials = () => ({ accessKeyId: env('SC_S3_ACCESS_KEY'), secretAccessKey: env('SC_S3_SECRET_KEY') });
const publicPolicy = (bucket) =>
  JSON.stringify({
    Version: '2012-10-17',
    Statement: [{ Effect: 'Allow', Principal: { AWS: ['*'] }, Action: ['s3:GetObject'], Resource: [`arn:aws:s3:::${bucket}/*`] }],
  });
/** 路径风格的直链（Java buildDomain：endpoint 带协议时为 endpoint/bucket），对象名按段编码。 */
const directUrl = (endpoint, bucket, key) => `${endpoint}/${bucket}/${key.split('/').map(encodeURIComponent).join('/')}`;

function awsClient(overrides = {}) {
  const client = new S3Client({
    region: 'us-east-1',
    endpoint: S3_ENDPOINT(),
    forcePathStyle: true,
    credentials: s3Credentials(),
    requestChecksumCalculation: 'WHEN_REQUIRED',
    responseChecksumValidation: 'WHEN_REQUIRED',
    ...overrides,
  });
  const sent = [];
  client.middlewareStack.add(
    (next) => async (args) => {
      sent.push({ ...args.request.headers });
      return next(args);
    },
    { step: 'finalizeRequest', priority: 'low', name: 'scCaptureHeaders' },
  );
  return { client, sent };
}

function awsStore(client, bucket) {
  return {
    async upload(path, content, type) {
      await client.send(
        new PutObjectCommand({
          Bucket: bucket,
          Key: path,
          Body: content,
          ContentType: type,
          ContentLength: content.length,
          ContentDisposition: type === 'image/svg+xml' ? 'attachment' : undefined,
        }),
      );
    },
    async read(path) {
      const response = await client.send(new GetObjectCommand({ Bucket: bucket, Key: path }));
      return Buffer.from(await response.Body.transformToByteArray());
    },
    async remove(path) {
      await client.send(new DeleteObjectCommand({ Bucket: bucket, Key: path }));
    },
    /** 先 HeadBucket 确认桶可访问（桶不存在的 HEAD 同样是 404），再 HeadObject：只有 404 算不存在。 */
    async stat(path) {
      await client.send(new HeadBucketCommand({ Bucket: bucket }));
      try {
        await client.send(new HeadObjectCommand({ Bucket: bucket, Key: path }));
        return 'present';
      } catch (error) {
        if (error?.$metadata?.httpStatusCode === 404) return 'absent';
        throw error;
      }
    },
    /** 服务端复制（元数据随源对象）。 */
    async copy(from, to) {
      await client.send(new CopyObjectCommand({ Bucket: bucket, Key: to, CopySource: s3CopySource(bucket, from) }));
    },
  };
}

/** x-amz-copy-source：桶名/对象名，对象名按段 URL 编码。 */
const s3CopySource = (bucket, key) => `${bucket}/${key.split('/').map(encodeURIComponent).join('/')}`;

async function s3Exists(signer, path) {
  const url = await signer(path);
  const response = await anonymousGet(url);
  if (response.status === 404) return null;
  assert(response.status === 200, `预签名读取 ${response.status}：${response.body.toString().slice(0, 200)}`);
  return sha(response.body);
}

async function probeAwsSdk() {
  current = '@aws-sdk/client-s3';
  const { client, sent } = awsClient();
  const priv = `sc-aws-priv-${tag()}`;
  const pub = `sc-aws-pub-${tag()}`;
  await client.send(new CreateBucketCommand({ Bucket: priv }));
  await client.send(new CreateBucketCommand({ Bucket: pub }));
  await client.send(new PutBucketPolicyCommand({ Bucket: pub, Policy: publicPolicy(pub) }));
  const store = awsStore(client, priv);
  const signGet = (key, extra = {}) =>
    getSignedUrl(client, new GetObjectCommand({ Bucket: priv, Key: key, ...extra }), { expiresIn: 86400 });

  await commonChecks(
    store,
    (path) => s3Exists(signGet, path),
    async (path) => {
      const error = await rejects(() => store.read(path), '读取不存在的对象');
      assert(error.name === 'NoSuchKey' && error.$metadata?.httpStatusCode === 404, errorShape(error));
      return `${errorShape(error)}（Java S3FileClient 不捕获 NoSuchKeyException，按系统异常）`;
    },
    awsStore(awsClient({ credentials: { ...s3Credentials(), secretAccessKey: `wrong-${tag()}` }, maxAttempts: 1 }).client, priv),
  );

  await note('条件写 If-None-Match: * 对已有对象（远端原子新建的可用性，本 MinIO 版本）', async () => {
    const path = `sc/${tag()}/cond.txt`;
    await store.upload(path, OLD_DOC, 'text/plain');
    const put = await timed(() =>
      client.send(new PutObjectCommand({ Bucket: priv, Key: path, Body: NEW_DOC, ContentLength: NEW_DOC.length, IfNoneMatch: '*' })),
    );
    const after = await s3Exists(signGet, path);
    const left = after === sha(OLD_DOC) ? '旧内容' : after === sha(NEW_DOC) ? '新内容' : String(after);
    return `${put.error ? errorShape(put.error) : '写入成功'}；结束时为${left}`;
  });
  await check('上传请求带 Content-Length、无分块编码与 aws-chunked（WHEN_REQUIRED）', async () => {
    sent.length = 0;
    await store.upload(`sc/${tag()}/len.png`, PNG, 'image/png');
    const headers = sent.find((h) => 'content-length' in h || 'Content-Length' in h) ?? sent[0];
    const lower = Object.fromEntries(Object.entries(headers).map(([k, v]) => [k.toLowerCase(), v]));
    assert(String(lower['content-length']) === String(PNG.length), `content-length=${lower['content-length']}`);
    assert(!('transfer-encoding' in lower), `transfer-encoding=${lower['transfer-encoding']}`);
    assert(!String(lower['content-encoding'] ?? '').includes('aws-chunked'), `content-encoding=${lower['content-encoding']}`);
    const checksum = Object.keys(lower).filter((k) => k.startsWith('x-amz-checksum') || k === 'x-amz-sdk-checksum-algorithm');
    return `校验和头：${checksum.join(',') || '无'}`;
  });
  await check('默认校验和配置（WHEN_SUPPORTED）对 MinIO 2024-05-28 的上传与读回', async () => {
    const { client: dflt, sent: dsent } = awsClient({ requestChecksumCalculation: undefined, responseChecksumValidation: undefined });
    const path = `sc/${tag()}/default-checksum.png`;
    await awsStore(dflt, priv).upload(path, PNG, 'image/png');
    assertBytes(await awsStore(dflt, priv).read(path), PNG, '读回');
    const lower = Object.fromEntries(Object.entries(dsent[0]).map(([k, v]) => [k.toLowerCase(), v]));
    const checksum = Object.keys(lower).filter((k) => k.startsWith('x-amz-checksum') || k === 'x-amz-sdk-checksum-algorithm');
    return `本替身接受；默认附加 ${checksum.join(',') || '无'}（其它 S3 兼容服务未验证，正式实现设 WHEN_REQUIRED 更接近 Java）`;
  });
  await check('SVG 上传带 Content-Disposition: attachment，读取时原样返回', async () => {
    const path = `sc/${tag()}/v.svg`;
    await store.upload(path, SVG, 'image/svg+xml');
    const head = await client.send(new HeadObjectCommand({ Bucket: priv, Key: path }));
    assert(head.ContentDisposition === 'attachment' && head.ContentType === 'image/svg+xml', `${head.ContentDisposition} ${head.ContentType}`);
  });
  await check('私有桶：直链匿名 403，预签名 GET 匿名 200 且可带 response-content-disposition', async () => {
    const path = `sc/${tag()}/私有 a.svg`;
    await store.upload(path, SVG, 'image/svg+xml');
    const direct = await anonymousGet(directUrl(S3_ENDPOINT(), priv, path));
    assert(direct.status === 403, `直链 ${direct.status}`);
    const signed = await anonymousGet(await signGet(path, { ResponseContentDisposition: 'attachment' }));
    assert(signed.status === 200, `预签名 ${signed.status}`);
    assertBytes(signed.body, SVG, '预签名读回');
    assert(signed.headers.get('content-disposition') === 'attachment', `content-disposition=${signed.headers.get('content-disposition')}`);
  });
  await check('预签名 PUT：匿名 PUT 后客户端读回一致（WHEN_REQUIRED）', async () => {
    const path = `sc/${tag()}/direct 直传.png`;
    const url = await getSignedUrl(client, new PutObjectCommand({ Bucket: priv, Key: path }), { expiresIn: 86400 });
    const response = await fetch(url, { method: 'PUT', body: PNG });
    assert(response.status === 200, `PUT ${response.status} ${await response.text()}`);
    assertBytes(await store.read(path), PNG, '读回');
    return new URL(url).searchParams.has('x-amz-checksum-crc32') ? '地址带 x-amz-checksum-crc32' : '地址不带校验和参数';
  });
  await check('默认校验和配置的预签名 PUT 地址', async () => {
    const { client: dflt } = awsClient({ requestChecksumCalculation: undefined, responseChecksumValidation: undefined });
    const path = `sc/${tag()}/direct-default.png`;
    const url = await getSignedUrl(dflt, new PutObjectCommand({ Bucket: priv, Key: path }), { expiresIn: 86400 });
    const params = [...new URL(url).searchParams.keys()].filter((k) => k.toLowerCase().includes('checksum'));
    const response = await fetch(url, { method: 'PUT', body: PNG });
    return `参数 ${params.join(',') || '无'}；匿名 PUT 任意内容 ${response.status}`;
  });
  await check('公开桶：上传后直链匿名可读', async () => {
    const path = `sc/${tag()}/公开 #1.png`;
    await awsStore(client, pub).upload(path, PNG, 'image/png');
    const response = await anonymousGet(directUrl(S3_ENDPOINT(), pub, path));
    assert(response.status === 200, `直链 ${response.status}`);
    assertBytes(response.body, PNG, '直链读回');
  });
  await check('虚拟主机风格（endpoint http://localhost:端口，MINIO_DOMAIN=localhost）上传读回', async () => {
    const { client: vhost } = awsClient({ endpoint: env('SC_S3_VHOST_ENDPOINT'), forcePathStyle: false });
    const path = `sc/${tag()}/vhost.png`;
    await awsStore(vhost, priv).upload(path, PNG, 'image/png');
    assertBytes(await awsStore(vhost, priv).read(path), PNG, '读回');
    const url = await getSignedUrl(vhost, new GetObjectCommand({ Bucket: priv, Key: path }), { expiresIn: 60 });
    assert(new URL(url).hostname === `${priv}.localhost`, url);
    const response = await anonymousGet(url);
    assert(response.status === 200, `预签名 ${response.status}`);
  });
  await check('错误密钥、桶不存在的上传报错形态', async () => {
    const { client: wrong } = awsClient({ credentials: { ...s3Credentials(), secretAccessKey: `wrong-${tag()}` } });
    const e1 = await rejects(() => awsStore(wrong, priv).upload(`sc/${tag()}.png`, PNG, 'image/png'), '错误密钥');
    const e2 = await rejects(() => awsStore(client, `sc-none-${tag()}`).upload('a.png', PNG, 'image/png'), '桶不存在');
    assert(e1.name === 'SignatureDoesNotMatch' && e2.name === 'NoSuchBucket', `${errorShape(e1)} / ${errorShape(e2)}`);
    return `${e1.name} ${e1.$metadata.httpStatusCode} / ${e2.name} ${e2.$metadata.httpStatusCode}`;
  });
  await check('不可达 endpoint 的失败用时（127.0.0.1:1）', async () => {
    const { client: down } = awsClient({ endpoint: 'http://127.0.0.1:1', maxAttempts: 1 });
    const { error, ms } = await timed(() => awsStore(down, priv).upload('a.png', PNG, 'image/png'));
    assert(error, '应失败');
    return `${ms} ms，${errorShape(error)}`;
  });
  await check('静默服务器：默认配置、只设 requestTimeout、再加 throwOnRequestTimeout', async () => {
    const silent = await silentServer();
    try {
      const endpoint = `http://127.0.0.1:${silent.port}`;
      const upload = (requestHandler) => {
        const { client: c } = awsClient({ endpoint, maxAttempts: 1, ...(requestHandler ? { requestHandler } : {}) });
        return timedCapped(() => awsStore(c, priv).upload('a.png', PNG, 'image/png'), 15_000);
      };
      const d = await upload(undefined);
      const w = await upload({ connectionTimeout: 3000, requestTimeout: 10_000 });
      const b = await upload({ connectionTimeout: 3000, requestTimeout: 10_000, throwOnRequestTimeout: true });
      assert(b.error && b.ms < 12_000, `加 throwOnRequestTimeout 仍 ${describeTimed(b)}`);
      return `默认：${describeTimed(d)}；只设 requestTimeout：${describeTimed(w)}（只打印 WARN）；加 throwOnRequestTimeout：${describeTimed(b)}`;
    } finally {
      silent.close();
    }
  });
  await check('同一客户端并发 8 个上传', async () => {
    const dir = `sc/${tag()}`;
    await Promise.all([...Array(8).keys()].map((i) => store.upload(`${dir}/${i}.bin`, BIG.subarray(0, 100_000 + i), 'application/octet-stream')));
    for (let i = 0; i < 8; i++) assertBytes(await store.read(`${dir}/${i}.bin`), BIG.subarray(0, 100_000 + i), `第 ${i} 个`);
  });
}

function minioClient(overrides = {}) {
  const endpoint = new URL(S3_ENDPOINT());
  return new Minio.Client({
    endPoint: endpoint.hostname,
    port: Number(endpoint.port),
    useSSL: endpoint.protocol === 'https:',
    accessKey: env('SC_S3_ACCESS_KEY'),
    secretKey: env('SC_S3_SECRET_KEY'),
    pathStyle: true,
    region: 'us-east-1',
    ...overrides,
  });
}

function minioStore(client, bucket) {
  return {
    async upload(path, content, type) {
      const meta = { 'Content-Type': type };
      if (type === 'image/svg+xml') meta['Content-Disposition'] = 'attachment';
      await client.putObject(bucket, path, content, content.length, meta);
    },
    async read(path) {
      return streamToBuffer(await client.getObject(bucket, path));
    },
    async remove(path) {
      await client.removeObject(bucket, path);
    },
    /** 先确认桶存在（bucketExists 对 404 返回 false），再 statObject：只有 NotFound（HEAD 404）算不存在。 */
    async stat(path) {
      assert(await client.bucketExists(bucket), `桶不存在：${bucket}`);
      try {
        await client.statObject(bucket, path);
        return 'present';
      } catch (error) {
        if (error?.code === 'NotFound') return 'absent';
        throw error;
      }
    },
    /** 服务端复制（copyObject 的三参数写法，源为 /桶/对象，由 minio 按 URI 转义）。 */
    async copy(from, to) {
      await client.copyObject(bucket, to, `/${bucket}/${from}`);
    },
  };
}

async function probeMinio() {
  current = 'minio';
  const client = minioClient();
  const priv = `sc-minio-priv-${tag()}`;
  const pub = `sc-minio-pub-${tag()}`;
  await client.makeBucket(priv, 'us-east-1');
  await client.makeBucket(pub, 'us-east-1');
  await client.setBucketPolicy(pub, publicPolicy(pub));
  const store = minioStore(client, priv);
  const signGet = (key) => client.presignedGetObject(priv, key, 86400);

  await commonChecks(
    store,
    (path) => s3Exists(signGet, path),
    async (path) => {
      const error = await rejects(() => store.read(path), '读取不存在的对象');
      assert(error.code === 'NoSuchKey', errorShape(error));
      return `${errorShape(error)}（Java 按系统异常）`;
    },
    minioStore(minioClient({ secretKey: `wrong-${tag()}` }), priv),
  );

  await check('上传请求带 Content-Length、无分块编码（traceOn 抓请求头）', async () => {
    const trace = new PassThrough();
    const chunks = [];
    trace.on('data', (chunk) => chunks.push(chunk));
    client.traceOn(trace);
    try {
      await store.upload(`sc/${tag()}/len.png`, PNG, 'image/png');
    } finally {
      client.traceOff();
    }
    const text = Buffer.concat(chunks).toString();
    const put = text.split('REQUEST: PUT').at(-1).split('RESPONSE:')[0].toLowerCase();
    assert(put.includes(`content-length: ${PNG.length}`), `请求头：${put.slice(0, 400)}`);
    assert(!put.includes('transfer-encoding') && !put.includes('aws-chunked'), `请求头：${put.slice(0, 400)}`);
  });
  await check('SVG 上传带 Content-Disposition: attachment', async () => {
    const path = `sc/${tag()}/v.svg`;
    await store.upload(path, SVG, 'image/svg+xml');
    const stat = await client.statObject(priv, path);
    assert(stat.metaData['content-disposition'] === 'attachment', JSON.stringify(stat.metaData));
  });
  await check('私有桶：直链匿名 403，预签名 GET 匿名 200 且可带 response-content-disposition', async () => {
    const path = `sc/${tag()}/私有 a.svg`;
    await store.upload(path, SVG, 'image/svg+xml');
    const direct = await anonymousGet(directUrl(S3_ENDPOINT(), priv, path));
    assert(direct.status === 403, `直链 ${direct.status}`);
    const url = await client.presignedGetObject(priv, path, 86400, { 'response-content-disposition': 'attachment' });
    const signed = await anonymousGet(url);
    assert(signed.status === 200, `预签名 ${signed.status}`);
    assertBytes(signed.body, SVG, '预签名读回');
    assert(signed.headers.get('content-disposition') === 'attachment', `content-disposition=${signed.headers.get('content-disposition')}`);
  });
  await check('预签名 PUT：匿名 PUT 后读回一致', async () => {
    const path = `sc/${tag()}/direct 直传.png`;
    const url = await client.presignedPutObject(priv, path, 86400);
    const response = await fetch(url, { method: 'PUT', body: PNG });
    assert(response.status === 200, `PUT ${response.status} ${await response.text()}`);
    assertBytes(await store.read(path), PNG, '读回');
  });
  await check('公开桶：上传后直链匿名可读', async () => {
    const path = `sc/${tag()}/公开 #1.png`;
    await minioStore(client, pub).upload(path, PNG, 'image/png');
    const response = await anonymousGet(directUrl(S3_ENDPOINT(), pub, path));
    assert(response.status === 200, `直链 ${response.status}`);
    assertBytes(response.body, PNG, '直链读回');
  });
  await check('虚拟主机风格（endPoint localhost，pathStyle false）上传读回', async () => {
    const vhost = minioClient({ endPoint: new URL(env('SC_S3_VHOST_ENDPOINT')).hostname, pathStyle: false });
    const path = `sc/${tag()}/vhost.png`;
    await minioStore(vhost, priv).upload(path, PNG, 'image/png');
    assertBytes(await minioStore(vhost, priv).read(path), PNG, '读回');
    const url = await vhost.presignedGetObject(priv, path, 60);
    return `预签名主机 ${new URL(url).host}（${new URL(url).hostname === `${priv}.localhost` ? '虚拟主机风格' : '仍是路径风格'}）`;
  });
  await check('错误密钥、桶不存在的上传报错形态', async () => {
    const wrong = minioClient({ secretKey: `wrong-${tag()}` });
    const e1 = await rejects(() => minioStore(wrong, priv).upload(`sc/${tag()}.png`, PNG, 'image/png'), '错误密钥');
    const e2 = await rejects(() => minioStore(client, `sc-none-${tag()}`).upload('a.png', PNG, 'image/png'), '桶不存在');
    assert(e1.code === 'SignatureDoesNotMatch' && e2.code === 'NoSuchBucket', `${errorShape(e1)} / ${errorShape(e2)}`);
    return `${e1.code} / ${e2.code}`;
  });
  await check('不可达 endpoint 的失败用时（127.0.0.1:1）', async () => {
    const down = minioClient({ port: 1 });
    const { error, ms } = await timed(() => minioStore(down, priv).upload('a.png', PNG, 'image/png'));
    assert(error, '应失败');
    return `${ms} ms，${errorShape(error)}`;
  });
  await check('静默服务器：默认配置无超时，自定义 transport 在请求上 setTimeout 后销毁', async () => {
    const silent = await silentServer();
    try {
      const dflt = minioClient({ port: silent.port });
      const d = await timedCapped(() => minioStore(dflt, priv).upload('a.png', PNG, 'image/png'), 15_000);
      // setRequestOptions 只取 agent、TLS 等属性（client.mjs requestOptionProperties），timeout 被丢弃；请求也不接受 AbortSignal
      const transport = {
        request(options, callback) {
          const request = httpRequest(options, callback);
          request.setTimeout(10_000, () => request.destroy(new Error('请求超时（自定义 transport）')));
          return request;
        },
      };
      const bounded = minioClient({ port: silent.port, transport });
      const b = await timedCapped(() => minioStore(bounded, priv).upload('a.png', PNG, 'image/png'), 15_000);
      assert(b.error && b.ms < 12_000, `自定义 transport 仍 ${describeTimed(b)}`);
      return `默认：${describeTimed(d)}；自定义 transport：${describeTimed(b)}（只覆盖套接字空闲，不是整个请求的期限）`;
    } finally {
      silent.close();
    }
  });
  await check('同一客户端并发 8 个上传', async () => {
    const dir = `sc/${tag()}`;
    await Promise.all([...Array(8).keys()].map((i) => store.upload(`${dir}/${i}.bin`, BIG.subarray(0, 100_000 + i), 'application/octet-stream')));
    for (let i = 0; i < 8; i++) assertBytes(await store.read(`${dir}/${i}.bin`), BIG.subarray(0, 100_000 + i), `第 ${i} 个`);
  });
  record('NOTE', '配置映射', 'minio 要求 endPoint 主机名、port、useSSL 分开，Java 的 endpoint（可带协议或不带、不带时按 https）需自行拆分；@aws-sdk 直接收 URL');
}

// ---------------------------------------------------------------- FTP

const FTP_TIMEOUT = 10_000;

function ftpAccess() {
  return { host: env('SC_FTP_HOST'), port: Number(env('SC_FTP_PORT')), user: env('SC_FTP_USER'), password: env('SC_FTP_PASSWORD') };
}

async function ftpConnect(overrides = {}) {
  const client = new FtpClient(FTP_TIMEOUT);
  try {
    await client.access({ ...ftpAccess(), secure: false, ...overrides });
  } catch (error) {
    client.close();
    throw error;
  }
  return client;
}

const isFtp550 = (error) => error instanceof FTPError && error.code === 550;

/**
 * basic-ftp 存储器：每次操作一个新连接（同一个 Client 不能并发，见并发检查），文件路径 = basePath + '/' + path（同 Java
 * getFilePath；相对路径按登录目录解析）。读取不存在返回 null（Java 550 → 404），删除不存在不报错（hutool delFile 返回 false）。
 * stat 不靠 550 判断（目录不存在、无权限、不是文件都是 550）：从根目录或登录目录逐级 LIST，只有在可进入的目录里列不到下一段才算
 * 不存在；copy 经客户端下载再上传。access 覆盖登录参数（错误凭据的存储器）。
 */
function ftpStore(basePath, access = {}) {
  const withClient = async (fn) => {
    const client = await ftpConnect(access);
    try {
      return await fn(client);
    } finally {
      client.close();
    }
  };
  const split = (path) => {
    const full = `${basePath}/${path}`;
    const at = full.lastIndexOf('/');
    return { full, dir: full.slice(0, at), name: full.slice(at + 1) };
  };
  const upload = (path, content) =>
    withClient(async (client) => {
      const { dir, name } = split(path);
      await client.ensureDir(dir);
      await client.uploadFrom(Readable.from(content), name);
    });
  const read = (path) =>
    withClient(async (client) => {
      const chunks = [];
      const sink = new Writable({
        write(chunk, _encoding, callback) {
          chunks.push(chunk);
          callback();
        },
      });
      try {
        await client.downloadTo(sink, split(path).full);
      } catch (error) {
        if (isFtp550(error)) return null;
        throw error;
      }
      return Buffer.concat(chunks);
    });
  return {
    upload,
    stat: (path) =>
      withClient(async (client) => {
        const segments = split(path).full.split('/').filter(Boolean);
        const name = segments.pop();
        if (basePath.startsWith('/')) await client.cd('/');
        for (const segment of segments) {
          const entry = (await client.list()).find((item) => item.name === segment);
          if (!entry) return 'absent';
          assert(entry.isDirectory, `路径中的 ${segment} 不是目录`);
          await client.cd(segment);
        }
        const entry = (await client.list()).find((item) => item.name === name);
        if (!entry) return 'absent';
        assert(entry.isFile, `${name} 不是普通文件`);
        return 'present';
      }),
    async copy(from, to) {
      const content = await read(from);
      assert(content !== null, `复制源不存在：${from}`);
      await upload(to, content);
    },
    read,
    remove: (path) =>
      withClient(async (client) => {
        try {
          await client.remove(split(path).full);
        } catch (error) {
          if (!isFtp550(error)) throw error;
        }
      }),
  };
}

async function probeFtp() {
  current = 'basic-ftp';
  const container = env('SC_FTP_CONTAINER');
  const login = await ftpConnect();
  const home = await login.pwd();
  const features = [...(await login.features()).keys()].join(',');
  login.close();
  record('NOTE', '登录目录与 FEAT', `pwd=${home}；FEAT=${features}`);

  for (const [label, basePath] of [
    ['绝对基础路径', env('SC_FTP_BASE_PATH')],
    ['相对基础路径（按登录目录）', env('SC_FTP_RELATIVE_BASE_PATH')],
  ]) {
    current = `basic-ftp ${label}`;
    const absolute = basePath.startsWith('/') ? basePath : `${home.replace(/\/$/, '')}/${basePath}`;
    const store = ftpStore(basePath);
    await firstUpload(store, (path) => containerSha(container, `${absolute}/${path}`));
    await commonChecks(
      store,
      async (path) => containerSha(container, `${absolute}/${path}`),
      async (path) => {
        assert((await store.read(path)) === null, '目录不存在应按 550 读成 null');
        const dir = `sc/${tag()}`;
        await store.upload(`${dir}/x.png`, PNG);
        assert((await store.read(`${dir}/none.png`)) === null, '文件不存在应按 550 读成 null');
        return '目录、文件不存在都是 550，读成 null（Java FtpFileClient#getStream 返回 null → 404）';
      },
      ftpStore(basePath, { password: `wrong-${tag()}` }),
    );
  }
  current = 'basic-ftp';
  await check('原始错误：读取不存在为 FTPError 550，删除不存在为 FTPError 550', async () => {
    const client = await ftpConnect();
    try {
      const sink = new Writable({ write: (_c, _e, cb) => cb() });
      const e1 = await rejects(() => client.downloadTo(sink, `/ftp/ftpuser/none-${tag()}.png`), '读取');
      const e2 = await rejects(() => client.remove(`/ftp/ftpuser/none-${tag()}.png`), '删除');
      assert(isFtp550(e1) && isFtp550(e2), `${errorShape(e1)} / ${errorShape(e2)}`);
      return `${e1.message.trim()} / ${e2.message.trim()}`;
    } finally {
      client.close();
    }
  });
  await check('同一 Client 并发两个操作', async () => {
    const client = await ftpConnect();
    try {
      const dir = `${env('SC_FTP_BASE_PATH')}/conc-${tag()}`;
      await client.ensureDir(dir);
      const outcomes = await Promise.allSettled([
        client.uploadFrom(Readable.from(PNG), 'a.png'),
        client.uploadFrom(Readable.from(PNG), 'b.png'),
      ]);
      assert(outcomes.some((o) => o.status === 'rejected'), '两个都成功：同一 Client 可以并发');
      const shape = outcomes.map((o, i) => `${i + 1}:${o.status === 'fulfilled' ? '成功' : String(o.reason?.message).slice(0, 100)}`);
      return `不支持并发（${shape.join('；')}），实现需每次操作一个连接或按连接排队`;
    } finally {
      client.close();
    }
  });
  await check('每操作一个连接时并发 4 个上传（替身被动端口 5 个以内）', async () => {
    const store = ftpStore(env('SC_FTP_BASE_PATH'));
    const dir = `sc/${tag()}`;
    await Promise.all([...Array(4).keys()].map((i) => store.upload(`${dir}/${i}.bin`, BIG.subarray(0, 100_000 + i))));
    for (let i = 0; i < 4; i++) assertBytes(await store.read(`${dir}/${i}.bin`), BIG.subarray(0, 100_000 + i), `第 ${i} 个`);
  });
  {
    // 超过替身的被动端口数（5 个）：只记录结果，不断言
    const store = ftpStore(env('SC_FTP_BASE_PATH'));
    const dir = `sc/${tag()}`;
    const outcomes = await Promise.allSettled(
      [...Array(8).keys()].map((i) => store.upload(`${dir}/${i}.bin`, BIG.subarray(0, 100_000 + i))),
    );
    const failed = outcomes.filter((o) => o.status === 'rejected');
    record('NOTE', '每操作一个连接时并发 8 个上传（超过替身被动端口 5 个）', `${8 - failed.length} 成功、${failed.length} 失败${
      failed.length ? `：${String(failed[0].reason?.message).slice(0, 160)}` : ''}`);
  }
  await check('中文文件名在服务器上的字节为 UTF-8', async () => {
    const store = ftpStore(env('SC_FTP_BASE_PATH'));
    const dir = `sc/${tag()}`;
    await store.upload(`${dir}/${UNICODE_NAME}`, PNG);
    const listing = docker('exec', container, 'ls', `${env('SC_FTP_BASE_PATH')}/${dir}`).trim();
    assert(listing === UNICODE_NAME, `容器内文件名：${JSON.stringify(listing)}`);
  });
  await check('错误密码、不可达端口的失败形态与用时', async () => {
    const wrong = await timed(() => ftpConnect({ password: `wrong-${tag()}` }));
    const refused = await timed(() => ftpConnect({ port: 1 }));
    assert(wrong.error instanceof FTPError && wrong.error.code === 530, errorShape(wrong.error));
    assert(refused.error?.code === 'ECONNREFUSED', errorShape(refused.error));
    return `530 ${wrong.ms} ms / ECONNREFUSED ${refused.ms} ms`;
  });
  await check('静默服务器（接受连接不发问候）：Client(10000) 的超时', async () => {
    const silent = await silentServer();
    try {
      const outcome = await timedCapped(() => ftpConnect({ host: '127.0.0.1', port: silent.port }), 15_000);
      assert(outcome.error && outcome.ms >= 9_000 && outcome.ms < 12_000, describeTimed(outcome));
      return `${describeTimed(outcome)}（Client(timeout) 一个值同时管连接与读写；Java 连接 3 秒、读写 10 秒分开）`;
    } finally {
      silent.close();
    }
  });
  record('NOTE', '传输模式', 'basic-ftp 只支持被动模式（PASV/EPSV），Java 配置 mode=Active 无法照做，只能按系统异常（同 Go）');
}

// ---------------------------------------------------------------- SFTP

function sftpOptions(overrides = {}) {
  return {
    host: env('SC_SFTP_HOST'),
    port: Number(env('SC_SFTP_PORT')),
    username: env('SC_SFTP_USER'),
    password: env('SC_SFTP_PASSWORD'),
    readyTimeout: 3000,
    ...overrides,
  };
}

async function sftpConnect(overrides = {}) {
  const client = new SftpClient();
  await client.connect(sftpOptions(overrides));
  return client;
}

const isSftpNoSuchFile = (error) => error?.code === 2 || error?.code === 'ENOENT';

/**
 * ssh2-sftp-client 存储器：共用一个连接（检查 SFTP 通道上的并发），路径同 Java getFilePath。stat 从根目录或登录目录逐级确认是
 * 目录，只有在确认存在的目录下 stat 报 NO_SUCH_FILE（2）才算不存在，其它错误（权限、连接已断开）抛出；copy 经客户端读回再写。
 */
function sftpStore(client, basePath) {
  const full = (path) => `${basePath}/${path}`;
  const statOrNull = async (target) => {
    try {
      return await client.stat(target);
    } catch (error) {
      if (isSftpNoSuchFile(error)) return null;
      throw error;
    }
  };
  const store = {
    async upload(path, content) {
      const target = full(path);
      await client.mkdir(target.slice(0, target.lastIndexOf('/')), true);
      await client.put(content, target);
    },
    async stat(path) {
      const segments = full(path).split('/').filter(Boolean);
      const name = segments.pop();
      let current = basePath.startsWith('/') ? '' : '.';
      for (const segment of segments) {
        const info = await statOrNull(`${current}/${segment}`);
        if (info === null) return 'absent';
        assert(info.isDirectory, `路径中的 ${segment} 不是目录`);
        current = `${current}/${segment}`;
      }
      const info = await statOrNull(`${current}/${name}`);
      if (info === null) return 'absent';
      assert(info.isFile, `${name} 不是普通文件`);
      return 'present';
    },
    async copy(from, to) {
      await store.upload(to, await client.get(full(from)));
    },
    read: (path) => client.get(full(path)),
    remove: (path) => client.delete(full(path), true),
  };
  return store;
}

async function probeSftp() {
  current = 'ssh2-sftp-client';
  const container = env('SC_SFTP_CONTAINER');
  const root = env('SC_SFTP_CONTAINER_ROOT');
  const basePath = env('SC_SFTP_BASE_PATH');
  const client = await sftpConnect();
  const closed = await sftpConnect();
  await closed.end();
  try {
    const store = sftpStore(client, basePath);
    const fresh = `${basePath}/sc-${tag()}`;
    await firstUpload(sftpStore(client, fresh), (path) => containerSha(container, `${root}${fresh}/${path}`));
    await commonChecks(
      store,
      async (path) => containerSha(container, `${root}${basePath}/${path}`),
      async (path) => {
        const error = await rejects(() => store.read(path), '读取不存在的文件');
        assert(isSftpNoSuchFile(error), errorShape(error));
        return `${errorShape(error)}（Java SftpFileClient 抛 JschRuntimeException，按系统异常）`;
      },
      sftpStore(closed, basePath),
    );
    await check('删除不存在的文件：notFoundOK=false 时报错（Java rm 抛异常），true 时不报错', async () => {
      const error = await rejects(() => client.delete(`${basePath}/none-${tag()}.png`), '删除不存在');
      await client.delete(`${basePath}/none-${tag()}.png`, true);
      return errorShape(error);
    });
    await check('同一连接并发 8 个上传（SFTP 通道多请求）', async () => {
      const dir = `sc/${tag()}`;
      await client.mkdir(`${basePath}/${dir}`, true);
      await Promise.all([...Array(8).keys()].map((i) => client.put(BIG.subarray(0, 100_000 + i), `${basePath}/${dir}/${i}.bin`)));
      for (let i = 0; i < 8; i++) assertBytes(await store.read(`${dir}/${i}.bin`), BIG.subarray(0, 100_000 + i), `第 ${i} 个`);
    });
    await check('中文文件名在服务器上的字节为 UTF-8', async () => {
      const dir = `sc/${tag()}`;
      await store.upload(`${dir}/${UNICODE_NAME}`, PNG);
      const listing = docker('exec', container, 'ls', `${root}${basePath}/${dir}`).trim();
      assert(listing === UNICODE_NAME, `容器内文件名：${JSON.stringify(listing)}`);
    });
  } finally {
    await client.end();
  }
  await check('断开后重连再读写（Java reconnectIfTimeout 的对应做法）', async () => {
    const again = await sftpConnect();
    try {
      const path = `sc/${tag()}/re.png`;
      await sftpStore(again, basePath).upload(path, PNG);
      assertBytes(await sftpStore(again, basePath).read(path), PNG, '读回');
    } finally {
      await again.end();
    }
  });
  await check('错误密码、不可达端口的失败形态与用时', async () => {
    const wrong = await timed(() => sftpConnect({ password: `wrong-${tag()}` }));
    const refused = await timed(() => sftpConnect({ port: 1 }));
    assert(wrong.error && refused.error, '应失败');
    return `${wrong.ms} ms ${errorShape(wrong.error)} / ${refused.ms} ms ${errorShape(refused.error)}`;
  });
  await check('静默服务器（接受连接不发版本串）：readyTimeout 3000 的超时', async () => {
    const silent = await silentServer();
    try {
      const outcome = await timedCapped(() => sftpConnect({ host: '127.0.0.1', port: silent.port }), 15_000);
      assert(outcome.error && outcome.ms >= 2_500 && outcome.ms < 5_000, describeTimed(outcome));
      return describeTimed(outcome);
    } finally {
      silent.close();
    }
  });
  record('NOTE', '主机密钥', '未传 hostVerifier 时 ssh2 接受任意主机密钥（与 Java hutool Sftp 的 StrictHostKeyChecking=no 相同）；Java 额外启用的 ssh-dss 未测');
}

// ---------------------------------------------------------------- main

for (const probe of [probeAwsSdk, probeMinio, probeFtp, probeSftp]) {
  try {
    await probe();
  } catch (error) {
    record('FAIL', '探针中止', errorShape(error));
  }
}

const summary = {};
for (const item of results) {
  const key = item.candidate.split(' ')[0];
  summary[key] ??= { ok: 0, fail: 0, note: 0 };
  summary[key][item.status === 'OK' ? 'ok' : item.status === 'FAIL' ? 'fail' : 'note']++;
}
writeFileSync(join(env('SC_OUT'), 'result.json'), `${JSON.stringify({ summary, results }, null, 2)}\n`);
console.log(`SUMMARY ${JSON.stringify(summary)}`);
process.exit(results.some((item) => item.status === 'FAIL') ? 1 : 0);
