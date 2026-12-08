import request from '@/config/axios'
import type { Dayjs } from 'dayjs';

/** <?= $ctx->table->classComment ?>信息 */
export interface <?= $ctx->simpleClassName ?> {
<?php foreach ($ctx->columns as $c): ?>
<?php if (($c->createOperation || $c->updateOperation)): ?>
<?php if ($c->isCollection): ?>
          <?= $c->javaField ?><?php if ($c->optionalInTs): ?>?<?php endif ?>: <?= $c->collectionTsType ?>; // <?= $c->columnComment ?><?= "\n" ?>
<?php elseif ((($c->javaTypeLower === 'long') || ($c->javaTypeLower === 'integer') || ($c->javaTypeLower === 'short') || ($c->javaTypeLower === 'double') || ($c->javaTypeLower === 'bigdecimal'))): ?>
          <?= $c->javaField ?><?php if ($c->optionalInTs): ?>?<?php endif ?>: number; // <?= $c->columnComment ?><?= "\n" ?>
<?php elseif ((($c->javaTypeLower === 'date') || ($c->javaTypeLower === 'localdate') || ($c->javaTypeLower === 'localdatetime'))): ?>
          <?= $c->javaField ?><?php if ($c->optionalInTs): ?>?<?php endif ?>: string | Dayjs; // <?= $c->columnComment ?><?= "\n" ?>
<?php else: ?>
          <?= $c->javaField ?><?php if ($c->optionalInTs): ?>?<?php endif ?>: <?= $c->javaTypeLower ?>; // <?= $c->columnComment ?><?= "\n" ?>
<?php endif ?>
<?php endif ?>
<?php endforeach ?>
  }

// <?= $ctx->table->classComment ?> API
export const <?= $ctx->simpleClassName ?>Api = {
  // 查询<?= $ctx->table->classComment ?>分页
  get<?= $ctx->simpleClassName ?>Page: async (params: any) => {
    return await request.get({ url: `<?= $ctx->baseUrl ?>/page`, params })
  },

  // 查询<?= $ctx->table->classComment ?>详情
  get<?= $ctx->simpleClassName ?>: async (id: number) => {
    return await request.get({ url: `<?= $ctx->baseUrl ?>/get?id=` + id })
  },

  // 新增<?= $ctx->table->classComment ?><?= "\n" ?>
  create<?= $ctx->simpleClassName ?>: async (data: <?= $ctx->simpleClassName ?>) => {
    return await request.post({ url: `<?= $ctx->baseUrl ?>/create`, data })
  },

  // 修改<?= $ctx->table->classComment ?><?= "\n" ?>
  update<?= $ctx->simpleClassName ?>: async (data: <?= $ctx->simpleClassName ?>) => {
    return await request.put({ url: `<?= $ctx->baseUrl ?>/update`, data })
  },

  // 删除<?= $ctx->table->classComment ?><?= "\n" ?>
  delete<?= $ctx->simpleClassName ?>: async (id: number) => {
    return await request.delete({ url: `<?= $ctx->baseUrl ?>/delete?id=` + id })
  },

  /** 批量删除<?= $ctx->table->classComment ?> */
  delete<?= $ctx->simpleClassName ?>List: async (ids: number[]) => {
    return await request.delete({ url: `<?= $ctx->baseUrl ?>/delete-list?ids=${ids.join(',')}` })
  },

  // 导出<?= $ctx->table->classComment ?> Excel
  export<?= $ctx->simpleClassName ?>: async (params) => {
    return await request.download({ url: `<?= $ctx->baseUrl ?>/export-excel`, params })
  },
}
