/** codegen/vue3_vben：保留 Velocity 指令行处理后的缩进与换行。 */
import type { GenColumn, GenContext } from '../engine/engine.js';
import { lines } from './templates-vue3.js';

function column(c: GenColumn): string {
  const renderer = c.javaType === 'LocalDateTime' ? 'renderDate(text)' : c.dictType ? `renderDict(text, DICT_TYPE.${c.dictTypeUpper})` : '';
  return lines(
    '  {',
    `    title: '${c.columnComment}',`,
    `    dataIndex: '${c.javaField}',`,
    `    width: ${renderer ? 180 : 160},`,
    ...(renderer ? ['    customRender: ({ text }) => {', `      return useRender.${renderer}`, '    },'] : []),
    '  },',
  );
}

type Operation = 'search' | 'create' | 'update';

function component(c: GenColumn, operation: Operation, dictMethod: string): string {
  const search = operation === 'search';
  if (c.htmlType === 'input') {
    return lines("    component: 'Input',");
  }
  if (c.htmlType === 'select' || c.htmlType === 'radio' || (!search && c.htmlType === 'checkbox')) {
    const name = { select: 'Select', radio: 'RadioButtonGroup', checkbox: 'Checkbox' }[c.htmlType];
    const indent = operation === 'update' ? '      ' : '        ';
    const options = c.dictType ? ` getDictOptions(DICT_TYPE.${c.dictTypeUpper}, '${dictMethod}')` : search ? ' []' : '[]';
    return lines(`    component: '${name}',`, '    componentProps: {', `${indent}options:${options},`, '    },');
  }
  if (c.htmlType === 'datetime') {
    return lines(
      `    component: '${search ? 'RangePicker' : 'DatePicker'}',`,
      '    componentProps: {',
      '      showTime: true,',
      "      format: 'YYYY-MM-DD HH:mm:ss',",
      `      valueFormat: '${search ? 'YYYY-MM-DD HH:mm:ss' : 'x'}',`,
      ...(search ? ['      allowClear: true,'] : []),
      '    },',
    );
  }
  if (!search) {
    if (c.htmlType === 'imageUpload' || c.htmlType === 'fileUpload') {
      return lines(
        "    component: 'FileUpload',",
        '    componentProps: {',
        `      fileType: '${c.htmlType === 'imageUpload' ? 'image' : 'file'}',`,
        '      maxCount: 1,',
        '    },',
      );
    }
    if (c.htmlType === 'editor') {
      return lines("    component: 'Editor',");
    }
    if (c.htmlType === 'textarea') {
      return lines("    component: 'InputTextArea',");
    }
  }
  return '';
}

export function dataTemplate(ctx: GenContext): string {
  let code = lines(
    "import type {BasicColumn, FormSchema} from '@/components/Table'",
    "import {useRender} from '@/components/Table'",
    "import {DICT_TYPE, getDictOptions} from '@/utils/dict'",
    '',
    'export const columns: BasicColumn[] = [',
  );
  code += ctx.columns.filter((c) => c.listOperationResult).map(column).join('') + ']';
  // Velocity 的 $dictMethod 仅在以下 Java 类型上赋值，其余沿用前一次绑定。
  let dictMethod = '$dictMethod';
  for (const operation of ['search', 'create', 'update'] as const) {
    const search = operation === 'search';
    const field = search ? 'listOperation' : operation === 'create' ? 'createOperation' : 'updateOperation';
    code += lines('', '', `export const ${operation}FormSchema: FormSchema[] = [`);
    if (!search) {
      code += lines('  {', "    label: '编号',", "    field: 'id',", '    show: false,', "    component: 'Input',", '  },');
    }
    for (const c of ctx.columns) {
      if (!c[field]) {
        continue;
      }
      if (['Integer', 'Long', 'Byte', 'Short'].includes(c.javaType)) {
        dictMethod = 'number';
      } else if (c.javaType === 'String') {
        dictMethod = 'string';
      } else if (c.javaType === 'Boolean') {
        dictMethod = 'boolean';
      }
      if (!search && c.primaryKey) {
        continue;
      }
      code += lines('  {', `    label: '${c.columnComment}',`, `    field: '${c.javaField}',`);
      if (!search && !c.nullable) {
        code += lines('    required: true,');
      }
      code += component(c, operation, dictMethod);
      if (search) {
        code += lines('    colProps: { span: 8 },');
      }
      code += lines('  },');
    }
    code += ']';
  }
  return code;
}

export function indexTemplate(ctx: GenContext): string {
  return `<script lang="ts" setup>
import ${ctx.simpleClassName}Modal from './${ctx.simpleClassName}Modal.vue'
import { columns, searchFormSchema } from './${ctx.classNameVar}.data'
import { ref } from 'vue'
import { useI18n } from '@/hooks/web/useI18n'
import { useMessage } from '@/hooks/web/useMessage'
import { useModal } from '@/components/Modal'
import { IconEnum } from '@/enums/appEnum'
import { BasicTable, TableAction, useTable } from '@/components/Table'
import {
  delete${ctx.simpleClassName},
  export${ctx.simpleClassName},
  get${ctx.simpleClassName}Page,
} from '@/api/${ctx.table.moduleName}/${ctx.table.businessName}'

defineOptions({ name: '${ctx.table.className}' })

const { t } = useI18n()
const { createConfirm, createMessage } = useMessage()
const [registerModal, { openModal }] = useModal()

const [registerTable, { getForm, reload }] = useTable({
  title: '${ctx.table.classComment}列表',
  api: get${ctx.simpleClassName}Page,
    columns,
    formConfig: { labelWidth: 120, schemas: searchFormSchema },
    useSearchForm: true,
    showTableSetting: true,
    actionColumn: {
      width: 140,
      title: t('common.action'),
      dataIndex: 'action',
      fixed: 'right',
    },
})

function handleCreate() {
  openModal(true, { isUpdate: false })
}

function handleEdit(record: Recordable) {
  openModal(true, { record, isUpdate: true })
}

async function handleExport() {
  createConfirm({
    title: t('common.exportTitle'),
    iconType: 'warning',
    content: t('common.exportMessage'),
    async onOk() {
      await export${ctx.simpleClassName}(getForm().getFieldsValue())
      createMessage.success(t('common.exportSuccessText'))
    },
  })
}

async function handleDelete(record: Recordable) {
  await delete${ctx.simpleClassName}(record.id)
  createMessage.success(t('common.delSuccessText'))
  reload()
}
</script>
<template>
  <div>
    <BasicTable @register="registerTable">
      <template #toolbar>
        <a-button type="primary" v-auth="['${ctx.permissionPrefix}:create']" :preIcon="IconEnum.ADD" @click="handleCreate">
          {{ t('action.create') }}
        </a-button>
        <a-button v-auth="['${ctx.permissionPrefix}:export']" :preIcon="IconEnum.EXPORT" @click="handleExport">
          {{ t('action.export') }}
        </a-button>
      </template>
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'action'">
          <TableAction
            :actions="[
              { icon: IconEnum.EDIT, label: t('action.edit'), auth: '${ctx.permissionPrefix}:update', onClick: handleEdit.bind(null, record) },
              {
                icon: IconEnum.DELETE,
                danger: true,
                label: t('action.delete'),
                auth: '${ctx.permissionPrefix}:delete',
                popConfirm: {
                  title: t('common.delMessage'),
                  placement: 'left',
                  confirm: handleDelete.bind(null, record),
                },
              },
            ]"
          />
        </template>
      </template>
    </BasicTable>
    <${ctx.simpleClassName}Modal @register="registerModal" @success="reload()" />
  </div>
</template>
`;
}

export function formTemplate(ctx: GenContext): string {
  return `<script lang="ts" setup>
import { ref, unref } from 'vue'
import { createFormSchema, updateFormSchema } from './${ctx.classNameVar}.data'
import { useI18n } from '@/hooks/web/useI18n'
import { useMessage } from '@/hooks/web/useMessage'
import { BasicForm, useForm } from '@/components/Form'
import { BasicModal, useModalInner } from '@/components/Modal'
import { create${ctx.simpleClassName}, get${ctx.simpleClassName}, update${ctx.simpleClassName} } from '@/api/${ctx.table.moduleName}/${ctx.table.businessName}'

defineOptions({ name: '${ctx.table.className}Modal' })

const emit = defineEmits(['success', 'register'])

const { t } = useI18n()
const { createMessage } = useMessage()
const isUpdate = ref(true)

const [registerForm, { setFieldsValue, resetFields, resetSchema, validate }] = useForm({
  labelWidth: 120,
  baseColProps: { span: 24 },
  schemas: createFormSchema,
  showActionButtonGroup: false,
  actionColOptions: { span: 23 },
})

const [registerModal, { setModalProps, closeModal }] = useModalInner(async (data) => {
  resetFields()
  setModalProps({ confirmLoading: false })
  isUpdate.value = !!data?.isUpdate
  if (unref(isUpdate)) {
    resetSchema(updateFormSchema)
    const res = await get${ctx.simpleClassName}(data.record.id)
    setFieldsValue({ ...res })
  }
})

async function handleSubmit() {
  try {
    const values = await validate()
    setModalProps({ confirmLoading: true })
    if (unref(isUpdate))
      await update${ctx.simpleClassName}(values)
    else
      await create${ctx.simpleClassName}(values)

    closeModal()
    emit('success')
    createMessage.success(t('common.saveSuccessText'))
  } finally {
    setModalProps({ confirmLoading: false })
  }
}
</script>
<template>
  <BasicModal v-bind="$attrs" :title="isUpdate ? t('action.edit') : t('action.create')" @register="registerModal" @ok="handleSubmit">
    <BasicForm @register="registerForm" />
  </BasicModal>
</template>`;
}

export function apiTemplate(ctx: GenContext): string {
  return `import { defHttp } from '@/utils/http/axios'

// 查询${ctx.table.classComment}列表
export function get${ctx.simpleClassName}Page(params) {
  return defHttp.get({ url: '${ctx.baseUrl}/page', params })
}

// 查询${ctx.table.classComment}详情
export function get${ctx.simpleClassName}(id: number) {
  return defHttp.get({ url: \`${ctx.baseUrl}/get?id=\${id}\` })
}

// 新增${ctx.table.classComment}
export function create${ctx.simpleClassName}(data) {
  return defHttp.post({ url: '${ctx.baseUrl}/create', data })
}

// 修改${ctx.table.classComment}
export function update${ctx.simpleClassName}(data) {
  return defHttp.put({ url: '${ctx.baseUrl}/update', data })
}

// 删除${ctx.table.classComment}
export function delete${ctx.simpleClassName}(id: number) {
  return defHttp.delete({ url: \`${ctx.baseUrl}/delete?id=\${id}\` })
}

// 导出${ctx.table.classComment} Excel
export function export${ctx.simpleClassName}(params) {
  return defHttp.download({ url: '${ctx.baseUrl}/export-excel', params }, '${ctx.table.classComment}.xls')
}
`;
}
