// 生成 src/framework/apilog/routes.generated.ts：Node 已登记的 /admin-api、/app-api 路由在固定 Java 控制器上的 @Tag.name、
// @Operation.summary 与 @ApiAccessLog 配置（ApiAccessLogFilter 记录 operate_module、operate_name、operate_type 与开关的来源）。
// Java 源码的解析规则同 python/tools/gen_apilog_routes.py 与 Go 的 gen_routes.go，遇到没处理的写法直接报错退出。
// Node 的路由取自构建产物（导入 dist/app.module.js 时 @Route 登记），所以先构建：
//
//   pnpm build && node scripts/gen-apilog-routes.mjs <yudao-boot-mini-jdk17 仓库根目录> [--out <输出文件>]
import 'reflect-metadata';

import { execFileSync } from 'node:child_process';
import { readdirSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const JAVA_BASELINE = '9be291b8976509ce2e5efd57f71c51f6abb2a510';
const NODE_ROOT = fileURLToPath(new URL('../', import.meta.url));
const DEFAULT_OUTPUT = path.join(NODE_ROOT, 'src/framework/apilog/routes.generated.ts');

const RE_TAG = /@Tag\(\s*name\s*=\s*"((?:[^"\\]|\\.)*)"/;
const RE_CLASS_MAP = /^@RequestMapping\(\s*(?:value\s*=\s*|path\s*=\s*)?"([^"]*)"\s*\)/m;
const RE_MAPPING = /@(Get|Post|Put|Delete|Patch)Mapping(?:\(([^)]*)\))?/;
const RE_STRING = /"((?:[^"\\]|\\.)*)"/g;
const RE_SUMMARY = /@Operation\([^)]*?summary\s*=\s*"((?:[^"\\]|\\.)*)"/;
const RE_ACCESS_LOG = /@ApiAccessLog\(([^)]*)\)/;
const RE_SIGNATURE = /^\s{4}(public|protected|private)\s/;
const RE_ANNOTATION = /^\s{4}@/;
const OPERATE_TYPES = { GET: 1, CREATE: 2, UPDATE: 3, DELETE: 4, EXPORT: 5, IMPORT: 6, OTHER: 0 };

function fail(message) {
  console.error(message);
  process.exit(1);
}

function unescape(text) {
  return text.replaceAll('\\"', '"').replaceAll('\\\\', '\\');
}

/** 按顶层逗号拆分注解参数（忽略 {} 与字符串里的逗号）。 */
function splitArgs(args) {
  const parts = [];
  let depth = 0;
  let quoted = false;
  let start = 0;
  for (let index = 0; index < args.length; index++) {
    const ch = args[index];
    if (ch === '"') {
      quoted = !quoted;
    } else if (quoted) {
      continue;
    } else if (ch === '{') {
      depth += 1;
    } else if (ch === '}') {
      depth -= 1;
    } else if (ch === ',' && depth === 0) {
      parts.push(args.slice(start, index));
      start = index + 1;
    }
  }
  parts.push(args.slice(start));
  return parts;
}

/** Spring 合并类与方法的路径：各段之间补一个 /。 */
function joinPath(prefix, base, routePath) {
  let result = prefix;
  for (let part of [base, routePath]) {
    if (!part) {
      continue;
    }
    if (!part.startsWith('/')) {
      part = `/${part}`;
    }
    result = result.replace(/\/$/, '') + part;
  }
  return result;
}

function applyAccessLog(file, route, args) {
  for (const part of splitArgs(args)) {
    const at = part.indexOf('=');
    if (at < 0) {
      fail(`${file} @ApiAccessLog 参数无法解析：${args}`);
    }
    const name = part.slice(0, at).trim();
    const value = part.slice(at + 1).trim();
    if (name === 'enable') {
      route.disabled = value === 'false';
    } else if (name === 'requestEnable') {
      route.requestDisabled = value === 'false';
    } else if (name === 'responseEnable') {
      if (value !== 'false') {
        fail(`${file} responseEnable=${value} 生成器没有处理`);
      }
    } else if (name === 'sanitizeKeys') {
      route.sanitizeKeys.push(...[...value.matchAll(RE_STRING)].map((match) => unescape(match[1])));
    } else if (name === 'operateType') {
      let first = value.replace(/^[{} ]+|[{} ]+$/g, '').split(',')[0].trim();
      first = first.slice(first.lastIndexOf('.') + 1);
      if (!(first in OPERATE_TYPES)) {
        fail(`${file} operateType=${value} 无法识别`);
      }
      route.operateType = OPERATE_TYPES[first];
    } else {
      fail(`${file} @ApiAccessLog(${name}) 生成器没有处理`);
    }
  }
}

function parseMethod(file, prefix, base, module, block) {
  const mapping = RE_MAPPING.exec(block);
  if (mapping === null) {
    if (block.includes('@RequestMapping')) {
      fail(`${file} 方法级 @RequestMapping 生成器没有处理：${block}`);
    }
    return [];
  }
  const method = mapping[1].toUpperCase();
  let paths = [''];
  const args = mapping[2];
  if (args !== undefined && args.trim() !== '') {
    if (args.includes('method') || args.includes('params') || args.includes('consumes')) {
      fail(`${file} 映射参数生成器没有处理：${args}`);
    }
    paths = [...args.matchAll(RE_STRING)].map((match) => match[1]);
  }
  const summary = RE_SUMMARY.exec(block);
  if (summary === null) {
    fail(`${file} 方法没有 @Operation(summary)：${block}`);
  }
  const template = { module, name: unescape(summary[1]), operateType: -1, disabled: false, requestDisabled: false, sanitizeKeys: [] };
  const access = RE_ACCESS_LOG.exec(block);
  if (access !== null) {
    applyAccessLog(file, template, access[1]);
  }
  return paths.map((routePath) => ({ ...template, key: `${method} ${joinPath(prefix, base, routePath)}` }));
}

function parseController(file) {
  const text = readFileSync(file, 'utf8').replaceAll('\r\n', '\n');
  const classAt = text.indexOf('public class ');
  if (classAt < 0) {
    fail(`${file} 没有 public class`);
  }
  const header = text.slice(0, classAt);
  let prefix;
  if (file.includes('/controller/app/')) {
    prefix = '/app-api';
  } else if (file.includes('/controller/admin/')) {
    prefix = '/admin-api';
  } else {
    fail(`${file} 不在 controller/admin 或 controller/app 下`);
  }
  const tag = RE_TAG.exec(header);
  if (tag === null) {
    fail(`${file} 没有 @Tag`);
  }
  const classMap = RE_CLASS_MAP.exec(header);
  const base = classMap === null ? '' : classMap[1];
  if (header.includes('@ApiAccessLog')) {
    fail(`${file} 有类级 @ApiAccessLog，生成器没有处理`);
  }
  const routes = [];
  let block = [];
  for (const line of text.slice(classAt).split('\n')) {
    if (RE_ANNOTATION.test(line) || (block.length > 0 && !RE_SIGNATURE.test(line))) {
      block.push(line);
    } else if (RE_SIGNATURE.test(line)) {
      routes.push(...parseMethod(file, prefix, base, unescape(tag[1]), block.join('\n')));
      block = [];
    }
  }
  return routes;
}

function controllers(dir) {
  return readdirSync(dir, { withFileTypes: true, recursive: true })
    .filter((entry) => entry.isFile() && entry.name.endsWith('Controller.java'))
    .map((entry) => path.join(entry.parentPath, entry.name))
    .filter((file) => file.includes('/controller/'));
}

/** Java 路由表：键为「HTTP 方法 + 空格 + 含前缀的 Spring 路径模式」。 */
function javaRoutes(javaRoot) {
  const files = ['yudao-module-system', 'yudao-module-infra'].flatMap((module) => controllers(path.join(javaRoot, module, 'src/main/java'))).sort();
  const routes = new Map();
  for (const file of files) {
    for (const route of parseController(file)) {
      if (routes.has(route.key)) {
        fail(`重复路由 ${route.key}`);
      }
      routes.set(route.key, route);
    }
  }
  return routes;
}

/** Node 已登记的路由，键的写法同 framework/apilog/routes.ts 的 routeKey（Express 模式换成 Spring 写法，HEAD 按 GET）。 */
async function nodeRouteKeys() {
  await import(path.join(NODE_ROOT, 'dist/app.module.js'));
  const { registeredRoutes } = await import(path.join(NODE_ROOT, 'dist/framework/web/route.js'));
  const keys = registeredRoutes()
    .filter((route) => route.path.startsWith('/admin-api') || route.path.startsWith('/app-api'))
    .map((route) => {
      const spring = route.path
        .replace(/\/:([A-Za-z0-9_]+)/g, '/{$1}')
        .replace(/\/\*[A-Za-z0-9_]*$/, '/**')
        .replace(/\{\/\}$/, '/**');
      return `${route.method === 'HEAD' ? 'GET' : route.method} ${spring}`;
    });
  return [...new Set(keys)].sort();
}

function quote(text) {
  return `'${text.replaceAll('\\', '\\\\').replaceAll("'", "\\'")}'`;
}

function render(keys, routes) {
  const rows = keys.map((key) => {
    const route = routes.get(key);
    const parts = [`module: ${quote(route.module)}`, `name: ${quote(route.name)}`, `operateType: ${route.operateType}`];
    if (route.disabled) {
      parts.push('disabled: true');
    }
    if (route.requestDisabled) {
      parts.push('requestDisabled: true');
    }
    if (route.sanitizeKeys.length > 0) {
      parts.push(`sanitizeKeys: [${route.sanitizeKeys.map(quote).join(', ')}]`);
    }
    return `  ${quote(key)}: { ${parts.join(', ')} },`;
  });
  return [
    '// 由 scripts/gen-apilog-routes.mjs 从 Java yudao-boot-mini-jdk17 @ 9be291b8 的 system、infra 控制器（@Tag、@Operation、',
    '// @ApiAccessLog）取 Node 已登记路由的子集生成，不要手改。重建：pnpm build && node scripts/gen-apilog-routes.mjs <Java 仓库根目录>',
    "import type { RouteMeta } from './routes.js';",
    '',
    `/** 键为「HTTP 方法 + 空格 + 含 /admin-api 前缀的路径」，共 ${rows.length} 条。 */`,
    'export const JAVA_ROUTES: Readonly<Record<string, RouteMeta>> = {',
    ...rows,
    '};',
    '',
  ].join('\n');
}

const args = process.argv.slice(2);
const outAt = args.indexOf('--out');
const output = outAt >= 0 ? path.resolve(args[outAt + 1]) : DEFAULT_OUTPUT;
// 没有 --out 时 outAt 为 -1，不能把下标 0（outAt + 1）当成 --out 的值排除
const javaRoot = args.find((arg, index) => outAt < 0 || (index !== outAt && index !== outAt + 1));
if (javaRoot === undefined) {
  fail('用法：node scripts/gen-apilog-routes.mjs <yudao-boot-mini-jdk17 仓库根目录> [--out <输出文件>]');
}
const head = execFileSync('git', ['rev-parse', 'HEAD'], { cwd: javaRoot, encoding: 'utf8' }).trim();
if (head !== JAVA_BASELINE) {
  fail(`Java 仓库 HEAD 是 ${head}，不是基线 ${JAVA_BASELINE}`);
}
const routes = javaRoutes(javaRoot);
const keys = await nodeRouteKeys();
const missing = keys.filter((key) => !routes.has(key));
if (missing.length > 0) {
  fail(`Java 控制器里没有这些 Node 路由：\n  ${missing.join('\n  ')}`);
}
writeFileSync(output, render(keys, routes));
console.log(`Java ${routes.size} 条路由，Node 已登记 ${keys.length} 条 → ${output}`);
