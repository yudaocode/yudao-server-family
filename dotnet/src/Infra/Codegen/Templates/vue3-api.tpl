import request from '@/config/axios'
import type { Dayjs } from 'dayjs';

/** <%Table.ClassComment%>信息 */
export interface <%SimpleClassName%> {
  <%for c in Columns%>
    <%if c.CreateOperation || c.UpdateOperation%>
      <%if c.IsCollection%>
          <%c.JavaField%><%if c.OptionalInTs%>?<%end%>: <%c.CollectionTsType%>; // <%c.ColumnComment%>
      <%else if c.JavaTypeLower == "long" || c.JavaTypeLower == "integer" || c.JavaTypeLower == "short" || c.JavaTypeLower == "double" || c.JavaTypeLower == "bigdecimal"%>
          <%c.JavaField%><%if c.OptionalInTs%>?<%end%>: number; // <%c.ColumnComment%>
      <%else if c.JavaTypeLower == "date" || c.JavaTypeLower == "localdate" || c.JavaTypeLower == "localdatetime"%>
          <%c.JavaField%><%if c.OptionalInTs%>?<%end%>: string | Dayjs; // <%c.ColumnComment%>
      <%else%>
          <%c.JavaField%><%if c.OptionalInTs%>?<%end%>: <%c.JavaTypeLower%>; // <%c.ColumnComment%>
      <%end%>
    <%end%>
  <%end%>
  }

// <%Table.ClassComment%> API
export const <%SimpleClassName%>Api = {
  // 查询<%Table.ClassComment%>分页
  get<%SimpleClassName%>Page: async (params: any) => {
    return await request.get({ url: `<%BaseURL%>/page`, params })
  },

  // 查询<%Table.ClassComment%>详情
  get<%SimpleClassName%>: async (id: number) => {
    return await request.get({ url: `<%BaseURL%>/get?id=` + id })
  },

  // 新增<%Table.ClassComment%>
  create<%SimpleClassName%>: async (data: <%SimpleClassName%>) => {
    return await request.post({ url: `<%BaseURL%>/create`, data })
  },

  // 修改<%Table.ClassComment%>
  update<%SimpleClassName%>: async (data: <%SimpleClassName%>) => {
    return await request.put({ url: `<%BaseURL%>/update`, data })
  },

  // 删除<%Table.ClassComment%>
  delete<%SimpleClassName%>: async (id: number) => {
    return await request.delete({ url: `<%BaseURL%>/delete?id=` + id })
  },

  /** 批量删除<%Table.ClassComment%> */
  delete<%SimpleClassName%>List: async (ids: number[]) => {
    return await request.delete({ url: `<%BaseURL%>/delete-list?ids=${ids.join(',')}` })
  },

  // 导出<%Table.ClassComment%> Excel
  export<%SimpleClassName%>: async (params) => {
    return await request.download({ url: `<%BaseURL%>/export-excel`, params })
  },
}
