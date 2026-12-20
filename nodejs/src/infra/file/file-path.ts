/**
 * 文件路径与文件名（FilePathUtils、hutool FileUtil#getName、#extName），同 Go infra/file/path.go。用例来自 Java 实跑
 * （testdata/java_probe.jsonl）。
 */
import { exception } from '../../framework/common/exception/service-exception.js';
import { ErrorCodes } from '../enums/error-code.js';

/** FilePathUtils#validateFileName：空串原样通过；否则必须是合法路径、不含 `/`，且等于 hutool FileUtil.getName(name)。 */
export function validateFileName(name: string): void {
  if (name === '') {
    return;
  }
  if (!isPathValid(name) || name.includes('/') || name !== getName(name)) {
    throw exception(ErrorCodes.FILE_PATH_INVALID);
  }
}

/** FilePathUtils#isDirectoryValid：空串或合法路径。 */
export function isDirectoryValid(directory: string): boolean {
  return directory === '' || isPathValid(directory);
}

/** FilePathUtils#validatePath：空串或不合法时报「文件路径不正确」。 */
export function validatePath(path: string): void {
  if (path === '' || !isPathValid(path)) {
    throw exception(ErrorCodes.FILE_PATH_INVALID);
  }
}

/**
 * FilePathUtils#isPathValid：只接受安全的相对路径。不能以 `/`、`\` 开头，不能含 `\` 或 NUL，不能是盘符开头（第一个
 * UTF-16 字符是 Character#isLetter 且第二个是 `:`），按 `/` 切分后不能有空段、`.`、`..`。
 */
export function isPathValid(path: string): boolean {
  if (path.startsWith('/') || path.startsWith('\\') || path.includes('\\') || path.includes('\0')) {
    return false;
  }
  if (path.length >= 2 && /^\p{L}$/u.test(path[0]!) && path[1] === ':') {
    return false;
  }
  return path.split('/').every((segment) => segment !== '' && segment !== '.' && segment !== '..');
}

function isFileSeparator(c: string | undefined): boolean {
  return c === '/' || c === '\\';
}

/** hutool FileUtil.getName：去掉结尾的一个 `/` 或 `\` 后，取最后一个分隔符之后的部分。 */
export function getName(path: string): string {
  let end = path.length;
  if (end === 0) {
    return path;
  }
  if (isFileSeparator(path[end - 1])) {
    end--;
  }
  let begin = 0;
  for (let i = end - 1; i >= 0; i--) {
    if (isFileSeparator(path[i])) {
      begin = i + 1;
      break;
    }
  }
  return path.slice(begin, end);
}

/** hutool FileNameUtil.SPECIAL_SUFFIX：按两段取的扩展名。 */
const SPECIAL_SUFFIXES = ['tar.bz2', 'tar.Z', 'tar.gz', 'tar.xz'];

/** hutool FileUtil.extName：最后一个 `.` 之后的部分；倒数两段含 tar.gz 等时取两段；扩展名里有 `/`、`\` 时为空串。 */
export function extName(name: string): string {
  const index = name.lastIndexOf('.');
  if (index < 0) {
    return '';
  }
  const second = name.lastIndexOf('.', index - 1);
  const start = index > 0 && second >= 0 ? second + 1 : index;
  if (SPECIAL_SUFFIXES.some((suffix) => name.slice(start).includes(suffix))) {
    return name.slice(start);
  }
  const ext = name.slice(index + 1);
  return /[/\\]/.test(ext) ? '' : ext;
}
