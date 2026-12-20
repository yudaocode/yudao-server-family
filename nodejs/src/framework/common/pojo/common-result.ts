/** CommonResult：{code, data, msg}，成功时 code 为 0、msg 为空串。 */
export interface CommonResult<T> {
  code: number;
  data: T | null;
  msg: string;
}

export function success<T>(data: T): CommonResult<T> {
  return { code: 0, data, msg: '' };
}

export function error(code: number, msg: string): CommonResult<null> {
  return { code, data: null, msg };
}
