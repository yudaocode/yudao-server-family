/**
 * codegen/vue3/views/components 的子表组件模板：form_sub_normal.vue.vm、form_sub_erp.vue.vm、list_sub_erp.vue.vm，主子表的
 * 内嵌模式（MASTER_INNER）的 form_sub_inner.vue.vm、list_sub_inner.vue.vm 只是 `#parse` 前两者。输出 Velocity 吞掉指令行
 * 之后的文本，缩进与空白照原模板。
 *
 * 关联字段那一行 `#if ( $column.id == $subJoinColumn.id) ## 特殊：忽略主子表的 join 字段，不用填写`：Velocity 在条件成立
 * 时输出 `)` 与 `##` 之间的一个空格（行尾的注释吞掉换行），接到下一段输出上，所以关联字段（新增、修改字段，列表里是展示字段）
 * 在组件里不生成控件，但后一个控件的行首多一个空格。该字符与 Java 实跑逐字节一致（见 master-golden.json）。
 */
import { CodegenTemplateType } from '../../enums/codegen-template-type.js';
import type { GenColumn, GenContext, GenSub } from '../engine/engine.js';
import { dictKey, formItem, lines } from './templates-vue3.js';

/** 关联字段那一行吞不掉的空格（见文件头）。 */
const JOIN_SPACE = ' ';

function isFormColumn(column: GenColumn): boolean {
  return column.createOperation || column.updateOperation;
}

/** 字典选项：`indent` 是 `<el-option` 的缩进。 */
function options(column: GenColumn, tag: 'el-option' | 'el-checkbox' | 'el-radio', indent: string, radioLayout: 'table' | 'form'): string {
  if (column.dictType === '') {
    if (tag === 'el-option') {
      return lines(`${indent}<el-option label="请选择字典生成" value="" />`);
    }
    return tag === 'el-checkbox' ? lines(`${indent}<el-checkbox label="请选择字典生成" />`) : lines(`${indent}<el-radio value="1">请选择字典生成</el-radio>`);
  }
  const head = [`${indent}<${tag}`, `${indent}  v-for="dict in ${column.dictMethod}(DICT_TYPE.${column.dictTypeUpper})"`, `${indent}  :key="${dictKey(column)}"`];
  if (tag !== 'el-radio') {
    return lines(...head, `${indent}  :label="dict.label"`, `${indent}  :value="dict.value"`, `${indent}/>`);
  }
  // el-radio：一对多（表格）里 `>` 与标签顺着缩进，一对一（表单）里 `>` 缩进多两格、标签与它对齐（照原模板）
  return radioLayout === 'table'
    ? lines(...head, `${indent}  :value="dict.value"`, `${indent}>`, `${indent}  {{ dict.label }}`, `${indent}</el-radio>`)
    : lines(...head, `${indent}  :value="dict.value"`, `${indent}  >`, `${indent}  {{ dict.label }}`, `${indent}</el-radio>`);
}

/** 一对多：子表单元格（`$index` 在 Velocity 里是未定义的引用，原样输出）。 */
function tableCell(column: GenColumn): string {
  const { columnComment: comment, javaField: field } = column;
  const cell = (minWidth: number, inner: string): string =>
    lines(
      `      <el-table-column label="${comment}" min-width="${minWidth}">`,
      '        <template #default="{ row, $index }">',
      '          <el-form-item :prop="`${$index}.' + field + '`" :rules="formRules.' + field + '" class="mb-0px!">',
    ) +
    inner +
    lines('          </el-form-item>', '        </template>', '      </el-table-column>');
  if (column.htmlType === 'input' && !column.primaryKey) {
    return cell(150, lines(`            <el-input v-model="row.${field}" placeholder="请输入${comment}" />`));
  }
  switch (column.htmlType) {
    case 'imageUpload':
      return cell(200, lines(`            <UploadImg v-model="row.${field}" />`));
    case 'fileUpload':
      return cell(200, lines(`            <UploadFile v-model="row.${field}" />`));
    case 'editor':
      return cell(400, lines(`            <Editor v-model="row.${field}" height="150px" />`));
    case 'select':
      return cell(
        150,
        lines(`            <el-select v-model="row.${field}" placeholder="请选择${comment}">`) +
          options(column, 'el-option', '                ', 'table') +
          lines('            </el-select>'),
      );
    case 'checkbox':
      return cell(
        150,
        lines(`            <el-checkbox-group v-model="row.${field}">`) +
          options(column, 'el-checkbox', '                ', 'table') +
          lines('            </el-checkbox-group>'),
      );
    case 'radio':
      return cell(
        150,
        lines(`            <el-radio-group v-model="row.${field}">`) +
          options(column, 'el-radio', '                ', 'table') +
          lines('            </el-radio-group>'),
      );
    case 'datetime':
      return cell(
        150,
        lines('            <el-date-picker', `              v-model="row.${field}"`, '              type="date"', '              value-format="x"', `              placeholder="选择${comment}"`, '            />'),
      );
    case 'textarea':
      return cell(200, lines(`            <el-input v-model="row.${field}" type="textarea" placeholder="请输入${comment}" />`));
    default:
      return '';
  }
}

/** 一对一：子表表单项。 */
function oneItem(column: GenColumn): string {
  const { columnComment: comment, javaField: field } = column;
  const open = `    <el-form-item label="${comment}" prop="${field}">`;
  const close = '    </el-form-item>';
  if (column.htmlType === 'input' && !column.primaryKey) {
    return lines(open, `      <el-input v-model="formData.${field}" placeholder="请输入${comment}" />`, close);
  }
  switch (column.htmlType) {
    case 'imageUpload':
      return lines(open, `      <UploadImg v-model="formData.${field}" />`, close);
    case 'fileUpload':
      return lines(open, `      <UploadFile v-model="formData.${field}" />`, close);
    case 'editor':
      return lines(open, `      <Editor v-model="formData.${field}" height="150px" />`, close);
    case 'select':
      return lines(open, `      <el-select v-model="formData.${field}" placeholder="请选择${comment}">`) + options(column, 'el-option', '        ', 'form') + lines('      </el-select>', close);
    case 'checkbox':
      return (
        lines(open, `      <el-checkbox-group v-model="formData.${field}">`) + options(column, 'el-checkbox', '        ', 'form') + lines('      </el-checkbox-group>', close)
      );
    case 'radio':
      return lines(open, `      <el-radio-group v-model="formData.${field}">`) + options(column, 'el-radio', '        ', 'form') + lines('      </el-radio-group>', close);
    case 'datetime':
      return lines(open, '      <el-date-picker', `        v-model="formData.${field}"`, '        type="date"', '        value-format="x"', `        placeholder="选择${comment}"`, '      />', close);
    case 'textarea':
      return lines(open, `      <el-input v-model="formData.${field}" type="textarea" placeholder="请输入${comment}" />`, close);
    default:
      return '';
  }
}

/** 子表的必填校验：创建或更新字段、非空、非主键；集合字段用 array 类型。 */
function rules(columns: readonly GenColumn[]): string {
  return columns
    .filter((column) => isFormColumn(column) && !column.nullable && !column.primaryKey)
    .map((column) =>
      column.isCollection
        ? lines(`  ${column.javaField}: [{ required: true, type: 'array', message: '${column.columnComment}不能为空', trigger: 'change' }],`)
        : lines(`  ${column.javaField}: [{ required: true, message: '${column.columnComment}不能为空', trigger: ${column.htmlType === 'select' ? "'change'" : "'blur'"} }],`),
    )
    .join('');
}

/** 多选字段：历史数据可能为 null，Long 集合转成字符串。 */
function collectionFixes(columns: readonly GenColumn[], indent: string, target: string, comment: boolean): string {
  return columns
    .filter((column) => column.isCollectionFormColumn)
    .map((column) => {
      const value = `${target}.${column.javaField}`;
      const tail = comment ? ' // 多选字段：历史数据可能为 null' : '';
      return column.isLongCollection ? lines(`${indent}${value} = (${value} ?? []).map(String)${tail}`) : lines(`${indent}${value} = ${value} ?? []${tail}`);
    })
    .join('');
}

/** 新增前的初始值：checkbox 为 []，其余 undefined。 */
function blankFields(columns: readonly GenColumn[], indent: string): string {
  return columns
    .filter(isFormColumn)
    .map((column) => lines(`${indent}${column.javaField}: ${column.htmlType === 'checkbox' ? '[]' : 'undefined'},`))
    .join('');
}

/** form_sub_normal.vue.vm（MASTER_NORMAL）与 form_sub_inner.vue.vm（MASTER_INNER 直接 `#parse` 它）：子表在主表表单里的组件。 */
export function formSubNormalTemplate(ctx: GenContext, sub: GenSub): string {
  const simple = ctx.simpleClassName;
  const { table } = ctx;
  const join = sub.joinColumn.javaField;
  const formColumns = sub.columns.filter(isFormColumn);
  const isJoin = (column: GenColumn): boolean => column.id !== null && column.id === sub.joinColumn.id;
  let template: string;
  if (sub.many) {
    // 情况一：一对多，table + form
    template =
      lines(
        '  <el-form',
        '    ref="formRef"',
        '    :model="formData"',
        '    :rules="formRules"',
        '    v-loading="formLoading"',
        '    label-width="0px"',
        '    :inline-message="true"',
        '  >',
        '    <el-table :data="formData" class="-mt-10px">',
        '      <el-table-column label="序号" type="index" width="100" />',
      ) +
      formColumns.map((column) => (isJoin(column) ? JOIN_SPACE : tableCell(column))).join('') +
      lines(
        '      <el-table-column align="center" fixed="right" label="操作" width="60">',
        '        <template #default="{ $index }">',
        '          <el-button @click="handleDelete($index)" link>—</el-button>',
        '        </template>',
        '      </el-table-column>',
        '    </el-table>',
        '  </el-form>',
        '  <el-row justify="center" class="mt-3">',
        `    <el-button @click="handleAdd" round>+ 添加${sub.table.classComment}</el-button>`,
        '  </el-row>',
      );
  } else {
    // 情况二：一对一，form
    template =
      lines('  <el-form', '    ref="formRef"', '    :model="formData"', '    :rules="formRules"', '    label-width="100px"', '    v-loading="formLoading"', '  >') +
      formColumns.map((column) => (isJoin(column) ? JOIN_SPACE : oneItem(column))).join('') +
      lines('  </el-form>');
  }
  const many = sub.many;
  return (
    lines('<template>') +
    template +
    lines(
      '</template>',
      '<script setup lang="ts">',
      "import { getIntDictOptions, getStrDictOptions, getBoolDictOptions, DICT_TYPE } from '@/utils/dict'",
      "import type { FormRules } from 'element-plus'",
      `import { ${simple}Api } from '@/api/${table.moduleName}/${table.businessName}'`,
      '',
      'const props = defineProps<{',
      `  ${join}?: number // ${sub.joinColumn.columnComment}（主表的关联字段）`,
      '}>()',
      'const formLoading = ref(false) // 表单的加载中',
      `const formData = ref<any${many ? '[]' : ''}>(${many ? '[]' : '{}'})`,
      'const formRules = reactive<FormRules>({',
    ) +
    rules(sub.columns) +
    lines(
      '})',
      'const formRef = ref() // 表单 Ref',
      '',
      '/** 监听主表的关联字段的变化，加载对应的子表数据 */',
      'watch(',
      `  () => props.${join},`,
      '  async (val) => {',
      '    // 1. 重置表单',
    ) +
    (many ? lines('    formData.value = []') : lines('    formData.value = {') + blankFields(sub.columns, '      ') + lines('    }')) +
    lines('    // 2. val 非空，则加载数据', '    if (!val) {', '      return;', '    }', '    try {', '      formLoading.value = true') +
    (many
      ? lines(`      formData.value = await ${simple}Api.get${sub.simpleClassName}ListBy${sub.joinName}(val)`) +
        (sub.columns.some((column) => column.isCollectionFormColumn)
          ? lines('      // 多选字段：历史数据可能为 null，归一化为空数组', '      formData.value.forEach((row) => {') + collectionFixes(sub.columns, '        ', 'row', false) + lines('      })')
          : '')
      : lines(
          `      const data = await ${simple}Api.get${sub.simpleClassName}By${sub.joinName}(val)`,
          '      if (!data) {',
          '        return',
          '      }',
          '      formData.value = data',
        ) + collectionFixes(sub.columns, '      ', 'formData.value', true)) +
    lines('    } finally {', '      formLoading.value = false', '    }', '  },', '  { immediate: true }', ')') +
    (many
      ? lines('', '/** 新增按钮操作 */', 'const handleAdd = () => {', '  const row = {') +
        blankFields(sub.columns, '    ') +
        lines(
          '  }',
          `  row.${join} = props.${join} as any`,
          '  formData.value.push(row)',
          '}',
          '',
          '/** 删除按钮操作 */',
          'const handleDelete = (index) => {',
          '  formData.value.splice(index, 1)',
          '}',
        )
      : '') +
    lines(
      '',
      '/** 表单校验 */',
      'const validate = () => {',
      '  return formRef.value.validate()',
      '}',
      '',
      '/** 表单值 */',
      'const getData = () => {',
      '  return formData.value',
      '}',
      '',
      'defineExpose({ validate, getData })',
    ) +
    '</script>'
  );
}

/** form_sub_erp.vue.vm（MASTER_ERP）：子表的弹窗表单，表单项与主表的 form.vue.vm 相同（关联字段除外）。 */
export function formSubErpTemplate(ctx: GenContext, sub: GenSub): string {
  const simple = ctx.simpleClassName;
  const { table } = ctx;
  const join = sub.joinColumn.javaField;
  const name = sub.simpleClassName;
  const formColumns = sub.columns.filter(isFormColumn);
  return (
    lines(
      '<template>',
      '  <Dialog :title="dialogTitle" v-model="dialogVisible">',
      '    <el-form',
      '      ref="formRef"',
      '      :model="formData"',
      '      :rules="formRules"',
      '      label-width="100px"',
      '      v-loading="formLoading"',
      '    >',
    ) +
    formColumns.map((column) => (column.id !== null && column.id === sub.joinColumn.id ? JOIN_SPACE : formItem(column, ctx))).join('') +
    lines(
      '    </el-form>',
      '    <template #footer>',
      '      <el-button @click="submitForm" type="primary" :disabled="formLoading">确 定</el-button>',
      '      <el-button @click="dialogVisible = false">取 消</el-button>',
      '    </template>',
      '  </Dialog>',
      '</template>',
      '<script setup lang="ts">',
      "import { getIntDictOptions, getStrDictOptions, getBoolDictOptions, DICT_TYPE } from '@/utils/dict'",
      `import { ${simple}Api, ${name} } from '@/api/${table.moduleName}/${table.businessName}'`,
      '',
      'const { t } = useI18n() // 国际化',
      'const message = useMessage() // 消息弹窗',
      '',
      'const dialogVisible = ref(false) // 弹窗的是否展示',
      "const dialogTitle = ref('') // 弹窗的标题",
      'const formLoading = ref(false) // 表单的加载中：1）修改时的数据加载；2）提交的按钮禁用',
      "const formType = ref('') // 表单的类型：create - 新增；update - 修改",
      'const formData = ref({',
    ) +
    formColumns
      .map((column) => {
        if (column.isLongCollection) {
          return lines(`  ${column.javaField}: [] as string[],`);
        }
        if (column.htmlType === 'checkbox') {
          return lines(`  ${column.javaField}: [],`);
        }
        return lines(column.htmlType === 'fileUpload' ? `  ${column.javaField}: '',` : `  ${column.javaField}: undefined,`);
      })
      .join('') +
    lines('})', 'const formRules = reactive({') +
    rules(sub.columns) +
    lines(
      '})',
      'const formRef = ref() // 表单 Ref',
      '',
      '/** 打开弹窗 */',
      `const open = async (type: string, id?: number, ${join}?: number) => {`,
      '  dialogVisible.value = true',
      "  dialogTitle.value = t('action.' + type)",
      '  formType.value = type',
      '  resetForm()',
      `  formData.value.${join} = ${join}  as any`,
      '  // 修改时，设置数据',
      '  if (id) {',
      '    formLoading.value = true',
      '    try {',
      `      formData.value = await ${simple}Api.get${name}(id)`,
    ) +
    collectionFixes(sub.columns, '      ', 'formData.value', true) +
    lines(
      '    } finally {',
      '      formLoading.value = false',
      '    }',
      '  }',
      '}',
      'defineExpose({ open }) // 提供 open 方法，用于打开弹窗',
      '',
      '/** 提交表单 */',
      "const emit = defineEmits(['success']) // 定义 success 事件，用于操作成功后的回调",
      'const submitForm = async () => {',
      '  // 校验表单',
      '  await formRef.value.validate()',
      '  // 提交请求',
      '  formLoading.value = true',
      '  try {',
      `    const data = formData.value as unknown as ${name}`,
      "    if (formType.value === 'create') {",
      `      await ${simple}Api.create${name}(data)`,
      "      message.success(t('common.createSuccess'))",
      '    } else {',
      `      await ${simple}Api.update${name}(data)`,
      "      message.success(t('common.updateSuccess'))",
      '    }',
      '    dialogVisible.value = false',
      '    // 发送操作成功的事件',
      "    emit('success')",
      '  } finally {',
      '    formLoading.value = false',
      '  }',
      '}',
      '',
      '/** 重置表单 */',
      'const resetForm = () => {',
      '  formData.value = {',
    ) +
    formColumns
      .map((column) => {
        if (column.htmlType === 'checkbox') {
          return lines(`    ${column.javaField}: [],`);
        }
        return lines(column.htmlType === 'fileUpload' ? `    ${column.javaField}: '',` : `    ${column.javaField}: undefined,`);
      })
      .join('') +
    lines('  }', '  formRef.value?.resetFields()', '}') +
    '</script>'
  );
}

/** 列表里的一列：LocalDateTime 用格式化器，有字典的用 dict-tag，其余直接显示；关联字段不显示（但留下一个空格）。 */
function listColumn(column: GenColumn, sub: GenSub): string {
  const { columnComment: comment, javaField: field } = column;
  if (column.id !== null && column.id === sub.joinColumn.id) {
    return JOIN_SPACE;
  }
  if (column.javaType === 'LocalDateTime') {
    return lines('      <el-table-column', `        label="${comment}"`, '        align="center"', `        prop="${field}"`, '        :formatter="dateFormatter"', '        width="180px"', '      />');
  }
  if (column.dictType !== '') {
    return lines(
      `      <el-table-column label="${comment}" align="center" prop="${field}">`,
      '        <template #default="scope">',
      `          <dict-tag :type="DICT_TYPE.${column.dictTypeUpper}" :value="scope.row.${field}" />`,
      '        </template>',
      '      </el-table-column>',
    );
  }
  return lines(`      <el-table-column label="${comment}" align="center" prop="${field}" />`);
}

/**
 * list_sub_erp.vue.vm（MASTER_ERP）与 list_sub_inner.vue.vm（MASTER_INNER 直接 `#parse` 它）：子表的列表组件。ERP 模式分页，
 * 支持单个的新增、修改、删除；内嵌模式按关联字段取列表，不分页、不可改。
 */
export function listSubTemplate(ctx: GenContext, sub: GenSub): string {
  const simple = ctx.simpleClassName;
  const { table } = ctx;
  const erp = table.templateType === CodegenTemplateType.MASTER_ERP;
  const join = sub.joinColumn.javaField;
  const name = sub.simpleClassName;
  return (
    lines('<template>', '  <!-- 列表 -->', '  <ContentWrap>') +
    (erp
      ? lines(
          '    <el-button',
          '      type="primary"',
          '      plain',
          `      @click="openForm('create')"`,
          `      v-hasPermi="['${ctx.permissionPrefix}:create']"`,
          '    >',
          '      <Icon icon="ep:plus" class="mr-5px" /> 新增',
          '    </el-button>',
          '      <el-button',
          '          type="danger"',
          '          plain',
          '          :disabled="isEmpty(checkedIds)"',
          '          @click="handleDeleteBatch"',
          `          v-hasPermi="['${ctx.permissionPrefix}:delete']"`,
          '      >',
          '        <Icon icon="ep:delete" class="mr-5px" /> 批量删除',
          '      </el-button>',
        )
      : '') +
    lines('    <el-table', '        row-key="id"', '        v-loading="loading"', '        :data="list"', '        :stripe="true"', '        :show-overflow-tooltip="true"') +
    (erp ? lines('        @selection-change="handleRowCheckboxChange"') : '') +
    lines('    >') +
    (erp ? lines('          <el-table-column type="selection" width="55" />') : '') +
    sub.columns
      .filter((column) => column.listOperationResult)
      .map((column) => listColumn(column, sub))
      .join('') +
    (erp
      ? lines(
          '      <el-table-column label="操作" align="center">',
          '        <template #default="scope">',
          '          <el-button',
          '            link',
          '            type="primary"',
          `            @click="openForm('update', scope.row.id)"`,
          `            v-hasPermi="['${ctx.permissionPrefix}:update']"`,
          '          >',
          '            编辑',
          '          </el-button>',
          '          <el-button',
          '            link',
          '            type="danger"',
          '            @click="handleDelete(scope.row.id)"',
          `            v-hasPermi="['${ctx.permissionPrefix}:delete']"`,
          '          >',
          '            删除',
          '          </el-button>',
          '        </template>',
          '      </el-table-column>',
        )
      : '') +
    lines('    </el-table>') +
    (erp
      ? lines('    <!-- 分页 -->', '    <Pagination', '      :total="total"', '      v-model:page="queryParams.pageNo"', '      v-model:limit="queryParams.pageSize"', '      @pagination="getList"', '    />')
      : '') +
    lines('  </ContentWrap>') +
    (erp ? lines('    <!-- 表单弹窗：添加/修改 -->', `    <${name}Form ref="formRef" @success="getList" />`) : '') +
    lines(
      '</template>',
      '<script setup lang="ts">',
      "import { getIntDictOptions, getStrDictOptions, getBoolDictOptions, DICT_TYPE } from '@/utils/dict'",
      "import { dateFormatter } from '@/utils/formatTime'",
      ...(erp ? ["import { isEmpty } from '@/utils/is'"] : []),
      `import { ${simple}Api, ${name} } from '@/api/${table.moduleName}/${table.businessName}'`,
      ...(erp ? [`import ${name}Form from './${name}Form.vue'`] : []),
      '',
      ...(erp ? ['const { t } = useI18n() // 国际化', 'const message = useMessage() // 消息弹窗'] : []),
      'const props = defineProps<{',
      `  ${join}?: number // ${sub.joinColumn.columnComment}（主表的关联字段）`,
      '}>()',
      'const loading = ref(false) // 列表的加载中',
      `const list = ref<${name}[]>([]) // 列表的数据`,
      ...(erp
        ? [
            'const total = ref(0) // 列表的总页数',
            'const queryParams = reactive({',
            '  pageNo: 1,',
            '  pageSize: 10,',
            `  ${join}: undefined as unknown`,
            '})',
            '',
            '/** 监听主表的关联字段的变化，加载对应的子表数据 */',
            'watch(',
            `  () => props.${join},`,
            '  (val: number) => {',
            '    if (!val) {',
            '      list.value = [] // 清空列表',
            '      return',
            '    }',
            `    queryParams.${join} = val`,
            '    handleQuery()',
            '  },',
            '    { immediate: true, deep: true }',
            ')',
          ]
        : []),
      '',
      '/** 查询列表 */',
      'const getList = async () => {',
      '  loading.value = true',
      '  try {',
      ...(erp
        ? [`    const data = await ${simple}Api.get${name}Page(queryParams)`, '    list.value = data.list', '    total.value = data.total']
        : sub.many
          ? [`    list.value = await ${simple}Api.get${name}ListBy${sub.joinName}(props.${join})`]
          : [
              `    const data = await ${simple}Api.get${name}By${sub.joinName}(props.${join})`,
              '    if (!data) {',
              '      return',
              '    }',
              '    list.value.push(data)',
            ]),
      '  } finally {',
      '    loading.value = false',
      '  }',
      '}',
      '',
      ...(erp
        ? [
            '/** 搜索按钮操作 */',
            'const handleQuery = () => {',
            '  queryParams.pageNo = 1',
            '  getList()',
            '}',
            '',
            '/** 添加/修改操作 */',
            'const formRef = ref()',
            'const openForm = (type: string, id?: number) => {',
            `  if (!props.${join}) {`,
            `    message.error('请选择一个${table.classComment}')`,
            '    return',
            '  }',
            `  formRef.value.open(type, id, props.${join})`,
            '}',
            '',
            '/** 删除按钮操作 */',
            'const handleDelete = async (id: number) => {',
            '  try {',
            '    // 删除的二次确认',
            '    await message.delConfirm()',
            '    // 发起删除',
            `    await ${simple}Api.delete${name}(id)`,
            "    message.success(t('common.delSuccess'))",
            '    // 刷新列表',
            '    await getList()',
            '  } catch {}',
            '}',
            '',
            `/** 批量删除${sub.table.classComment} */`,
            'const handleDeleteBatch = async () => {',
            '  try {',
            '    // 删除的二次确认',
            '    await message.delConfirm()',
            `    await ${simple}Api.delete${name}List(checkedIds.value);`,
            '    checkedIds.value = [];',
            "    message.success(t('common.delSuccess'))",
            '    await getList();',
            '  } catch {}',
            '}',
            '',
            'const checkedIds = ref<number[]>([])',
            `const handleRowCheckboxChange = (records: ${name}[]) => {`,
            '  checkedIds.value = records.map((item) => item.id!);',
            '}',
          ]
        : ['', '/** 初始化 **/', 'onMounted(() => {', '  getList()', '})']),
    ) +
    '</script>'
  );
}
