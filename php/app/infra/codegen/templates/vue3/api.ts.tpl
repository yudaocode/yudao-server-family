import request from '@/config/axios'
import type { Dayjs } from 'dayjs';

<?php foreach ($ctx->subs as $s): ?>
/** <?= $s->table->classComment ?>信息 */
export interface <?= $s->simpleClassName ?> {
<?php foreach ($s->columns as $c): ?>
<?php include __DIR__ . '/api_field.ts.tpl' ?>
<?php endforeach ?>
}

<?php endforeach ?>
/** <?= $ctx->table->classComment ?>信息 */
export interface <?= $ctx->simpleClassName ?> {
<?php foreach ($ctx->columns as $c): ?>
<?php include __DIR__ . '/api_field.ts.tpl' ?>
<?php endforeach ?>
<?php if ($ctx->isTree()): ?>
    children?: <?= $ctx->simpleClassName ?>[];
<?php endif ?>
<?php /* Velocity 把「  ## 特殊：主子表专属逻辑」行首的两个空格接到下一段输出上 */ ?>
<?php if ($ctx->mergesSubs() && $ctx->subs !== []): ?>
<?php foreach ($ctx->subs as $i => $s): ?>
<?php if ($i === 0): ?>
  <?php endif ?>
<?php if ($s->many): ?>
          <?= $s->classNameVar ?>s?: <?= $s->simpleClassName ?>[]
<?php else: ?>
          <?= $s->classNameVar ?>?: <?= $s->simpleClassName ?><?= "\n" ?>
<?php endif ?>
<?php endforeach ?>
}
<?php else: ?>
  }
<?php endif ?>

// <?= $ctx->table->classComment ?> API
export const <?= $ctx->simpleClassName ?>Api = {
<?php if ($ctx->isTree()): ?>
  // 查询<?= $ctx->table->classComment ?>列表
  get<?= $ctx->simpleClassName ?>List: async (params) => {
    return await request.get({ url: `<?= $ctx->baseUrl ?>/list`, params })
  },
<?php else: ?>
  // 查询<?= $ctx->table->classComment ?>分页
  get<?= $ctx->simpleClassName ?>Page: async (params: any) => {
    return await request.get({ url: `<?= $ctx->baseUrl ?>/page`, params })
  },
<?php endif ?>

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

<?php if (!$ctx->isTree()): ?>
  /** 批量删除<?= $ctx->table->classComment ?> */
  delete<?= $ctx->simpleClassName ?>List: async (ids: number[]) => {
    return await request.delete({ url: `<?= $ctx->baseUrl ?>/delete-list?ids=${ids.join(',')}` })
  },
<?php endif ?>

  // 导出<?= $ctx->table->classComment ?> Excel
  export<?= $ctx->simpleClassName ?>: async (params) => {
    return await request.download({ url: `<?= $ctx->baseUrl ?>/export-excel`, params })
  },
<?php foreach ($ctx->subs as $s): ?>

// ==================== 子表（<?= $s->table->classComment ?>） ====================
<?php if ($ctx->isErp()): ?>

  // 获得<?= $s->table->classComment ?>分页
  get<?= $s->simpleClassName ?>Page: async (params) => {
    return await request.get({ url: `<?= $ctx->baseUrl ?>/<?= $s->simpleClassNameStrikeCase ?>/page`, params })
  },
<?php elseif ($s->many): ?>

  // 获得<?= $s->table->classComment ?>列表
  get<?= $s->simpleClassName ?>ListBy<?= $s->joinName ?>: async (<?= $s->joinColumn->javaField ?>) => {
    return await request.get({ url: `<?= $ctx->baseUrl ?>/<?= $s->simpleClassNameStrikeCase ?>/list-by-<?= $s->joinStrikeCase ?>?<?= $s->joinColumn->javaField ?>=` + <?= $s->joinColumn->javaField ?> })
  },
<?php else: ?>

  // 获得<?= $s->table->classComment ?><?= "\n" ?>
  get<?= $s->simpleClassName ?>By<?= $s->joinName ?>: async (<?= $s->joinColumn->javaField ?>) => {
    return await request.get({ url: `<?= $ctx->baseUrl ?>/<?= $s->simpleClassNameStrikeCase ?>/get-by-<?= $s->joinStrikeCase ?>?<?= $s->joinColumn->javaField ?>=` + <?= $s->joinColumn->javaField ?> })
  },
<?php endif ?>
<?php if ($ctx->isErp()): ?>
  // 新增<?= $s->table->classComment ?><?= "\n" ?>
  create<?= $s->simpleClassName ?>: async (data: <?= $s->simpleClassName ?>) => {
    return await request.post({ url: `<?= $ctx->baseUrl ?>/<?= $s->simpleClassNameStrikeCase ?>/create`, data })
  },

  // 修改<?= $s->table->classComment ?><?= "\n" ?>
  update<?= $s->simpleClassName ?>: async (data: <?= $s->simpleClassName ?>) => {
    return await request.put({ url: `<?= $ctx->baseUrl ?>/<?= $s->simpleClassNameStrikeCase ?>/update`, data })
  },

  // 删除<?= $s->table->classComment ?><?= "\n" ?>
  delete<?= $s->simpleClassName ?>: async (id: number) => {
    return await request.delete({ url: `<?= $ctx->baseUrl ?>/<?= $s->simpleClassNameStrikeCase ?>/delete?id=` + id })
  },

  /** 批量删除<?= $s->table->classComment ?> */
  delete<?= $s->simpleClassName ?>List: async (ids: number[]) => {
    return await request.delete({ url: `<?= $ctx->baseUrl ?>/<?= $s->simpleClassNameStrikeCase ?>/delete-list?ids=${ids.join(',')}` })
  },

  // 获得<?= $s->table->classComment ?><?= "\n" ?>
  get<?= $s->simpleClassName ?>: async (id: number) => {
    return await request.get({ url: `<?= $ctx->baseUrl ?>/<?= $s->simpleClassNameStrikeCase ?>/get?id=` + id })
  },
<?php endif ?>
<?php endforeach ?>
}
