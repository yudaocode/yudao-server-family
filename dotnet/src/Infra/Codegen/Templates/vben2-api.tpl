import { defHttp } from '@/utils/http/axios'

// 查询<%Table.ClassComment%>列表
export function get<%SimpleClassName%>Page(params) {
  return defHttp.get({ url: '<%BaseURL%>/page', params })
}

// 查询<%Table.ClassComment%>详情
export function get<%SimpleClassName%>(id: number) {
  return defHttp.get({ url: `<%BaseURL%>/get?id=${id}` })
}

// 新增<%Table.ClassComment%>
export function create<%SimpleClassName%>(data) {
  return defHttp.post({ url: '<%BaseURL%>/create', data })
}

// 修改<%Table.ClassComment%>
export function update<%SimpleClassName%>(data) {
  return defHttp.put({ url: '<%BaseURL%>/update', data })
}

// 删除<%Table.ClassComment%>
export function delete<%SimpleClassName%>(id: number) {
  return defHttp.delete({ url: `<%BaseURL%>/delete?id=${id}` })
}

// 导出<%Table.ClassComment%> Excel
export function export<%SimpleClassName%>(params) {
  return defHttp.download({ url: '<%BaseURL%>/export-excel', params }, '<%Table.ClassComment%>.xls')
}