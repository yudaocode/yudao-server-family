<template>
<%if Sub.Many%>
  <el-form
    ref="formRef"
    :model="formData"
    :rules="formRules"
    v-loading="formLoading"
    label-width="0px"
    :inline-message="true"
  >
    <el-table :data="formData" class="-mt-10px">
      <el-table-column label="序号" type="index" width="100" />
<%for c in Sub.Columns%>
<%if c.CreateOperation || c.UpdateOperation%>
<%if c.Id == Sub.JoinColumn.Id%>
<%" " -%>
<%else if c.HtmlType == "input" && !c.PrimaryKey%>
      <el-table-column label="<%c.ColumnComment%>" min-width="150">
        <template #default="{ row, $index }">
          <el-form-item :prop="`${$index}.<%c.JavaField%>`" :rules="formRules.<%c.JavaField%>" class="mb-0px!">
            <el-input v-model="row.<%c.JavaField%>" placeholder="请输入<%c.ColumnComment%>" />
          </el-form-item>
        </template>
      </el-table-column>
<%else if c.HtmlType == "imageUpload"%>
      <el-table-column label="<%c.ColumnComment%>" min-width="200">
        <template #default="{ row, $index }">
          <el-form-item :prop="`${$index}.<%c.JavaField%>`" :rules="formRules.<%c.JavaField%>" class="mb-0px!">
            <UploadImg v-model="row.<%c.JavaField%>" />
          </el-form-item>
        </template>
      </el-table-column>
<%else if c.HtmlType == "fileUpload"%>
      <el-table-column label="<%c.ColumnComment%>" min-width="200">
        <template #default="{ row, $index }">
          <el-form-item :prop="`${$index}.<%c.JavaField%>`" :rules="formRules.<%c.JavaField%>" class="mb-0px!">
            <UploadFile v-model="row.<%c.JavaField%>" />
          </el-form-item>
        </template>
      </el-table-column>
<%else if c.HtmlType == "editor"%>
      <el-table-column label="<%c.ColumnComment%>" min-width="400">
        <template #default="{ row, $index }">
          <el-form-item :prop="`${$index}.<%c.JavaField%>`" :rules="formRules.<%c.JavaField%>" class="mb-0px!">
            <Editor v-model="row.<%c.JavaField%>" height="150px" />
          </el-form-item>
        </template>
      </el-table-column>
<%else if c.HtmlType == "select"%>
      <el-table-column label="<%c.ColumnComment%>" min-width="150">
        <template #default="{ row, $index }">
          <el-form-item :prop="`${$index}.<%c.JavaField%>`" :rules="formRules.<%c.JavaField%>" class="mb-0px!">
            <el-select v-model="row.<%c.JavaField%>" placeholder="请选择<%c.ColumnComment%>">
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
        </template>
      </el-table-column>
<%else if c.HtmlType == "checkbox"%>
      <el-table-column label="<%c.ColumnComment%>" min-width="150">
        <template #default="{ row, $index }">
          <el-form-item :prop="`${$index}.<%c.JavaField%>`" :rules="formRules.<%c.JavaField%>" class="mb-0px!">
            <el-checkbox-group v-model="row.<%c.JavaField%>">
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
        </template>
      </el-table-column>
<%else if c.HtmlType == "radio"%>
      <el-table-column label="<%c.ColumnComment%>" min-width="150">
        <template #default="{ row, $index }">
          <el-form-item :prop="`${$index}.<%c.JavaField%>`" :rules="formRules.<%c.JavaField%>" class="mb-0px!">
            <el-radio-group v-model="row.<%c.JavaField%>">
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
        </template>
      </el-table-column>
<%else if c.HtmlType == "datetime"%>
      <el-table-column label="<%c.ColumnComment%>" min-width="150">
        <template #default="{ row, $index }">
          <el-form-item :prop="`${$index}.<%c.JavaField%>`" :rules="formRules.<%c.JavaField%>" class="mb-0px!">
            <el-date-picker
              v-model="row.<%c.JavaField%>"
              type="date"
              value-format="x"
              placeholder="选择<%c.ColumnComment%>"
            />
          </el-form-item>
        </template>
      </el-table-column>
<%else if c.HtmlType == "textarea"%>
      <el-table-column label="<%c.ColumnComment%>" min-width="200">
        <template #default="{ row, $index }">
          <el-form-item :prop="`${$index}.<%c.JavaField%>`" :rules="formRules.<%c.JavaField%>" class="mb-0px!">
            <el-input v-model="row.<%c.JavaField%>" type="textarea" placeholder="请输入<%c.ColumnComment%>" />
          </el-form-item>
        </template>
      </el-table-column>
<%end%>
<%end%>
<%end%>
      <el-table-column align="center" fixed="right" label="操作" width="60">
        <template #default="{ $index }">
          <el-button @click="handleDelete($index)" link>—</el-button>
        </template>
      </el-table-column>
    </el-table>
  </el-form>
  <el-row justify="center" class="mt-3">
    <el-button @click="handleAdd" round>+ 添加<%Sub.Table.ClassComment%></el-button>
  </el-row>
<%else%>
  <el-form
    ref="formRef"
    :model="formData"
    :rules="formRules"
    label-width="100px"
    v-loading="formLoading"
  >
<%for c in Sub.Columns%>
<%if c.CreateOperation || c.UpdateOperation%>
<%if c.Id == Sub.JoinColumn.Id%>
<%" " -%>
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
<%end%>
</template>
<script setup lang="ts">
import { getIntDictOptions, getStrDictOptions, getBoolDictOptions, DICT_TYPE } from '@/utils/dict'
import type { FormRules } from 'element-plus'
import { <%SimpleClassName%>Api } from '@/api/<%Table.ModuleName%>/<%Table.BusinessName%>'

const props = defineProps<{
  <%Sub.JoinColumn.JavaField%>?: number // <%Sub.JoinColumn.ColumnComment%>（主表的关联字段）
}>()
const formLoading = ref(false) // 表单的加载中
const formData = ref<any<%if Sub.Many%>[]<%end%>>(<%if Sub.Many%>[]<%else%>{}<%end%>)
const formRules = reactive<FormRules>({
<%for c in Sub.Columns%>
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

/** 监听主表的关联字段的变化，加载对应的子表数据 */
watch(
  () => props.<%Sub.JoinColumn.JavaField%>,
  async (val) => {
    // 1. 重置表单
<%if Sub.Many%>
    formData.value = []
<%else%>
    formData.value = {
<%for c in Sub.Columns%>
<%if c.CreateOperation || c.UpdateOperation%>
<%if c.HtmlType == "checkbox"%>
      <%c.JavaField%>: [],
<%else%>
      <%c.JavaField%>: undefined,
<%end%>
<%end%>
<%end%>
    }
<%end%>
    // 2. val 非空，则加载数据
    if (!val) {
      return;
    }
    try {
      formLoading.value = true
<%if Sub.Many%>
      formData.value = await <%SimpleClassName%>Api.get<%Sub.SimpleClassName%>ListBy<%Sub.JoinName%>(val)
<%if Sub.HasCollectionFormColumn%>
      // 多选字段：历史数据可能为 null，归一化为空数组
      formData.value.forEach((row) => {
<%for c in Sub.Columns%>
<%if c.IsCollectionFormColumn%>
<%if c.IsLongCollection%>
        row.<%c.JavaField%> = (row.<%c.JavaField%> ?? []).map(String)
<%else%>
        row.<%c.JavaField%> = row.<%c.JavaField%> ?? []
<%end%>
<%end%>
<%end%>
      })
<%end%>
<%else%>
      const data = await <%SimpleClassName%>Api.get<%Sub.SimpleClassName%>By<%Sub.JoinName%>(val)
      if (!data) {
        return
      }
      formData.value = data
<%for c in Sub.Columns%>
<%if c.IsCollectionFormColumn%>
<%if c.IsLongCollection%>
      formData.value.<%c.JavaField%> = (formData.value.<%c.JavaField%> ?? []).map(String) // 多选字段：历史数据可能为 null
<%else%>
      formData.value.<%c.JavaField%> = formData.value.<%c.JavaField%> ?? [] // 多选字段：历史数据可能为 null
<%end%>
<%end%>
<%end%>
<%end%>
    } finally {
      formLoading.value = false
    }
  },
  { immediate: true }
)
<%if Sub.Many%>

/** 新增按钮操作 */
const handleAdd = () => {
  const row = {
<%for c in Sub.Columns%>
<%if c.CreateOperation || c.UpdateOperation%>
<%if c.HtmlType == "checkbox"%>
    <%c.JavaField%>: [],
<%else%>
    <%c.JavaField%>: undefined,
<%end%>
<%end%>
<%end%>
  }
  row.<%Sub.JoinColumn.JavaField%> = props.<%Sub.JoinColumn.JavaField%> as any
  formData.value.push(row)
}

/** 删除按钮操作 */
const handleDelete = (index) => {
  formData.value.splice(index, 1)
}
<%end%>

/** 表单校验 */
const validate = () => {
  return formRef.value.validate()
}

/** 表单值 */
const getData = () => {
  return formData.value
}

defineExpose({ validate, getData })
</script>
