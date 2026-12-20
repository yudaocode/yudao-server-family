/** 分页参数（PageParam）：null 表示请求显式传了空值（只有不做 @Valid 的接口会走到分页）。 */
export interface PageParam {
  readonly pageNo: number | null;
  readonly pageSize: number | null;
}

/** PageParam.PAGE_SIZE_NONE：不分页、查全部。 */
export const PAGE_SIZE_NONE = -1;
