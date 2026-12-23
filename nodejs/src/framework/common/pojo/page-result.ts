/** Java PageResult。 */
export interface PageResult<T> {
  list: T[];
  total: bigint;
}
