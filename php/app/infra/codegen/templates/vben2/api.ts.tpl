import { defHttp } from '@/utils/http/axios'

// 查询<?= $ctx->table->classComment ?>列表
export function get<?= $ctx->simpleClassName ?>Page(params) {
  return defHttp.get({ url: '<?= $ctx->baseUrl ?>/page', params })
}

// 查询<?= $ctx->table->classComment ?>详情
export function get<?= $ctx->simpleClassName ?>(id: number) {
  return defHttp.get({ url: `<?= $ctx->baseUrl ?>/get?id=${id}` })
}

// 新增<?= $ctx->table->classComment, "\n" ?>
export function create<?= $ctx->simpleClassName ?>(data) {
  return defHttp.post({ url: '<?= $ctx->baseUrl ?>/create', data })
}

// 修改<?= $ctx->table->classComment, "\n" ?>
export function update<?= $ctx->simpleClassName ?>(data) {
  return defHttp.put({ url: '<?= $ctx->baseUrl ?>/update', data })
}

// 删除<?= $ctx->table->classComment, "\n" ?>
export function delete<?= $ctx->simpleClassName ?>(id: number) {
  return defHttp.delete({ url: `<?= $ctx->baseUrl ?>/delete?id=${id}` })
}

// 导出<?= $ctx->table->classComment ?> Excel
export function export<?= $ctx->simpleClassName ?>(params) {
  return defHttp.download({ url: '<?= $ctx->baseUrl ?>/export-excel', params }, '<?= $ctx->table->classComment ?>.xls')
}