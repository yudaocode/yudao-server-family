/** Java PageResult：字段顺序同 Jackson 输出（list、total）。 */
export interface PageResult<T> {
  list: T[];
  total: bigint;
}
