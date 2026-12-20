<?php /* list_sub_erp.vue.vm（MASTER_ERP；MASTER_INNER 的 list_sub_inner.vue.vm 直接引用它）：$sub 是当前子表；关联字段行的空格同 form_sub_normal */ ?>
<template>
  <!-- 列表 -->
  <ContentWrap>
<?php if ($ctx->isErp()): ?>
    <el-button
      type="primary"
      plain
      @click="openForm('create')"
      v-hasPermi="['<?= $ctx->permissionPrefix ?>:create']"
    >
      <Icon icon="ep:plus" class="mr-5px" /> 新增
    </el-button>
      <el-button
          type="danger"
          plain
          :disabled="isEmpty(checkedIds)"
          @click="handleDeleteBatch"
          v-hasPermi="['<?= $ctx->permissionPrefix ?>:delete']"
      >
        <Icon icon="ep:delete" class="mr-5px" /> 批量删除
      </el-button>
<?php endif ?>
    <el-table
        row-key="id"
        v-loading="loading"
        :data="list"
        :stripe="true"
        :show-overflow-tooltip="true"
<?php if ($ctx->isErp()): ?>
        @selection-change="handleRowCheckboxChange"
<?php endif ?>
    >
<?php if ($ctx->isErp()): ?>
          <el-table-column type="selection" width="55" />
<?php endif ?>
<?php foreach ($sub->columns as $c): ?>
<?php if ($c->listOperationResult): ?>
<?php if ($c->id === $sub->joinColumn->id): ?>
<?= ' ' ?>
<?php elseif (($c->javaType === 'LocalDateTime')): ?>
      <el-table-column
        label="<?= $c->columnComment ?>"
        align="center"
        prop="<?= $c->javaField ?>"
        :formatter="dateFormatter"
        width="180px"
      />
<?php elseif (($c->dictType !== '')): ?>
      <el-table-column label="<?= $c->columnComment ?>" align="center" prop="<?= $c->javaField ?>">
        <template #default="scope">
          <dict-tag :type="DICT_TYPE.<?= $c->dictTypeUpper ?>" :value="scope.row.<?= $c->javaField ?>" />
        </template>
      </el-table-column>
<?php else: ?>
      <el-table-column label="<?= $c->columnComment ?>" align="center" prop="<?= $c->javaField ?>" />
<?php endif ?>
<?php endif ?>
<?php endforeach ?>
<?php if ($ctx->isErp()): ?>
      <el-table-column label="操作" align="center">
        <template #default="scope">
          <el-button
            link
            type="primary"
            @click="openForm('update', scope.row.id)"
            v-hasPermi="['<?= $ctx->permissionPrefix ?>:update']"
          >
            编辑
          </el-button>
          <el-button
            link
            type="danger"
            @click="handleDelete(scope.row.id)"
            v-hasPermi="['<?= $ctx->permissionPrefix ?>:delete']"
          >
            删除
          </el-button>
        </template>
      </el-table-column>
<?php endif ?>
    </el-table>
<?php if ($ctx->isErp()): ?>
    <!-- 分页 -->
    <Pagination
      :total="total"
      v-model:page="queryParams.pageNo"
      v-model:limit="queryParams.pageSize"
      @pagination="getList"
    />
<?php endif ?>
  </ContentWrap>
<?php if ($ctx->isErp()): ?>
    <!-- 表单弹窗：添加/修改 -->
    <<?= $sub->simpleClassName ?>Form ref="formRef" @success="getList" />
<?php endif ?>
</template>
<script setup lang="ts">
import { getIntDictOptions, getStrDictOptions, getBoolDictOptions, DICT_TYPE } from '@/utils/dict'
import { dateFormatter } from '@/utils/formatTime'
<?php if ($ctx->isErp()): ?>
import { isEmpty } from '@/utils/is'
<?php endif ?>
import { <?= $ctx->simpleClassName ?>Api, <?= $sub->simpleClassName ?> } from '@/api/<?= $ctx->table->moduleName ?>/<?= $ctx->table->businessName ?>'
<?php if ($ctx->isErp()): ?>
import <?= $sub->simpleClassName ?>Form from './<?= $sub->simpleClassName ?>Form.vue'
<?php endif ?>

<?php if ($ctx->isErp()): ?>
const { t } = useI18n() // 国际化
const message = useMessage() // 消息弹窗
<?php endif ?>
const props = defineProps<{
  <?= $sub->joinColumn->javaField ?>?: number // <?= $sub->joinColumn->columnComment ?>（主表的关联字段）
}>()
const loading = ref(false) // 列表的加载中
const list = ref<<?= $sub->simpleClassName ?>[]>([]) // 列表的数据
<?php if ($ctx->isErp()): ?>
const total = ref(0) // 列表的总页数
const queryParams = reactive({
  pageNo: 1,
  pageSize: 10,
  <?= $sub->joinColumn->javaField ?>: undefined as unknown
})

/** 监听主表的关联字段的变化，加载对应的子表数据 */
watch(
  () => props.<?= $sub->joinColumn->javaField ?>,
  (val: number) => {
    if (!val) {
      list.value = [] // 清空列表
      return
    }
    queryParams.<?= $sub->joinColumn->javaField ?> = val
    handleQuery()
  },
    { immediate: true, deep: true }
)
<?php endif ?>

/** 查询列表 */
const getList = async () => {
  loading.value = true
  try {
<?php if ($ctx->isErp()): ?>
    const data = await <?= $ctx->simpleClassName ?>Api.get<?= $sub->simpleClassName ?>Page(queryParams)
    list.value = data.list
    total.value = data.total
<?php elseif ($sub->many): ?>
    list.value = await <?= $ctx->simpleClassName ?>Api.get<?= $sub->simpleClassName ?>ListBy<?= $sub->joinName ?>(props.<?= $sub->joinColumn->javaField ?>)
<?php else: ?>
    const data = await <?= $ctx->simpleClassName ?>Api.get<?= $sub->simpleClassName ?>By<?= $sub->joinName ?>(props.<?= $sub->joinColumn->javaField ?>)
    if (!data) {
      return
    }
    list.value.push(data)
<?php endif ?>
  } finally {
    loading.value = false
  }
}

<?php if ($ctx->isErp()): ?>
/** 搜索按钮操作 */
const handleQuery = () => {
  queryParams.pageNo = 1
  getList()
}

/** 添加/修改操作 */
const formRef = ref()
const openForm = (type: string, id?: number) => {
  if (!props.<?= $sub->joinColumn->javaField ?>) {
    message.error('请选择一个<?= $ctx->table->classComment ?>')
    return
  }
  formRef.value.open(type, id, props.<?= $sub->joinColumn->javaField ?>)
}

/** 删除按钮操作 */
const handleDelete = async (id: number) => {
  try {
    // 删除的二次确认
    await message.delConfirm()
    // 发起删除
    await <?= $ctx->simpleClassName ?>Api.delete<?= $sub->simpleClassName ?>(id)
    message.success(t('common.delSuccess'))
    // 刷新列表
    await getList()
  } catch {}
}

/** 批量删除<?= $sub->table->classComment ?> */
const handleDeleteBatch = async () => {
  try {
    // 删除的二次确认
    await message.delConfirm()
    await <?= $ctx->simpleClassName ?>Api.delete<?= $sub->simpleClassName ?>List(checkedIds.value);
    checkedIds.value = [];
    message.success(t('common.delSuccess'))
    await getList();
  } catch {}
}

const checkedIds = ref<number[]>([])
const handleRowCheckboxChange = (records: <?= $sub->simpleClassName ?>[]) => {
  checkedIds.value = records.map((item) => item.id!);
}
<?php endif ?>
<?php if (!$ctx->isErp()): ?>

/** 初始化 **/
onMounted(() => {
  getList()
})
<?php endif ?>
</script>