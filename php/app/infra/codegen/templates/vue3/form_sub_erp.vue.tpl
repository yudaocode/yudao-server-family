<?php /* form_sub_erp.vue.vm（MASTER_ERP 子表的弹窗表单）：$sub 是当前子表；关联字段行的空格同 form_sub_normal */ ?>
<template>
  <Dialog :title="dialogTitle" v-model="dialogVisible">
    <el-form
      ref="formRef"
      :model="formData"
      :rules="formRules"
      label-width="100px"
      v-loading="formLoading"
    >
<?php foreach ($sub->columns as $c): ?>
<?php if (($c->createOperation || $c->updateOperation)): ?>
<?php if ($c->id === $sub->joinColumn->id): ?>
<?= ' ' ?>
<?php elseif ((($c->htmlType === 'input') && !$c->primaryKey)): ?>
      <el-form-item label="<?= $c->columnComment ?>" prop="<?= $c->javaField ?>">
        <el-input v-model="formData.<?= $c->javaField ?>" placeholder="请输入<?= $c->columnComment ?>" />
      </el-form-item>
<?php elseif (($c->htmlType === 'imageUpload')): ?>
      <el-form-item label="<?= $c->columnComment ?>" prop="<?= $c->javaField ?>">
        <UploadImg v-model="formData.<?= $c->javaField ?>" />
      </el-form-item>
<?php elseif (($c->htmlType === 'fileUpload')): ?>
      <el-form-item label="<?= $c->columnComment ?>" prop="<?= $c->javaField ?>">
        <UploadFile v-model="formData.<?= $c->javaField ?>" />
      </el-form-item>
<?php elseif (($c->htmlType === 'editor')): ?>
      <el-form-item label="<?= $c->columnComment ?>" prop="<?= $c->javaField ?>">
        <Editor v-model="formData.<?= $c->javaField ?>" height="150px" />
      </el-form-item>
<?php elseif (($c->htmlType === 'select')): ?>
      <el-form-item label="<?= $c->columnComment ?>" prop="<?= $c->javaField ?>">
        <el-select v-model="formData.<?= $c->javaField ?>" placeholder="请选择<?= $c->columnComment ?>">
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
<?php elseif (($c->htmlType === 'checkbox')): ?>
      <el-form-item label="<?= $c->columnComment ?>" prop="<?= $c->javaField ?>">
        <el-checkbox-group v-model="formData.<?= $c->javaField ?>">
<?php if (($c->dictType !== '')): ?>
          <el-checkbox
            v-for="dict in <?= $c->dictMethod ?>(DICT_TYPE.<?= $c->dictTypeUpper ?>)"
            :key="<?php if (($c->javaType === 'Boolean')): ?>String(dict.value)<?php else: ?>dict.value<?php endif ?>"
            :label="dict.label"
            :value="dict.value"
          />
<?php else: ?>
          <el-checkbox label="请选择字典生成" />
<?php endif ?>
        </el-checkbox-group>
      </el-form-item>
<?php elseif (($c->htmlType === 'radio')): ?>
      <el-form-item label="<?= $c->columnComment ?>" prop="<?= $c->javaField ?>">
        <el-radio-group v-model="formData.<?= $c->javaField ?>">
<?php if (($c->dictType !== '')): ?>
          <el-radio
            v-for="dict in <?= $c->dictMethod ?>(DICT_TYPE.<?= $c->dictTypeUpper ?>)"
            :key="<?php if (($c->javaType === 'Boolean')): ?>String(dict.value)<?php else: ?>dict.value<?php endif ?>"
            :value="dict.value"
          >
            {{ dict.label }}
          </el-radio>
<?php else: ?>
          <el-radio value="1">请选择字典生成</el-radio>
<?php endif ?>
        </el-radio-group>
      </el-form-item>
<?php elseif (($c->htmlType === 'datetime')): ?>
      <el-form-item label="<?= $c->columnComment ?>" prop="<?= $c->javaField ?>">
        <el-date-picker
          v-model="formData.<?= $c->javaField ?>"
          type="date"
          value-format="x"
          placeholder="选择<?= $c->columnComment ?>"
        />
      </el-form-item>
<?php elseif (($c->htmlType === 'textarea')): ?>
      <el-form-item label="<?= $c->columnComment ?>" prop="<?= $c->javaField ?>">
        <el-input v-model="formData.<?= $c->javaField ?>" type="textarea" placeholder="请输入<?= $c->columnComment ?>" />
      </el-form-item>
<?php endif ?>
<?php endif ?>
<?php endforeach ?>
    </el-form>
    <template #footer>
      <el-button @click="submitForm" type="primary" :disabled="formLoading">确 定</el-button>
      <el-button @click="dialogVisible = false">取 消</el-button>
    </template>
  </Dialog>
</template>
<script setup lang="ts">
import { getIntDictOptions, getStrDictOptions, getBoolDictOptions, DICT_TYPE } from '@/utils/dict'
import { <?= $ctx->simpleClassName ?>Api, <?= $sub->simpleClassName ?> } from '@/api/<?= $ctx->table->moduleName ?>/<?= $ctx->table->businessName ?>'

const { t } = useI18n() // 国际化
const message = useMessage() // 消息弹窗

const dialogVisible = ref(false) // 弹窗的是否展示
const dialogTitle = ref('') // 弹窗的标题
const formLoading = ref(false) // 表单的加载中：1）修改时的数据加载；2）提交的按钮禁用
const formType = ref('') // 表单的类型：create - 新增；update - 修改
const formData = ref({
<?php foreach ($sub->columns as $c): ?>
<?php if (($c->createOperation || $c->updateOperation)): ?>
<?php if ($c->isLongCollection): ?>
  <?= $c->javaField ?>: [] as string[],
<?php elseif (($c->htmlType === 'checkbox')): ?>
  <?= $c->javaField ?>: [],
<?php elseif (($c->htmlType === 'fileUpload')): ?>
  <?= $c->javaField ?>: '',
<?php else: ?>
  <?= $c->javaField ?>: undefined,
<?php endif ?>
<?php endif ?>
<?php endforeach ?>
})
const formRules = reactive({
<?php foreach ($sub->columns as $c): ?>
<?php if ((($c->createOperation || $c->updateOperation) && !$c->nullable && !$c->primaryKey)): ?>
<?php if ($c->isCollection): ?>
  <?= $c->javaField ?>: [{ required: true, type: 'array', message: '<?= $c->columnComment ?>不能为空', trigger: 'change' }],
<?php else: ?>
  <?= $c->javaField ?>: [{ required: true, message: '<?= $c->columnComment ?>不能为空', trigger: <?php if (($c->htmlType === 'select')): ?>'change'<?php else: ?>'blur'<?php endif ?> }],
<?php endif ?>
<?php endif ?>
<?php endforeach ?>
})
const formRef = ref() // 表单 Ref

/** 打开弹窗 */
const open = async (type: string, id?: number, <?= $sub->joinColumn->javaField ?>?: number) => {
  dialogVisible.value = true
  dialogTitle.value = t('action.' + type)
  formType.value = type
  resetForm()
  formData.value.<?= $sub->joinColumn->javaField ?> = <?= $sub->joinColumn->javaField ?>  as any
  // 修改时，设置数据
  if (id) {
    formLoading.value = true
    try {
      formData.value = await <?= $ctx->simpleClassName ?>Api.get<?= $sub->simpleClassName ?>(id)
<?php foreach ($sub->columns as $c): ?>
<?php if ($c->isCollectionFormColumn): ?>
<?php if ($c->isLongCollection): ?>
      formData.value.<?= $c->javaField ?> = (formData.value.<?= $c->javaField ?> ?? []).map(String) // 多选字段：历史数据可能为 null
<?php else: ?>
      formData.value.<?= $c->javaField ?> = formData.value.<?= $c->javaField ?> ?? [] // 多选字段：历史数据可能为 null
<?php endif ?>
<?php endif ?>
<?php endforeach ?>
    } finally {
      formLoading.value = false
    }
  }
}
defineExpose({ open }) // 提供 open 方法，用于打开弹窗

/** 提交表单 */
const emit = defineEmits(['success']) // 定义 success 事件，用于操作成功后的回调
const submitForm = async () => {
  // 校验表单
  await formRef.value.validate()
  // 提交请求
  formLoading.value = true
  try {
    const data = formData.value as unknown as <?= $sub->simpleClassName ?><?= "\n" ?>
    if (formType.value === 'create') {
      await <?= $ctx->simpleClassName ?>Api.create<?= $sub->simpleClassName ?>(data)
      message.success(t('common.createSuccess'))
    } else {
      await <?= $ctx->simpleClassName ?>Api.update<?= $sub->simpleClassName ?>(data)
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
<?php foreach ($sub->columns as $c): ?>
<?php if (($c->createOperation || $c->updateOperation)): ?>
<?php if (($c->htmlType === 'checkbox')): ?>
    <?= $c->javaField ?>: [],
<?php elseif (($c->htmlType === 'fileUpload')): ?>
    <?= $c->javaField ?>: '',
<?php else: ?>
    <?= $c->javaField ?>: undefined,
<?php endif ?>
<?php endif ?>
<?php endforeach ?>
  }
  formRef.value?.resetFields()
}
</script>