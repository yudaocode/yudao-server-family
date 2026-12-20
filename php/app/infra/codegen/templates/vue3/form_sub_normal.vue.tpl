<?php /* form_sub_normal.vue.vm（MASTER_NORMAL；MASTER_INNER 的 form_sub_inner.vue.vm 直接引用它）：$sub 是当前子表 */ ?>
<?php /* 关联字段那一行「#if (...) ## 注释」在条件成立时输出 `)` 与 `##` 之间的一个空格，接到下一段输出上 */ ?>
<template>
<?php if ($sub->many): ?>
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
<?php foreach ($sub->columns as $c): ?>
<?php if (($c->createOperation || $c->updateOperation)): ?>
<?php if ($c->id === $sub->joinColumn->id): ?>
<?= ' ' ?>
<?php elseif ((($c->htmlType === 'input') && !$c->primaryKey)): ?>
      <el-table-column label="<?= $c->columnComment ?>" min-width="150">
        <template #default="{ row, $index }">
          <el-form-item :prop="`${$index}.<?= $c->javaField ?>`" :rules="formRules.<?= $c->javaField ?>" class="mb-0px!">
            <el-input v-model="row.<?= $c->javaField ?>" placeholder="请输入<?= $c->columnComment ?>" />
          </el-form-item>
        </template>
      </el-table-column>
<?php elseif (($c->htmlType === 'imageUpload')): ?>
      <el-table-column label="<?= $c->columnComment ?>" min-width="200">
        <template #default="{ row, $index }">
          <el-form-item :prop="`${$index}.<?= $c->javaField ?>`" :rules="formRules.<?= $c->javaField ?>" class="mb-0px!">
            <UploadImg v-model="row.<?= $c->javaField ?>" />
          </el-form-item>
        </template>
      </el-table-column>
<?php elseif (($c->htmlType === 'fileUpload')): ?>
      <el-table-column label="<?= $c->columnComment ?>" min-width="200">
        <template #default="{ row, $index }">
          <el-form-item :prop="`${$index}.<?= $c->javaField ?>`" :rules="formRules.<?= $c->javaField ?>" class="mb-0px!">
            <UploadFile v-model="row.<?= $c->javaField ?>" />
          </el-form-item>
        </template>
      </el-table-column>
<?php elseif (($c->htmlType === 'editor')): ?>
      <el-table-column label="<?= $c->columnComment ?>" min-width="400">
        <template #default="{ row, $index }">
          <el-form-item :prop="`${$index}.<?= $c->javaField ?>`" :rules="formRules.<?= $c->javaField ?>" class="mb-0px!">
            <Editor v-model="row.<?= $c->javaField ?>" height="150px" />
          </el-form-item>
        </template>
      </el-table-column>
<?php elseif (($c->htmlType === 'select')): ?>
      <el-table-column label="<?= $c->columnComment ?>" min-width="150">
        <template #default="{ row, $index }">
          <el-form-item :prop="`${$index}.<?= $c->javaField ?>`" :rules="formRules.<?= $c->javaField ?>" class="mb-0px!">
            <el-select v-model="row.<?= $c->javaField ?>" placeholder="请选择<?= $c->columnComment ?>">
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
        </template>
      </el-table-column>
<?php elseif (($c->htmlType === 'checkbox')): ?>
      <el-table-column label="<?= $c->columnComment ?>" min-width="150">
        <template #default="{ row, $index }">
          <el-form-item :prop="`${$index}.<?= $c->javaField ?>`" :rules="formRules.<?= $c->javaField ?>" class="mb-0px!">
            <el-checkbox-group v-model="row.<?= $c->javaField ?>">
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
        </template>
      </el-table-column>
<?php elseif (($c->htmlType === 'radio')): ?>
      <el-table-column label="<?= $c->columnComment ?>" min-width="150">
        <template #default="{ row, $index }">
          <el-form-item :prop="`${$index}.<?= $c->javaField ?>`" :rules="formRules.<?= $c->javaField ?>" class="mb-0px!">
            <el-radio-group v-model="row.<?= $c->javaField ?>">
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
        </template>
      </el-table-column>
<?php elseif (($c->htmlType === 'datetime')): ?>
      <el-table-column label="<?= $c->columnComment ?>" min-width="150">
        <template #default="{ row, $index }">
          <el-form-item :prop="`${$index}.<?= $c->javaField ?>`" :rules="formRules.<?= $c->javaField ?>" class="mb-0px!">
            <el-date-picker
              v-model="row.<?= $c->javaField ?>"
              type="date"
              value-format="x"
              placeholder="选择<?= $c->columnComment ?>"
            />
          </el-form-item>
        </template>
      </el-table-column>
<?php elseif (($c->htmlType === 'textarea')): ?>
      <el-table-column label="<?= $c->columnComment ?>" min-width="200">
        <template #default="{ row, $index }">
          <el-form-item :prop="`${$index}.<?= $c->javaField ?>`" :rules="formRules.<?= $c->javaField ?>" class="mb-0px!">
            <el-input v-model="row.<?= $c->javaField ?>" type="textarea" placeholder="请输入<?= $c->columnComment ?>" />
          </el-form-item>
        </template>
      </el-table-column>
<?php endif ?>
<?php endif ?>
<?php endforeach ?>
      <el-table-column align="center" fixed="right" label="操作" width="60">
        <template #default="{ $index }">
          <el-button @click="handleDelete($index)" link>—</el-button>
        </template>
      </el-table-column>
    </el-table>
  </el-form>
  <el-row justify="center" class="mt-3">
    <el-button @click="handleAdd" round>+ 添加<?= $sub->table->classComment ?></el-button>
  </el-row>
<?php else: ?>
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
<?php endif ?>
</template>
<script setup lang="ts">
import { getIntDictOptions, getStrDictOptions, getBoolDictOptions, DICT_TYPE } from '@/utils/dict'
import type { FormRules } from 'element-plus'
import { <?= $ctx->simpleClassName ?>Api } from '@/api/<?= $ctx->table->moduleName ?>/<?= $ctx->table->businessName ?>'

const props = defineProps<{
  <?= $sub->joinColumn->javaField ?>?: number // <?= $sub->joinColumn->columnComment ?>（主表的关联字段）
}>()
const formLoading = ref(false) // 表单的加载中
const formData = ref<any<?php if ($sub->many): ?>[]<?php endif ?>>(<?php if ($sub->many): ?>[]<?php else: ?>{}<?php endif ?>)
const formRules = reactive<FormRules>({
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

/** 监听主表的关联字段的变化，加载对应的子表数据 */
watch(
  () => props.<?= $sub->joinColumn->javaField ?>,
  async (val) => {
    // 1. 重置表单
<?php if ($sub->many): ?>
    formData.value = []
<?php else: ?>
    formData.value = {
<?php foreach ($sub->columns as $c): ?>
<?php if (($c->createOperation || $c->updateOperation)): ?>
<?php if (($c->htmlType === 'checkbox')): ?>
      <?= $c->javaField ?>: [],
<?php else: ?>
      <?= $c->javaField ?>: undefined,
<?php endif ?>
<?php endif ?>
<?php endforeach ?>
    }
<?php endif ?>
    // 2. val 非空，则加载数据
    if (!val) {
      return;
    }
    try {
      formLoading.value = true
<?php if ($sub->many): ?>
      formData.value = await <?= $ctx->simpleClassName ?>Api.get<?= $sub->simpleClassName ?>ListBy<?= $sub->joinName ?>(val)
<?php if (array_filter($sub->columns, static fn($c): bool => $c->isCollectionFormColumn) !== []): ?>
      // 多选字段：历史数据可能为 null，归一化为空数组
      formData.value.forEach((row) => {
<?php foreach ($sub->columns as $c): ?>
<?php if ($c->isCollectionFormColumn): ?>
<?php if ($c->isLongCollection): ?>
        row.<?= $c->javaField ?> = (row.<?= $c->javaField ?> ?? []).map(String)
<?php else: ?>
        row.<?= $c->javaField ?> = row.<?= $c->javaField ?> ?? []
<?php endif ?>
<?php endif ?>
<?php endforeach ?>
      })
<?php endif ?>
<?php else: ?>
      const data = await <?= $ctx->simpleClassName ?>Api.get<?= $sub->simpleClassName ?>By<?= $sub->joinName ?>(val)
      if (!data) {
        return
      }
      formData.value = data
<?php foreach ($sub->columns as $c): ?>
<?php if ($c->isCollectionFormColumn): ?>
<?php if ($c->isLongCollection): ?>
      formData.value.<?= $c->javaField ?> = (formData.value.<?= $c->javaField ?> ?? []).map(String) // 多选字段：历史数据可能为 null
<?php else: ?>
      formData.value.<?= $c->javaField ?> = formData.value.<?= $c->javaField ?> ?? [] // 多选字段：历史数据可能为 null
<?php endif ?>
<?php endif ?>
<?php endforeach ?>
<?php endif ?>
    } finally {
      formLoading.value = false
    }
  },
  { immediate: true }
)
<?php if ($sub->many): ?>

/** 新增按钮操作 */
const handleAdd = () => {
  const row = {
<?php foreach ($sub->columns as $c): ?>
<?php if (($c->createOperation || $c->updateOperation)): ?>
<?php if (($c->htmlType === 'checkbox')): ?>
    <?= $c->javaField ?>: [],
<?php else: ?>
    <?= $c->javaField ?>: undefined,
<?php endif ?>
<?php endif ?>
<?php endforeach ?>
  }
  row.<?= $sub->joinColumn->javaField ?> = props.<?= $sub->joinColumn->javaField ?> as any
  formData.value.push(row)
}

/** 删除按钮操作 */
const handleDelete = (index) => {
  formData.value.splice(index, 1)
}
<?php endif ?>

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