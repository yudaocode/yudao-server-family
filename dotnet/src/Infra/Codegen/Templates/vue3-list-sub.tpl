<template>
  <!-- 列表 -->
  <ContentWrap>
<%if IsErp%>
    <el-button
      type="primary"
      plain
      @click="openForm('create')"
      v-hasPermi="['<%PermissionPrefix%>:create']"
    >
      <Icon icon="ep:plus" class="mr-5px" /> 新增
    </el-button>
      <el-button
          type="danger"
          plain
          :disabled="isEmpty(checkedIds)"
          @click="handleDeleteBatch"
          v-hasPermi="['<%PermissionPrefix%>:delete']"
      >
        <Icon icon="ep:delete" class="mr-5px" /> 批量删除
      </el-button>
<%end%>
    <el-table
        row-key="id"
        v-loading="loading"
        :data="list"
        :stripe="true"
        :show-overflow-tooltip="true"
<%if IsErp%>
        @selection-change="handleRowCheckboxChange"
<%end%>
    >
<%if IsErp%>
          <el-table-column type="selection" width="55" />
<%end%>
<%for c in Sub.Columns%>
<%if c.ListOperationResult%>
<%if c.Id == Sub.JoinColumn.Id%>
<%" " -%>
<%else if c.JavaType == "LocalDateTime"%>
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
<%if IsErp%>
      <el-table-column label="操作" align="center">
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
<%end%>
    </el-table>
<%if IsErp%>
    <!-- 分页 -->
    <Pagination
      :total="total"
      v-model:page="queryParams.pageNo"
      v-model:limit="queryParams.pageSize"
      @pagination="getList"
    />
<%end%>
  </ContentWrap>
<%if IsErp%>
    <!-- 表单弹窗：添加/修改 -->
    <<%Sub.SimpleClassName%>Form ref="formRef" @success="getList" />
<%end%>
</template>
<script setup lang="ts">
import { getIntDictOptions, getStrDictOptions, getBoolDictOptions, DICT_TYPE } from '@/utils/dict'
import { dateFormatter } from '@/utils/formatTime'
<%if IsErp%>
import { isEmpty } from '@/utils/is'
<%end%>
import { <%SimpleClassName%>Api, <%Sub.SimpleClassName%> } from '@/api/<%Table.ModuleName%>/<%Table.BusinessName%>'
<%if IsErp%>
import <%Sub.SimpleClassName%>Form from './<%Sub.SimpleClassName%>Form.vue'
<%end%>

<%if IsErp%>
const { t } = useI18n() // 国际化
const message = useMessage() // 消息弹窗
<%end%>
const props = defineProps<{
  <%Sub.JoinColumn.JavaField%>?: number // <%Sub.JoinColumn.ColumnComment%>（主表的关联字段）
}>()
const loading = ref(false) // 列表的加载中
const list = ref<<%Sub.SimpleClassName%>[]>([]) // 列表的数据
<%if IsErp%>
const total = ref(0) // 列表的总页数
const queryParams = reactive({
  pageNo: 1,
  pageSize: 10,
  <%Sub.JoinColumn.JavaField%>: undefined as unknown
})

/** 监听主表的关联字段的变化，加载对应的子表数据 */
watch(
  () => props.<%Sub.JoinColumn.JavaField%>,
  (val: number) => {
    if (!val) {
      list.value = [] // 清空列表
      return
    }
    queryParams.<%Sub.JoinColumn.JavaField%> = val
    handleQuery()
  },
    { immediate: true, deep: true }
)
<%end%>

/** 查询列表 */
const getList = async () => {
  loading.value = true
  try {
<%if IsErp%>
    const data = await <%SimpleClassName%>Api.get<%Sub.SimpleClassName%>Page(queryParams)
    list.value = data.list
    total.value = data.total
<%else if Sub.Many%>
    list.value = await <%SimpleClassName%>Api.get<%Sub.SimpleClassName%>ListBy<%Sub.JoinName%>(props.<%Sub.JoinColumn.JavaField%>)
<%else%>
    const data = await <%SimpleClassName%>Api.get<%Sub.SimpleClassName%>By<%Sub.JoinName%>(props.<%Sub.JoinColumn.JavaField%>)
    if (!data) {
      return
    }
    list.value.push(data)
<%end%>
  } finally {
    loading.value = false
  }
}

<%if IsErp%>
/** 搜索按钮操作 */
const handleQuery = () => {
  queryParams.pageNo = 1
  getList()
}

/** 添加/修改操作 */
const formRef = ref()
const openForm = (type: string, id?: number) => {
  if (!props.<%Sub.JoinColumn.JavaField%>) {
    message.error('请选择一个<%Table.ClassComment%>')
    return
  }
  formRef.value.open(type, id, props.<%Sub.JoinColumn.JavaField%>)
}

/** 删除按钮操作 */
const handleDelete = async (id: number) => {
  try {
    // 删除的二次确认
    await message.delConfirm()
    // 发起删除
    await <%SimpleClassName%>Api.delete<%Sub.SimpleClassName%>(id)
    message.success(t('common.delSuccess'))
    // 刷新列表
    await getList()
  } catch {}
}

/** 批量删除<%Sub.Table.ClassComment%> */
const handleDeleteBatch = async () => {
  try {
    // 删除的二次确认
    await message.delConfirm()
    await <%SimpleClassName%>Api.delete<%Sub.SimpleClassName%>List(checkedIds.value);
    checkedIds.value = [];
    message.success(t('common.delSuccess'))
    await getList();
  } catch {}
}

const checkedIds = ref<number[]>([])
const handleRowCheckboxChange = (records: <%Sub.SimpleClassName%>[]) => {
  checkedIds.value = records.map((item) => item.id!);
}
<%end%>
<%if !IsErp%>

/** 初始化 **/
onMounted(() => {
  getList()
})
<%end%>
</script>
