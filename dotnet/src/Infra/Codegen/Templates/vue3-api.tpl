import request from '@/config/axios'
import type { Dayjs } from 'dayjs';

<%for s in Subs%>
/** <%s.Table.ClassComment%>信息 */
export interface <%s.SimpleClassName%> {
<%for c in s.Columns%>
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

<%end%>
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
<%if IsTree%>
    children?: <%SimpleClassName%>[];
<%end%>
<%if MergesSubs && HasSubs%>
<%for s in Subs%>
<%if s.Many%>
<%if for.first%>  <%end%>          <%s.ClassNameVar%>s?: <%s.SimpleClassName%>[]
<%else%>
<%if for.first%>  <%end%>          <%s.ClassNameVar%>?: <%s.SimpleClassName%>
<%end%>
<%end%>
}
<%else%>
  }
<%end%>

// <%Table.ClassComment%> API
export const <%SimpleClassName%>Api = {
<%if IsTree%>
  // 查询<%Table.ClassComment%>列表
  get<%SimpleClassName%>List: async (params) => {
    return await request.get({ url: `<%BaseURL%>/list`, params })
  },
<%else%>
  // 查询<%Table.ClassComment%>分页
  get<%SimpleClassName%>Page: async (params: any) => {
    return await request.get({ url: `<%BaseURL%>/page`, params })
  },
<%end%>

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

<%if !IsTree%>
  /** 批量删除<%Table.ClassComment%> */
  delete<%SimpleClassName%>List: async (ids: number[]) => {
    return await request.delete({ url: `<%BaseURL%>/delete-list?ids=${ids.join(',')}` })
  },
<%end%>

  // 导出<%Table.ClassComment%> Excel
  export<%SimpleClassName%>: async (params) => {
    return await request.download({ url: `<%BaseURL%>/export-excel`, params })
  },
<%for s in Subs%>

// ==================== 子表（<%s.Table.ClassComment%>） ====================
<%if IsErp%>

  // 获得<%s.Table.ClassComment%>分页
  get<%s.SimpleClassName%>Page: async (params) => {
    return await request.get({ url: `<%BaseURL%>/<%s.SimpleClassNameStrikeCase%>/page`, params })
  },
<%else if s.Many%>

  // 获得<%s.Table.ClassComment%>列表
  get<%s.SimpleClassName%>ListBy<%s.JoinName%>: async (<%s.JoinColumn.JavaField%>) => {
    return await request.get({ url: `<%BaseURL%>/<%s.SimpleClassNameStrikeCase%>/list-by-<%s.JoinStrikeCase%>?<%s.JoinColumn.JavaField%>=` + <%s.JoinColumn.JavaField%> })
  },
<%else%>

  // 获得<%s.Table.ClassComment%>
  get<%s.SimpleClassName%>By<%s.JoinName%>: async (<%s.JoinColumn.JavaField%>) => {
    return await request.get({ url: `<%BaseURL%>/<%s.SimpleClassNameStrikeCase%>/get-by-<%s.JoinStrikeCase%>?<%s.JoinColumn.JavaField%>=` + <%s.JoinColumn.JavaField%> })
  },
<%end%>
<%if IsErp%>
  // 新增<%s.Table.ClassComment%>
  create<%s.SimpleClassName%>: async (data: <%s.SimpleClassName%>) => {
    return await request.post({ url: `<%BaseURL%>/<%s.SimpleClassNameStrikeCase%>/create`, data })
  },

  // 修改<%s.Table.ClassComment%>
  update<%s.SimpleClassName%>: async (data: <%s.SimpleClassName%>) => {
    return await request.put({ url: `<%BaseURL%>/<%s.SimpleClassNameStrikeCase%>/update`, data })
  },

  // 删除<%s.Table.ClassComment%>
  delete<%s.SimpleClassName%>: async (id: number) => {
    return await request.delete({ url: `<%BaseURL%>/<%s.SimpleClassNameStrikeCase%>/delete?id=` + id })
  },

  /** 批量删除<%s.Table.ClassComment%> */
  delete<%s.SimpleClassName%>List: async (ids: number[]) => {
    return await request.delete({ url: `<%BaseURL%>/<%s.SimpleClassNameStrikeCase%>/delete-list?ids=${ids.join(',')}` })
  },

  // 获得<%s.Table.ClassComment%>
  get<%s.SimpleClassName%>: async (id: number) => {
    return await request.get({ url: `<%BaseURL%>/<%s.SimpleClassNameStrikeCase%>/get?id=` + id })
  },
<%end%>
<%end%>
}
