/**
 * 受限表达式：替代 Java Key 解析器里的 Spring EL（SpelExpressionParser）。
 *
 * 只支持注解 keyArg 里常见的写法，不执行任意代码：
 *   expr := term ('+' term)*                    多项按字符串拼接（SpEL 里字符串 + 任意值同样是拼接）
 *   term := '字符串字面量' | 数字 | #变量 (.属性 | ?.属性 | [数字] | ['属性'])*
 * 例：`#reqVO.mobile`、`'sms:' + #body.mobile`、`#userId + ':' + #type`。
 *
 * 属性只取自有属性（拒绝 __proto__、constructor、prototype）；变量不存在按 null；对 null 取属性抛错
 * （SpEL 为 EL1007E），`?.` 对 null 返回 null；对象上不存在的属性抛错（SpEL 为 EL1008E）。
 */

type Token =
  | { readonly kind: 'string'; readonly value: string }
  | { readonly kind: 'number'; readonly value: number }
  | { readonly kind: 'variable' | 'ident'; readonly name: string }
  | { readonly kind: 'dot' | 'safeDot' | 'plus' | 'lbracket' | 'rbracket' };

interface Step {
  readonly name: string;
  readonly safe: boolean;
}
type Term =
  | { readonly kind: 'literal'; readonly value: string | number }
  | { readonly kind: 'path'; readonly variable: string; readonly steps: readonly Step[] };

const FORBIDDEN = new Set(['__proto__', 'constructor', 'prototype']);
const IDENT = /[A-Za-z_$][A-Za-z0-9_$]*/y;
const NUMBER = /\d+(?:\.\d+)?/y;

function tokenize(text: string): Token[] {
  const tokens: Token[] = [];
  let i = 0;
  while (i < text.length) {
    const ch = text.charAt(i);
    if (ch === ' ' || ch === '\t') {
      i++;
    } else if (ch === '+') {
      tokens.push({ kind: 'plus' });
      i++;
    } else if (ch === '[') {
      tokens.push({ kind: 'lbracket' });
      i++;
    } else if (ch === ']') {
      tokens.push({ kind: 'rbracket' });
      i++;
    } else if (ch === '?' && text.charAt(i + 1) === '.') {
      tokens.push({ kind: 'safeDot' });
      i += 2;
    } else if (ch === '.') {
      tokens.push({ kind: 'dot' });
      i++;
    } else if (ch === "'") {
      // SpEL 字符串字面量：单引号，内部的单引号写成两个
      let value = '';
      i++;
      for (;;) {
        if (i >= text.length) {
          throw new Error(`表达式字符串没有结束：${text}`);
        }
        if (text.charAt(i) === "'") {
          if (text.charAt(i + 1) === "'") {
            value += "'";
            i += 2;
            continue;
          }
          i++;
          break;
        }
        value += text.charAt(i);
        i++;
      }
      tokens.push({ kind: 'string', value });
    } else if (ch === '#') {
      IDENT.lastIndex = i + 1;
      const match = IDENT.exec(text);
      if (match === null) {
        throw new Error(`表达式变量名不合法：${text}`);
      }
      tokens.push({ kind: 'variable', name: match[0] });
      i += 1 + match[0].length;
    } else if (ch >= '0' && ch <= '9') {
      NUMBER.lastIndex = i;
      const match = NUMBER.exec(text);
      if (match === null) {
        throw new Error(`表达式数字不合法：${text}`);
      }
      tokens.push({ kind: 'number', value: Number(match[0]) });
      i += match[0].length;
    } else if (/[A-Za-z_$]/.test(ch)) {
      IDENT.lastIndex = i;
      const match = IDENT.exec(text);
      if (match === null) {
        throw new Error(`表达式不支持的字符 '${ch}'：${text}`);
      }
      tokens.push({ kind: 'ident', name: match[0] });
      i += match[0].length;
    } else {
      throw new Error(`表达式不支持的字符 '${ch}'：${text}`);
    }
  }
  return tokens;
}

function parse(text: string): Term[] {
  const tokens = tokenize(text);
  let pos = 0;
  const syntax = (): Error => new Error(`表达式语法错误：${text}`);
  const term = (): Term => {
    const token = tokens[pos++];
    if (token?.kind === 'string' || token?.kind === 'number') {
      return { kind: 'literal', value: token.value };
    }
    if (token?.kind !== 'variable') {
      throw syntax();
    }
    const steps: Step[] = [];
    for (;;) {
      const next = tokens[pos];
      if (next?.kind === 'dot' || next?.kind === 'safeDot') {
        pos++;
        const name = tokens[pos++];
        if (name?.kind !== 'ident') {
          throw syntax();
        }
        steps.push({ name: name.name, safe: next.kind === 'safeDot' });
      } else if (next?.kind === 'lbracket') {
        pos++;
        const index = tokens[pos++];
        const close = tokens[pos++];
        if (close?.kind !== 'rbracket' || (index?.kind !== 'number' && index?.kind !== 'string')) {
          throw syntax();
        }
        steps.push({ name: String(index.value), safe: false });
      } else {
        break;
      }
    }
    return { kind: 'path', variable: token.name, steps };
  };
  const terms: Term[] = [term()];
  while (tokens[pos]?.kind === 'plus') {
    pos++;
    terms.push(term());
  }
  if (pos !== tokens.length) {
    throw syntax();
  }
  return terms;
}

const cache = new Map<string, readonly Term[]>();

function termsOf(text: string): readonly Term[] {
  let terms = cache.get(text);
  if (terms === undefined) {
    terms = parse(text);
    cache.set(text, terms);
  }
  return terms;
}

function walk(variables: Readonly<Record<string, unknown>>, term: Extract<Term, { kind: 'path' }>, text: string): unknown {
  let value: unknown = Object.hasOwn(variables, term.variable) ? variables[term.variable] : null;
  for (const step of term.steps) {
    if (value === null || value === undefined) {
      if (step.safe) {
        return null;
      }
      throw new Error(`表达式在 null 上读取属性 ${step.name}：${text}`);
    }
    if (FORBIDDEN.has(step.name) || typeof value !== 'object' || !Object.hasOwn(value, step.name)) {
      throw new Error(`表达式的属性 ${step.name} 不存在：${text}`);
    }
    value = (value as Record<string, unknown>)[step.name];
  }
  return value ?? null;
}

function stringify(value: unknown): string {
  if (value === null || value === undefined) {
    return 'null';
  }
  return typeof value === 'object' ? JSON.stringify(value) : String(value as string | number | bigint | boolean);
}

/**
 * 求值并转成字符串。单项表达式取到 null 时返回 null（SpEL 的 getValue(String.class) 同样返回 null）；
 * 多项拼接时 null 记为 "null"。
 */
export function evaluateKeyExpression(text: string, variables: Readonly<Record<string, unknown>>): string | null {
  const terms = termsOf(text);
  const values = terms.map((term) => (term.kind === 'literal' ? term.value : walk(variables, term, text)));
  if (values.length === 1) {
    const only = values[0];
    return only === null || only === undefined ? null : stringify(only);
  }
  return values.map(stringify).join('');
}
