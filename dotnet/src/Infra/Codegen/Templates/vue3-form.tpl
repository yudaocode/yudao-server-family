<template>
  <Dialog :title="dialogTitle" v-model="dialogVisible">
    <el-form
      ref="formRef"
      :model="formData"
      :rules="formRules"
      label-width="100px"
      v-loading="formLoading"
    >
<%for c in Columns%>
    <%if c.CreateOperation || c.UpdateOperation%>
<%if IsTree && c.Id == TreeParentColumn.Id%>
      <el-form-item label="<%c.ColumnComment%>" prop="<%c.JavaField%>">
        <el-tree-select
          v-model="formData.<%c.JavaField%>"
          :data="<%ClassNameVar%>Tree"
<%if TreeNameColumn.JavaField == "name"%>
          :props="defaultProps"
<%else%>
          :props="{...defaultProps, label: '<%TreeNameColumn.JavaField%>'}"
<%end%>
          check-strictly
          default-expand-all
          placeholder="请选择<%c.ColumnComment%>"
        />
      </el-form-item>
        <%else if c.HtmlType == "input" && !c.PrimaryKey%>
      <el-form-item label="<%c.ColumnComment%>" prop="<%c.JavaField%>">
        <el-input v-model="formData.<%c.JavaField%>" placeholder="请输入<%c.ColumnComment%>" />
      </el-form-item>
        <%else if c.HtmlType == "imageUpload"%>
      <el-form-item label="<%c.ColumnComment%>" prop="<%c.JavaField%>">
        <UploadImg v-model="formData.<%c.JavaField%>" />
      </el-form-item>
        <%else if c.HtmlType == "fileUpload"%>
      <el-form-item label="<%c.ColumnComment%>" prop="<%c.JavaField%>">
        <UploadFile v-model="formData.<%c.JavaField%>" />
      </el-form-item>
        <%else if c.HtmlType == "editor"%>
      <el-form-item label="<%c.ColumnComment%>" prop="<%c.JavaField%>">
        <Editor v-model="formData.<%c.JavaField%>" height="150px" />
      </el-form-item>
        <%else if c.HtmlType == "select"%>
      <el-form-item label="<%c.ColumnComment%>" prop="<%c.JavaField%>">
        <el-select v-model="formData.<%c.JavaField%>" placeholder="请选择<%c.ColumnComment%>">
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
        <%else if c.HtmlType == "checkbox"%>
      <el-form-item label="<%c.ColumnComment%>" prop="<%c.JavaField%>">
        <el-checkbox-group v-model="formData.<%c.JavaField%>">
                <%if c.DictType != ""%>
          <el-checkbox
            v-for="dict in <%c.DictMethod%>(DICT_TYPE.<%c.DictTypeUpper%>)"
            :key="<%if c.JavaType == "Boolean"%>String(dict.value)<%else%>dict.value<%end%>"
            :label="dict.label"
            :value="dict.value"
          />
                <%else%>
          <el-checkbox label="请选择字典生成" />
                <%end%>
        </el-checkbox-group>
      </el-form-item>
        <%else if c.HtmlType == "radio"%>
      <el-form-item label="<%c.ColumnComment%>" prop="<%c.JavaField%>">
        <el-radio-group v-model="formData.<%c.JavaField%>">
                <%if c.DictType != ""%>
          <el-radio
            v-for="dict in <%c.DictMethod%>(DICT_TYPE.<%c.DictTypeUpper%>)"
            :key="<%if c.JavaType == "Boolean"%>String(dict.value)<%else%>dict.value<%end%>"
            :value="dict.value"
          >
            {{ dict.label }}
          </el-radio>
                <%else%>
          <el-radio value="1">请选择字典生成</el-radio>
                <%end%>
        </el-radio-group>
      </el-form-item>
        <%else if c.HtmlType == "datetime"%>
      <el-form-item label="<%c.ColumnComment%>" prop="<%c.JavaField%>">
        <el-date-picker
          v-model="formData.<%c.JavaField%>"
          type="date"
          value-format="x"
          placeholder="选择<%c.ColumnComment%>"
        />
      </el-form-item>
        <%else if c.HtmlType == "textarea"%>
      <el-form-item label="<%c.ColumnComment%>" prop="<%c.JavaField%>">
        <el-input v-model="formData.<%c.JavaField%>" type="textarea" placeholder="请输入<%c.ColumnComment%>" />
      </el-form-item>
        <%end%>
    <%end%>
<%end%>
    </el-form>
<%if MergesSubs%>
    <!-- 子表的表单 -->
    <el-tabs v-model="subTabsName">
<%for s in Subs%>
      <el-tab-pane label="<%s.Table.ClassComment%>" name="<%s.ClassNameVar%>">
        <<%s.SimpleClassName%>Form ref="<%s.ClassNameVar%>FormRef" :<%s.JoinStrikeCase%>="formData.id" />
      </el-tab-pane>
<%end%>
    </el-tabs>
<%end%>
    <template #footer>
      <el-button @click="submitForm" type="primary" :disabled="formLoading">确 定</el-button>
      <el-button @click="dialogVisible = false">取 消</el-button>
    </template>
  </Dialog>
</template>
<script setup lang="ts">
import { getIntDictOptions, getStrDictOptions, getBoolDictOptions, DICT_TYPE } from '@/utils/dict'
import { <%SimpleClassName%>Api, <%SimpleClassName%> } from '@/api/<%Table.ModuleName%>/<%Table.BusinessName%>'
<%if IsTree%>
import { defaultProps, handleTree } from '@/utils/tree'
<%end%>
<%if MergesSubs%>
<%for s in Subs%>
import <%s.SimpleClassName%>Form from './components/<%s.SimpleClassName%>Form.vue'
<%end%>
<%end%>

/** <%Table.ClassComment%> 表单 */
defineOptions({ name: '<%SimpleClassName%>Form' })

const { t } = useI18n() // 国际化
const message = useMessage() // 消息弹窗

const dialogVisible = ref(false) // 弹窗的是否展示
const dialogTitle = ref('') // 弹窗的标题
const formLoading = ref(false) // 表单的加载中：1）修改时的数据加载；2）提交的按钮禁用
const formType = ref('') // 表单的类型：create - 新增；update - 修改
const formData = ref({
<%for c in Columns%>
    <%if c.CreateOperation || c.UpdateOperation%>
      <%if c.IsLongCollection%>
  <%c.JavaField%>: [] as string[],
      <%else if c.HtmlType == "checkbox"%>
  <%c.JavaField%>: [],
      <%else if c.HtmlType == "fileUpload"%>
  <%c.JavaField%>: '',
      <%else%>
  <%c.JavaField%>: undefined,
      <%end%>
    <%end%>
<%end%>
})
const formRules = reactive({
<%for c in Columns%>
    <%if (c.CreateOperation || c.UpdateOperation) && !c.Nullable && !c.PrimaryKey%>
        <%if c.IsCollection%>
  <%c.JavaField%>: [{ required: true, type: 'array', message: '<%c.ColumnComment%>不能为空', trigger: 'change' }],
        <%else%>
  <%c.JavaField%>: [{ required: true, message: '<%c.ColumnComment%>不能为空', trigger: <%if c.HtmlType == "select"%>'change'<%else%>'blur'<%end%> }],
        <%end%>
    <%end%>
<%end%>
})
const formRef = ref() // 表单 Ref
<%if IsTree%>
const <%ClassNameVar%>Tree = ref() // 树形结构
<%end%>
<%if MergesSubs && HasSubs%>

/** 子表的表单 */
const subTabsName = ref('<%Subs[0].ClassNameVar%>')
<%for s in Subs%>
const <%s.ClassNameVar%>FormRef = ref()
<%end%>
<%end%>

/** 打开弹窗 */
const open = async (type: string, id?: number) => {
  dialogVisible.value = true
  dialogTitle.value = t('action.' + type)
  formType.value = type
  resetForm()
  // 修改时，设置数据
  if (id) {
    formLoading.value = true
    try {
      formData.value = await <%SimpleClassName%>Api.get<%SimpleClassName%>(id)
<%for c in Columns%>
<%if c.IsCollectionFormColumn%>
<%if c.IsLongCollection%>
      formData.value.<%c.JavaField%> = (formData.value.<%c.JavaField%> ?? []).map(String) // 多选字段：历史数据可能为 null
<%else%>
      formData.value.<%c.JavaField%> = formData.value.<%c.JavaField%> ?? [] // 多选字段：历史数据可能为 null
<%end%>
<%end%>
<%end%>
    } finally {
      formLoading.value = false
    }
  }
<%if IsTree%>
  await get<%SimpleClassName%>Tree()
<%end%>
}
defineExpose({ open }) // 提供 open 方法，用于打开弹窗

/** 提交表单 */
const emit = defineEmits(['success']) // 定义 success 事件，用于操作成功后的回调
const submitForm = async () => {
  // 校验表单
  await formRef.value.validate()
<%if MergesSubs && HasSubs%>
  // 校验子表单
<%for s in Subs%>
  try {
    await <%s.ClassNameVar%>FormRef.value.validate()
  } catch (e) {
    subTabsName.value = '<%s.ClassNameVar%>'
    return
  }
<%end%>
<%end%>
  // 提交请求
  formLoading.value = true
  try {
    const data = formData.value as unknown as <%SimpleClassName%>
<%if MergesSubs && HasSubs%>
    // 拼接子表的数据
<%for s in Subs%>
    data.<%s.FieldName%> = <%s.ClassNameVar%>FormRef.value.getData()
<%end%>
<%end%>
    if (formType.value === 'create') {
      await <%SimpleClassName%>Api.create<%SimpleClassName%>(data)
      message.success(t('common.createSuccess'))
    } else {
      await <%SimpleClassName%>Api.update<%SimpleClassName%>(data)
      message.success(t('common.updateSuccess'))
    }
    dialogVisible.value = false
    // 发送操作成功的事件
    emit('success')
  } finally {
    formLoading.value = false
  }
}

/** 重置表单 */
const resetForm = () => {
  formData.value = {
<%for c in Columns%>
  <%if c.CreateOperation || c.UpdateOperation%>
      <%if c.HtmlType == "checkbox"%>
    <%c.JavaField%>: [],
      <%else if c.HtmlType == "fileUpload"%>
    <%c.JavaField%>: '',
      <%else%>
    <%c.JavaField%>: undefined,
      <%end%>
  <%end%>
<%end%>
  }
  formRef.value?.resetFields()
}
<%if IsTree%>

/** 获得<%Table.ClassComment%>树 */
const get<%SimpleClassName%>Tree = async () => {
  <%ClassNameVar%>Tree.value = []
  const data = await <%SimpleClassName%>Api.get<%SimpleClassName%>List()
  const root: Tree = { id: 0, name: '顶级<%Table.ClassComment%>', children: [] }
  root.children = handleTree(data, 'id', '<%TreeParentColumn.JavaField%>')
  <%ClassNameVar%>Tree.value.push(root)
}
<%end%>
</script>