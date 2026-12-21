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
    <%for c in Columns%>
        <%if c.ListOperation%>
            <%if c.HtmlType == "input"%>
      <el-form-item label="<%c.ColumnComment%>" prop="<%c.JavaField%>">
        <el-input
          v-model="queryParams.<%c.JavaField%>"
          placeholder="请输入<%c.ColumnComment%>"
          clearable
          @keyup.enter="handleQuery"
          class="!w-240px"
        />
      </el-form-item>
            <%else if c.HtmlType == "select" || c.HtmlType == "radio" || c.IsCollection%>
      <el-form-item label="<%c.ColumnComment%>" prop="<%c.JavaField%>">
        <el-select
          v-model="queryParams.<%c.JavaField%>"
          placeholder="请选择<%c.ColumnComment%>"
          clearable
          class="!w-240px"
        >
                <%if c.DictType != ""%>
          <el-option
            v-for="dict in <%c.DictMethod%>(DICT_TYPE.<%c.DictTypeUpper%>)"
            :key="<%if c.JavaType == "Boolean"%>String(dict.value)<%else%>dict.value<%end%>"
            :label="dict.label"
            :value="dict.value"
          />
                <%else%>
          <el-option label="请选择字典生成" value="" />
                <%end%>
        </el-select>
      </el-form-item>
    <%else if c.HtmlType == "datetime"%>
      <%if c.ListOperationCondition != "BETWEEN"%>
      <el-form-item label="<%c.ColumnComment%>" prop="<%c.JavaField%>">
        <el-date-picker
          v-model="queryParams.<%c.JavaField%>"
          value-format="YYYY-MM-DD"
          type="date"
          placeholder="选择<%c.ColumnComment%>"
          clearable
          class="!w-240px"
        />
      </el-form-item>
      <%else%>
      <el-form-item label="<%c.ColumnComment%>" prop="<%c.JavaField%>">
        <el-date-picker
          v-model="queryParams.<%c.JavaField%>"
          value-format="YYYY-MM-DD HH:mm:ss"
          type="daterange"
          start-placeholder="开始日期"
          end-placeholder="结束日期"
          :default-time="[new Date('1 00:00:00'), new Date('1 23:59:59')]"
          class="!w-220px"
        />
      </el-form-item>
      <%end%>
    <%end%>
    <%end%>
    <%end%>
      <el-form-item>
        <el-button @click="handleQuery"><Icon icon="ep:search" class="mr-5px" /> 搜索</el-button>
        <el-button @click="resetQuery"><Icon icon="ep:refresh" class="mr-5px" /> 重置</el-button>
        <el-button
          type="primary"
          plain
          @click="openForm('create')"
          v-hasPermi="['<%PermissionPrefix%>:create']"
        >
          <Icon icon="ep:plus" class="mr-5px" /> 新增
        </el-button>
        <el-button
          type="success"
          plain
          @click="handleExport"
          :loading="exportLoading"
          v-hasPermi="['<%PermissionPrefix%>:export']"
        >
          <Icon icon="ep:download" class="mr-5px" /> 导出
        </el-button>
<%if IsTree%>
        <el-button type="danger" plain @click="toggleExpandAll">
          <Icon icon="ep:sort" class="mr-5px" /> 展开/折叠
        </el-button>
<%else%>
        <el-button
            type="danger"
            plain
            :disabled="isEmpty(checkedIds)"
            @click="handleDeleteBatch"
            v-hasPermi="['<%Table.ModuleName%>:<%SimpleClassNameStrikeCase%>:delete']"
        >
          <Icon icon="ep:delete" class="mr-5px" /> 批量删除
        </el-button>
<%end%>
      </el-form-item>
    </el-form>
  </ContentWrap>

  <!-- 列表 -->
  <ContentWrap>
<%if IsErp && HasSubs%>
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
<%else if IsTree%>
    <el-table
      v-loading="loading"
      :data="list"
      :stripe="true"
      :show-overflow-tooltip="true"
      row-key="id"
      :default-expand-all="isExpandAll"
      v-if="refreshTable"
    >
<%else%>
    <el-table
        row-key="id"
        v-loading="loading"
        :data="list"
        :stripe="true"
        :show-overflow-tooltip="true"
        @selection-change="handleRowCheckboxChange"
    >
<%end%>
<%if !IsTree%>
    <el-table-column type="selection" width="55" />
<%end%>
<%if IsInner && HasSubs%>
      <!-- 子表的列表 -->
      <el-table-column type="expand">
        <template #default="scope">
          <el-tabs model-value="<%Subs[0].ClassNameVar%>">
<%for s in Subs%>
            <el-tab-pane label="<%s.Table.ClassComment%>" name="<%s.ClassNameVar%>">
              <<%s.SimpleClassName%>List :<%s.JoinStrikeCase%>="scope.row.id" />
            </el-tab-pane>
<%end%>
          </el-tabs>
        </template>
      </el-table-column>
<%end%>
      <%for c in Columns%>
      <%if c.ListOperationResult%>
        <%if c.JavaType == "LocalDateTime"%>
      <el-table-column
        label="<%c.ColumnComment%>"
        align="center"
        prop="<%c.JavaField%>"
        :formatter="dateFormatter"
        width="180px"
      />
        <%else if c.DictType != ""%>
      <el-table-column label="<%c.ColumnComment%>" align="center" prop="<%c.JavaField%>">
        <template #default="scope">
          <dict-tag :type="DICT_TYPE.<%c.DictTypeUpper%>" :value="scope.row.<%c.JavaField%>" />
        </template>
      </el-table-column>
        <%else%>
      <el-table-column label="<%c.ColumnComment%>" align="center" prop="<%c.JavaField%>" />
        <%end%>
      <%end%>
    <%end%>
      <el-table-column label="操作" align="center" min-width="120px">
        <template #default="scope">
          <el-button
            link
            type="primary"
            @click="openForm('update', scope.row.id)"
            v-hasPermi="['<%PermissionPrefix%>:update']"
          >
            编辑
          </el-button>
          <el-button
            link
            type="danger"
            @click="handleDelete(scope.row.id)"
            v-hasPermi="['<%PermissionPrefix%>:delete']"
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
  <<%SimpleClassName%>Form ref="formRef" @success="getList" />
<%if IsErp && HasSubs%>
  <!-- 子表的列表 -->
  <ContentWrap>
    <el-tabs model-value="<%Subs[0].ClassNameVar%>">
<%for s in Subs%>
      <el-tab-pane label="<%s.Table.ClassComment%>" name="<%s.ClassNameVar%>">
        <<%s.SimpleClassName%>List :<%s.JoinStrikeCase%>="currentRow.id" />
      </el-tab-pane>
<%end%>
    </el-tabs>
  </ContentWrap>
<%end%>
</template>

<script setup lang="ts">
import { getIntDictOptions, getStrDictOptions, getBoolDictOptions, DICT_TYPE } from '@/utils/dict'
import { isEmpty } from '@/utils/is'
import { dateFormatter } from '@/utils/formatTime'
<%if IsTree%>
import { handleTree } from '@/utils/tree'
<%end%>
import download from '@/utils/download'
import { <%SimpleClassName%>Api, <%SimpleClassName%> } from '@/api/<%Table.ModuleName%>/<%Table.BusinessName%>'
import <%SimpleClassName%>Form from './<%SimpleClassName%>Form.vue'
<%if !IsNormal%>
<%for s in Subs%>
import <%s.SimpleClassName%>List from './components/<%s.SimpleClassName%>List.vue'
<%end%>
<%end%>

/** <%Table.ClassComment%> 列表 */
defineOptions({ name: '<%Table.ClassName%>' })

const message = useMessage() // 消息弹窗
const { t } = useI18n() // 国际化

const loading = ref(true) // 列表的加载中
const list = ref<<%SimpleClassName%>[]>([]) // 列表的数据
<%if !IsTree%>
const total = ref(0) // 列表的总页数
<%end%>
const queryParams = reactive({
<%if !IsTree%>
  pageNo: 1,
  pageSize: 10,
<%end%>
  <%for c in Columns%>
    <%if c.ListOperation%>
      <%if c.ListOperationCondition == "BETWEEN" && !c.IsCollection%>
  <%c.JavaField%>: [],
      <%else%>
  <%c.JavaField%>: undefined,
      <%end%>
    <%end%>
  <%end%>
})
const queryFormRef = ref() // 搜索的表单
const exportLoading = ref(false) // 导出的加载中

/** 查询列表 */
const getList = async () => {
  loading.value = true
  try {
<%if IsTree%>
    const data = await <%SimpleClassName%>Api.get<%SimpleClassName%>List(queryParams)
    list.value = handleTree(data, 'id', '<%TreeParentColumn.JavaField%>')
<%else%>
    const data = await <%SimpleClassName%>Api.get<%SimpleClassName%>Page(queryParams)
    list.value = data.list
    total.value = data.total
<%end%>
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
    await <%SimpleClassName%>Api.delete<%SimpleClassName%>(id)
    message.success(t('common.delSuccess'))
<%if IsErp%>
    currentRow.value = {}
<%end%>
    // 刷新列表
    await getList()
  } catch {}
}

<%if !IsTree%>
/** 批量删除<%Table.ClassComment%> */
const handleDeleteBatch = async () => {
  try {
    // 删除的二次确认
    await message.delConfirm()
    await <%SimpleClassName%>Api.delete<%SimpleClassName%>List(checkedIds.value);
    checkedIds.value = [];
    message.success(t('common.delSuccess'))
    await getList();
  } catch {}
}

const checkedIds = ref<number[]>([])
const handleRowCheckboxChange = (records: <%SimpleClassName%>[]) => {
  checkedIds.value = records.map((item) => item.id!);
}
<%end%>

/** 导出按钮操作 */
const handleExport = async () => {
  try {
    // 导出的二次确认
    await message.exportConfirm()
    // 发起导出
    exportLoading.value = true
    const data = await <%SimpleClassName%>Api.export<%SimpleClassName%>(queryParams)
    download.excel(data, '<%Table.ClassComment%>.xls')
  } catch {
  } finally {
    exportLoading.value = false
  }
}
<%if IsErp%>

/** 选中行操作 */
const currentRow = ref<Partial<<%SimpleClassName%>>>({}) // 选中行
const handleCurrentChange = (row) => {
  currentRow.value = row
}
<%end%>
<%if IsTree%>

/** 展开/折叠操作 */
const isExpandAll = ref(true) // 是否展开，默认全部展开
const refreshTable = ref(true) // 重新渲染表格状态
const toggleExpandAll = async () => {
  refreshTable.value = false
  isExpandAll.value = !isExpandAll.value
  await nextTick()
  refreshTable.value = true
}
<%end%>

/** 初始化 **/
onMounted(() => {
  getList()
})
</script>
