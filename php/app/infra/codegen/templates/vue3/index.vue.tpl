<template>
  <ContentWrap>
    <!-- 搜索工作栏 -->
    <el-form
      class="-mb-15px"
      :model="queryParams"
      ref="queryFormRef"
      :inline="true"
      label-width="68px"
    >
<?php foreach ($ctx->columns as $c): ?>
<?php if ($c->listOperation): ?>
<?php if (($c->htmlType === 'input')): ?>
      <el-form-item label="<?= $c->columnComment ?>" prop="<?= $c->javaField ?>">
        <el-input
          v-model="queryParams.<?= $c->javaField ?>"
          placeholder="请输入<?= $c->columnComment ?>"
          clearable
          @keyup.enter="handleQuery"
          class="!w-240px"
        />
      </el-form-item>
<?php elseif ((($c->htmlType === 'select') || ($c->htmlType === 'radio') || $c->isCollection)): ?>
      <el-form-item label="<?= $c->columnComment ?>" prop="<?= $c->javaField ?>">
        <el-select
          v-model="queryParams.<?= $c->javaField ?>"
          placeholder="请选择<?= $c->columnComment ?>"
          clearable
          class="!w-240px"
        >
<?php if (($c->dictType !== '')): ?>
          <el-option
            v-for="dict in <?= $c->dictMethod ?>(DICT_TYPE.<?= $c->dictTypeUpper ?>)"
            :key="<?php if (($c->javaType === 'Boolean')): ?>String(dict.value)<?php else: ?>dict.value<?php endif ?>"
            :label="dict.label"
            :value="dict.value"
          />
<?php else: ?>
          <el-option label="请选择字典生成" value="" />
<?php endif ?>
        </el-select>
      </el-form-item>
<?php elseif (($c->htmlType === 'datetime')): ?>
<?php if (($c->listOperationCondition !== 'BETWEEN')): ?>
      <el-form-item label="<?= $c->columnComment ?>" prop="<?= $c->javaField ?>">
        <el-date-picker
          v-model="queryParams.<?= $c->javaField ?>"
          value-format="YYYY-MM-DD"
          type="date"
          placeholder="选择<?= $c->columnComment ?>"
          clearable
          class="!w-240px"
        />
      </el-form-item>
<?php else: ?>
      <el-form-item label="<?= $c->columnComment ?>" prop="<?= $c->javaField ?>">
        <el-date-picker
          v-model="queryParams.<?= $c->javaField ?>"
          value-format="YYYY-MM-DD HH:mm:ss"
          type="daterange"
          start-placeholder="开始日期"
          end-placeholder="结束日期"
          :default-time="[new Date('1 00:00:00'), new Date('1 23:59:59')]"
          class="!w-220px"
        />
      </el-form-item>
<?php endif ?>
<?php endif ?>
<?php endif ?>
<?php endforeach ?>
      <el-form-item>
        <el-button @click="handleQuery"><Icon icon="ep:search" class="mr-5px" /> 搜索</el-button>
        <el-button @click="resetQuery"><Icon icon="ep:refresh" class="mr-5px" /> 重置</el-button>
        <el-button
          type="primary"
          plain
          @click="openForm('create')"
          v-hasPermi="['<?= $ctx->permissionPrefix ?>:create']"
        >
          <Icon icon="ep:plus" class="mr-5px" /> 新增
        </el-button>
        <el-button
          type="success"
          plain
          @click="handleExport"
          :loading="exportLoading"
          v-hasPermi="['<?= $ctx->permissionPrefix ?>:export']"
        >
          <Icon icon="ep:download" class="mr-5px" /> 导出
        </el-button>
<?php if ($ctx->isTree()): ?>
        <el-button type="danger" plain @click="toggleExpandAll">
          <Icon icon="ep:sort" class="mr-5px" /> 展开/折叠
        </el-button>
<?php else: ?>
        <el-button
            type="danger"
            plain
            :disabled="isEmpty(checkedIds)"
            @click="handleDeleteBatch"
            v-hasPermi="['<?= $ctx->table->moduleName ?>:<?= $ctx->simpleClassNameStrikeCase ?>:delete']"
        >
          <Icon icon="ep:delete" class="mr-5px" /> 批量删除
        </el-button>
<?php endif ?>
      </el-form-item>
    </el-form>
  </ContentWrap>

  <!-- 列表 -->
  <ContentWrap>
<?php if ($ctx->isErp() && $ctx->subs !== []): ?>
    <el-table
      row-key="id"
      v-loading="loading"
      :data="list"
      :stripe="true"
      :show-overflow-tooltip="true"
      highlight-current-row
      @current-change="handleCurrentChange"
      @selection-change="handleRowCheckboxChange"
    >
<?php elseif ($ctx->isTree()): ?>
    <el-table
      v-loading="loading"
      :data="list"
      :stripe="true"
      :show-overflow-tooltip="true"
      row-key="id"
      :default-expand-all="isExpandAll"
      v-if="refreshTable"
    >
<?php else: ?>
    <el-table
        row-key="id"
        v-loading="loading"
        :data="list"
        :stripe="true"
        :show-overflow-tooltip="true"
        @selection-change="handleRowCheckboxChange"
    >
<?php endif ?>
<?php if (!$ctx->isTree()): ?>
    <el-table-column type="selection" width="55" />
<?php endif ?>
<?php if ($ctx->isInner() && $ctx->subs !== []): ?>
      <!-- 子表的列表 -->
      <el-table-column type="expand">
        <template #default="scope">
          <el-tabs model-value="<?= $ctx->subs[0]->classNameVar ?>">
<?php foreach ($ctx->subs as $s): ?>
            <el-tab-pane label="<?= $s->table->classComment ?>" name="<?= $s->classNameVar ?>">
              <<?= $s->simpleClassName ?>List :<?= $s->joinStrikeCase ?>="scope.row.id" />
            </el-tab-pane>
<?php endforeach ?>
          </el-tabs>
        </template>
      </el-table-column>
<?php endif ?>
<?php foreach ($ctx->columns as $c): ?>
<?php if ($c->listOperationResult): ?>
<?php if (($c->javaType === 'LocalDateTime')): ?>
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
      <el-table-column label="操作" align="center" min-width="120px">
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
    </el-table>
    <!-- 分页 -->
    <Pagination
      :total="total"
      v-model:page="queryParams.pageNo"
      v-model:limit="queryParams.pageSize"
      @pagination="getList"
    />
  </ContentWrap>

  <!-- 表单弹窗：添加/修改 -->
  <<?= $ctx->simpleClassName ?>Form ref="formRef" @success="getList" />
<?php if ($ctx->isErp() && $ctx->subs !== []): ?>
  <!-- 子表的列表 -->
  <ContentWrap>
    <el-tabs model-value="<?= $ctx->subs[0]->classNameVar ?>">
<?php foreach ($ctx->subs as $s): ?>
      <el-tab-pane label="<?= $s->table->classComment ?>" name="<?= $s->classNameVar ?>">
        <<?= $s->simpleClassName ?>List :<?= $s->joinStrikeCase ?>="currentRow.id" />
      </el-tab-pane>
<?php endforeach ?>
    </el-tabs>
  </ContentWrap>
<?php endif ?>
</template>

<script setup lang="ts">
import { getIntDictOptions, getStrDictOptions, getBoolDictOptions, DICT_TYPE } from '@/utils/dict'
import { isEmpty } from '@/utils/is'
import { dateFormatter } from '@/utils/formatTime'
<?php if ($ctx->isTree()): ?>
import { handleTree } from '@/utils/tree'
<?php endif ?>
import download from '@/utils/download'
import { <?= $ctx->simpleClassName ?>Api, <?= $ctx->simpleClassName ?> } from '@/api/<?= $ctx->table->moduleName ?>/<?= $ctx->table->businessName ?>'
import <?= $ctx->simpleClassName ?>Form from './<?= $ctx->simpleClassName ?>Form.vue'
<?php if (!$ctx->isNormal()): ?>
<?php foreach ($ctx->subs as $s): ?>
import <?= $s->simpleClassName ?>List from './components/<?= $s->simpleClassName ?>List.vue'
<?php endforeach ?>
<?php endif ?>

/** <?= $ctx->table->classComment ?> 列表 */
defineOptions({ name: '<?= $ctx->table->className ?>' })

const message = useMessage() // 消息弹窗
const { t } = useI18n() // 国际化

const loading = ref(true) // 列表的加载中
const list = ref<<?= $ctx->simpleClassName ?>[]>([]) // 列表的数据
<?php if (!$ctx->isTree()): ?>
const total = ref(0) // 列表的总页数
<?php endif ?>
const queryParams = reactive({
<?php if (!$ctx->isTree()): ?>
  pageNo: 1,
  pageSize: 10,
<?php endif ?>
<?php foreach ($ctx->columns as $c): ?>
<?php if ($c->listOperation): ?>
<?php if ((($c->listOperationCondition === 'BETWEEN') && !$c->isCollection)): ?>
  <?= $c->javaField ?>: [],
<?php else: ?>
  <?= $c->javaField ?>: undefined,
<?php endif ?>
<?php endif ?>
<?php endforeach ?>
})
const queryFormRef = ref() // 搜索的表单
const exportLoading = ref(false) // 导出的加载中

/** 查询列表 */
const getList = async () => {
  loading.value = true
  try {
<?php if ($ctx->isTree()): ?>
    const data = await <?= $ctx->simpleClassName ?>Api.get<?= $ctx->simpleClassName ?>List(queryParams)
    list.value = handleTree(data, 'id', '<?= $ctx->treeParentColumn->javaField ?>')
<?php else: ?>
    const data = await <?= $ctx->simpleClassName ?>Api.get<?= $ctx->simpleClassName ?>Page(queryParams)
    list.value = data.list
    total.value = data.total
<?php endif ?>
  } finally {
    loading.value = false
  }
}

/** 搜索按钮操作 */
const handleQuery = () => {
  queryParams.pageNo = 1
  getList()
}

/** 重置按钮操作 */
const resetQuery = () => {
  queryFormRef.value.resetFields()
  handleQuery()
}

/** 添加/修改操作 */
const formRef = ref()
const openForm = (type: string, id?: number) => {
  formRef.value.open(type, id)
}

/** 删除按钮操作 */
const handleDelete = async (id: number) => {
  try {
    // 删除的二次确认
    await message.delConfirm()
    // 发起删除
    await <?= $ctx->simpleClassName ?>Api.delete<?= $ctx->simpleClassName ?>(id)
    message.success(t('common.delSuccess'))
<?php if ($ctx->isErp()): ?>
    currentRow.value = {}
<?php endif ?>
    // 刷新列表
    await getList()
  } catch {}
}

<?php if (!$ctx->isTree()): ?>
/** 批量删除<?= $ctx->table->classComment ?> */
const handleDeleteBatch = async () => {
  try {
    // 删除的二次确认
    await message.delConfirm()
    await <?= $ctx->simpleClassName ?>Api.delete<?= $ctx->simpleClassName ?>List(checkedIds.value);
    checkedIds.value = [];
    message.success(t('common.delSuccess'))
    await getList();
  } catch {}
}

const checkedIds = ref<number[]>([])
const handleRowCheckboxChange = (records: <?= $ctx->simpleClassName ?>[]) => {
  checkedIds.value = records.map((item) => item.id!);
}
<?php endif ?>

/** 导出按钮操作 */
const handleExport = async () => {
  try {
    // 导出的二次确认
    await message.exportConfirm()
    // 发起导出
    exportLoading.value = true
    const data = await <?= $ctx->simpleClassName ?>Api.export<?= $ctx->simpleClassName ?>(queryParams)
    download.excel(data, '<?= $ctx->table->classComment ?>.xls')
  } catch {
  } finally {
    exportLoading.value = false
  }
}
<?php if ($ctx->isErp()): ?>

/** 选中行操作 */
const currentRow = ref<Partial<<?= $ctx->simpleClassName ?>>>({}) // 选中行
const handleCurrentChange = (row) => {
  currentRow.value = row
}
<?php endif ?>
<?php if ($ctx->isTree()): ?>

/** 展开/折叠操作 */
const isExpandAll = ref(true) // 是否展开，默认全部展开
const refreshTable = ref(true) // 重新渲染表格状态
const toggleExpandAll = async () => {
  refreshTable.value = false
  isExpandAll.value = !isExpandAll.value
  await nextTick()
  refreshTable.value = true
}
<?php endif ?>

/** 初始化 **/
onMounted(() => {
  getList()
})
</script>
