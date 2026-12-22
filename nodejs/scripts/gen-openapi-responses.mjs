// 生成 src/framework/web/openapi-responses.generated.ts：每条 @Route 的 CommonResult.data 在接口文档里的结构。
// 响应 VO 是 TypeScript 接口，运行时没有字段信息，这里用编译器取处理函数的返回类型（经 sendSuccessJson 直接写出的，取它的
// data 实参类型），字段说明取接口字段的注释。类型对应的线格式见 framework/web/wire.ts。文件下载等不返回 CommonResult 的
// 路由由控制器用 @ApiFile 等注解声明，不在这里。
//
//   node scripts/gen-openapi-responses.mjs          写出文件
//   node scripts/gen-openapi-responses.mjs --check  只比较，与现有文件不同时退出码为 1
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import ts from 'typescript';

const NODE_ROOT = fileURLToPath(new URL('../', import.meta.url));
const OUTPUT = path.join(NODE_ROOT, 'src/framework/web/openapi-responses.generated.ts');

function fail(message) {
  console.error(message);
  process.exit(1);
}

const config = ts.getParsedCommandLineOfConfigFile(path.join(NODE_ROOT, 'tsconfig.build.json'), {}, {
  ...ts.sys,
  onUnRecoverableConfigFileDiagnostic: (diagnostic) => fail(ts.flattenDiagnosticMessageText(diagnostic.messageText, '\n')),
});
// generated-compile.spec.ts 运行期间会在 src 下临时写出生成代码，与本仓库的 VO 重名
const program = ts.createProgram(config.fileNames.filter((name) => !name.includes('/src/zz-codegen-check-')), config.options);
const checker = program.getTypeChecker();

/** 输出时写成常量名，不展开。 */
const constant = (name) => ({ constant: name });
const LONG = constant('LONG_SCHEMA');
const TIME = constant('TIME_SCHEMA');
const DATE = constant('DATE_SCHEMA');

/** 组件名 → { symbol, schema }。 */
const components = new Map();

const isLocal = (symbol) => symbol.declarations?.some((node) => node.getSourceFile().fileName.startsWith(path.join(NODE_ROOT, 'src/'))) === true;

function objectSchema(type) {
  const properties = {};
  for (const property of checker.getPropertiesOfType(type)) {
    const schema = schemaOf(checker.getTypeOfSymbol(property), property.name);
    const description = ts.displayPartsToString(property.getDocumentationComment(checker)).replaceAll(/\s*\n\s*/g, ' ').trim();
    // OpenAPI 3.0 忽略 $ref 旁边的其它键
    properties[property.name] = description === '' || '$ref' in schema ? schema : { described: schema, description };
  }
  return { type: 'object', properties };
}

/** 本仓库里有名字、没有类型参数的接口、类与类型别名登记成组件，递归引用同一个组件。 */
function componentOf(type) {
  const alias = type.aliasSymbol !== undefined && type.aliasTypeArguments === undefined ? type.aliasSymbol : undefined;
  const generic = (type.objectFlags & ts.ObjectFlags.Reference) !== 0 && checker.getTypeArguments(type).length > 0;
  const own = generic || (type.symbol?.flags & (ts.SymbolFlags.Interface | ts.SymbolFlags.Class)) === 0 ? undefined : type.symbol;
  const symbol = alias ?? own;
  if (symbol === undefined || !isLocal(symbol)) {
    return objectSchema(type);
  }
  const known = components.get(symbol.name);
  if (known === undefined) {
    const component = { symbol, schema: {} };
    components.set(symbol.name, component);
    component.schema = objectSchema(type);
  } else if (known.symbol !== symbol) {
    fail(`响应结构重名：${symbol.name}（${[known.symbol, symbol].map((item) => item.declarations[0].getSourceFile().fileName).join('、')}）`);
  }
  return { $ref: `#/components/schemas/${symbol.name}` };
}

function schemaOf(source, where) {
  const type = checker.getNonNullableType(source);
  const { flags } = type;
  if (flags & (ts.TypeFlags.Any | ts.TypeFlags.Unknown | ts.TypeFlags.Never | ts.TypeFlags.NonPrimitive)) {
    return {};
  }
  if (flags & ts.TypeFlags.BigIntLike) {
    return LONG;
  }
  if (flags & ts.TypeFlags.BooleanLike) {
    return { type: 'boolean' };
  }
  if (type.isUnion()) {
    if (type.types.every((item) => item.isStringLiteral())) {
      return { type: 'string', enum: type.types.map((item) => item.value) };
    }
    if (type.types.every((item) => item.isNumberLiteral())) {
      return { type: 'integer', enum: type.types.map((item) => item.value) };
    }
    return { oneOf: type.types.map((item) => schemaOf(item, where)) };
  }
  if (flags & ts.TypeFlags.StringLike) {
    return { type: 'string' };
  }
  if (flags & ts.TypeFlags.NumberLike) {
    return { type: 'number' };
  }
  if ((flags & (ts.TypeFlags.Object | ts.TypeFlags.Intersection)) === 0 || type.getCallSignatures().length > 0) {
    fail(`${where} 的类型 ${checker.typeToString(type)} 不能写进响应`);
  }
  switch (type.symbol?.name) {
    case 'Date':
      return TIME;
    case 'LocalDate':
      return DATE;
    case 'JavaValue': // Map<String, Object> 等任意 JSON
      return {};
    case 'Set':
    case 'ReadonlySet':
      return { type: 'array', items: schemaOf(checker.getTypeArguments(type)[0], where) };
  }
  if (checker.isArrayType(type)) {
    return { type: 'array', items: schemaOf(checker.getTypeArguments(type)[0], where) };
  }
  const index = checker.getIndexInfoOfType(type, ts.IndexKind.String);
  if (index !== undefined) {
    return { type: 'object', additionalProperties: schemaOf(index.type, where) };
  }
  return componentOf(type);
}

/** 处理函数里 sendSuccessJson(request, response, data) 的 data 类型。 */
function sentDataType(method) {
  let found;
  const visit = (node) => {
    if (ts.isCallExpression(node) && node.expression.getText() === 'sendSuccessJson') {
      found = checker.getTypeAtLocation(node.arguments[2]);
    }
    ts.forEachChild(node, visit);
  };
  ts.forEachChild(method, visit);
  return found;
}

function dataType(method) {
  const returned = checker.getAwaitedType(checker.getReturnTypeOfSignature(checker.getSignatureFromDeclaration(method)));
  if (returned.symbol?.name !== 'CommonResult') {
    return sentDataType(method);
  }
  return checker.getTypeArguments(returned)[0];
}

const responses = new Map();
for (const file of program.getSourceFiles().filter((item) => item.fileName.startsWith(path.join(NODE_ROOT, 'src/')))) {
  const visit = (node) => {
    if (ts.isMethodDeclaration(node)) {
      const route = ts.getDecorators(node)?.map((item) => item.expression).find((item) => ts.isCallExpression(item) && item.expression.getText() === 'Route');
      const type = route === undefined ? undefined : dataType(node);
      if (type !== undefined) {
        const [method, routePath] = route.arguments.slice(0, 2).map((item) => {
          const literal = checker.getTypeAtLocation(item);
          return literal.isStringLiteral() ? literal.value : fail(`${file.fileName} 的路由不是字符串常量：${route.getText()}`);
        });
        responses.set(`${method} ${route.arguments.length > 3 ? '' : '/admin-api'}${routePath}`, schemaOf(type, node.name.getText()));
      }
      return;
    }
    ts.forEachChild(node, visit);
  };
  visit(file);
}

const quote = (text) => `'${text.replaceAll('\\', '\\\\').replaceAll("'", "\\'")}'`;
const key = (text) => (/^[A-Za-z_$][\w$]*$/.test(text) ? text : quote(text));

function render(value) {
  if (Array.isArray(value)) {
    return `[${value.map(render).join(', ')}]`;
  }
  if (typeof value !== 'object') {
    return typeof value === 'string' ? quote(value) : String(value);
  }
  if ('constant' in value) {
    return value.constant;
  }
  if ('described' in value) {
    const text = render(value.described);
    const rest = text === '{}' ? '' : text.startsWith('{') ? `, ${text.slice(2, -2)}` : `, ...${text}`;
    return `{ description: ${quote(value.description)}${rest} }`;
  }
  const entries = Object.entries(value);
  return entries.length === 0 ? '{}' : `{ ${entries.map(([name, item]) => `${key(name)}: ${render(item)}`).join(', ')} }`;
}

const rows = (map, value) => [...map].sort(([a], [b]) => (a < b ? -1 : 1)).map(([name, item]) => `  ${key(name)}: ${render(value(item))},`);
const body = [
  `/** 响应 VO，共 ${components.size} 个。 */`,
  'export const RESPONSE_SCHEMAS: Record<string, SchemaObject> = {',
  ...rows(components, (item) => item.schema),
  '};',
  '',
  `/** 键为「HTTP 方法 + 空格 + 登记的路径」，值为 CommonResult.data 的结构，共 ${responses.size} 条。 */`,
  "export const RESPONSE_DATA: Readonly<Record<string, SchemaObject | { $ref: string }>> = {",
  ...rows(responses, (item) => item),
  '};',
  '',
].join('\n');
const constants = [DATE, LONG, TIME].map((item) => item.constant).filter((name) => body.includes(name));
const text = [
  '// 由 scripts/gen-openapi-responses.mjs 从处理函数的返回类型生成，不要手改。重建：node scripts/gen-openapi-responses.mjs',
  "import type { SchemaObject } from '@nestjs/swagger';",
  '',
  `import { ${constants.join(', ')} } from './openapi-response.js';`,
  '',
  body,
].join('\n');

if (process.argv.includes('--check')) {
  if (!existsSync(OUTPUT) || readFileSync(OUTPUT, 'utf8') !== text) {
    fail('接口文档的响应结构已过期，请运行 node scripts/gen-openapi-responses.mjs');
  }
} else {
  writeFileSync(OUTPUT, text);
}
console.log(`响应结构 ${responses.size} 条，响应 VO ${components.size} 个`);
