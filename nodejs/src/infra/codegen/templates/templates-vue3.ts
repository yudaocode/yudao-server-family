/**
 * codegen/vue3 的三个模板（views/index.vue.vm、views/form.vue.vm、api/api.ts.vm）。输出 Velocity 吞掉指令行之后的文本，
 * 缩进与空白照原模板（包括 Java 输出里不整齐的缩进）。
 */
import type { GenColumn, GenContext } from '../engine/engine.js';

/** 按行拼接：每行补上换行。 */
function lines(...items: string[]): string {
  return items.map((item) => `${item}\n`).join('');
}

/** `:key`：Boolean 字典值转字符串。 */
function dictKey(column: GenColumn): string {
  return column.javaType === 'Boolean' ? 'String(dict.value)' : 'dict.value';
}

function searchItem(column: GenColumn): string {
  const { columnComment: comment, javaField: field } = column;
  if (column.htmlType === 'input') {
    return lines(
      `      <el-form-item label="${comment}" prop="${field}">`,
      '        <el-input',
      `          v-model="queryParams.${field}"`,
      `          placeholder="请输入${comment}"`,
      '          clearable',
      '          @keyup.enter="handleQuery"',
      '          class="!w-240px"',
      '        />',
      '      </el-form-item>',
    );
  }
  if (column.htmlType === 'select' || column.htmlType === 'radio' || column.isCollection) {
    const options =
      column.dictType !== ''
        ? lines(
            '          <el-option',
            `            v-for="dict in ${column.dictMethod}(DICT_TYPE.${column.dictTypeUpper})"`,
            `            :key="${dictKey(column)}"`,
            '            :label="dict.label"',
            '            :value="dict.value"',
            '          />',
          )
        : lines('          <el-option label="请选择字典生成" value="" />');
    return (
      lines(
        `      <el-form-item label="${comment}" prop="${field}">`,
        '        <el-select',
        `          v-model="queryParams.${field}"`,
        `          placeholder="请选择${comment}"`,
        '          clearable',
        '          class="!w-240px"',
        '        >',
      ) +
      options +
      lines('        </el-select>', '      </el-form-item>')
    );
  }
  if (column.htmlType === 'datetime') {
    if (column.listOperationCondition !== 'BETWEEN') {
      return lines(
        `      <el-form-item label="${comment}" prop="${field}">`,
        '        <el-date-picker',
        `          v-model="queryParams.${field}"`,
        '          value-format="YYYY-MM-DD"',
        '          type="date"',
        `          placeholder="选择${comment}"`,
        '          clearable',
        '          class="!w-240px"',
        '        />',
        '      </el-form-item>',
      );
    }
    return lines(
      `      <el-form-item label="${comment}" prop="${field}">`,
      '        <el-date-picker',
      `          v-model="queryParams.${field}"`,
      '          value-format="YYYY-MM-DD HH:mm:ss"',
      '          type="daterange"',
      '          start-placeholder="开始日期"',
      '          end-placeholder="结束日期"',
      "          :default-time=\"[new Date('1 00:00:00'), new Date('1 23:59:59')]\"",
      '          class="!w-220px"',
      '        />',
      '      </el-form-item>',
    );
  }
  return '';
}

function tableColumn(column: GenColumn): string {
  const { columnComment: comment, javaField: field } = column;
  if (column.javaType === 'LocalDateTime') {
    return lines(
      '      <el-table-column',
      `        label="${comment}"`,
      '        align="center"',
      `        prop="${field}"`,
      '        :formatter="dateFormatter"',
      '        width="180px"',
      '      />',
    );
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

/** views/index.vue.vm：搜索栏、列表与分页。 */
export function indexTemplate(ctx: GenContext): string {
  const simple = ctx.simpleClassName;
  const { table } = ctx;
  const queried = ctx.columns.filter((column) => column.listOperation);
  return (
    lines(
      '<template>',
      '  <ContentWrap>',
      '    <!-- 搜索工作栏 -->',
      '    <el-form',
      '      class="-mb-15px"',
      '      :model="queryParams"',
      '      ref="queryFormRef"',
      '      :inline="true"',
      '      label-width="68px"',
      '    >',
    ) +
    queried.map(searchItem).join('') +
    lines(
      '      <el-form-item>',
      '        <el-button @click="handleQuery"><Icon icon="ep:search" class="mr-5px" /> 搜索</el-button>',
      '        <el-button @click="resetQuery"><Icon icon="ep:refresh" class="mr-5px" /> 重置</el-button>',
      '        <el-button',
      '          type="primary"',
      '          plain',
      "          @click=\"openForm('create')\"",
      `          v-hasPermi="['${ctx.permissionPrefix}:create']"`,
      '        >',
      '          <Icon icon="ep:plus" class="mr-5px" /> 新增',
      '        </el-button>',
      '        <el-button',
      '          type="success"',
      '          plain',
      '          @click="handleExport"',
      '          :loading="exportLoading"',
      `          v-hasPermi="['${ctx.permissionPrefix}:export']"`,
      '        >',
      '          <Icon icon="ep:download" class="mr-5px" /> 导出',
      '        </el-button>',
      '        <el-button',
      '            type="danger"',
      '            plain',
      '            :disabled="isEmpty(checkedIds)"',
      '            @click="handleDeleteBatch"',
      `            v-hasPermi="['${table.moduleName}:${ctx.simpleClassNameStrikeCase}:delete']"`,
      '        >',
      '          <Icon icon="ep:delete" class="mr-5px" /> 批量删除',
      '        </el-button>',
      '      </el-form-item>',
      '    </el-form>',
      '  </ContentWrap>',
      '',
      '  <!-- 列表 -->',
      '  <ContentWrap>',
      '    <el-table',
      '        row-key="id"',
      '        v-loading="loading"',
      '        :data="list"',
      '        :stripe="true"',
      '        :show-overflow-tooltip="true"',
      '        @selection-change="handleRowCheckboxChange"',
      '    >',
      '    <el-table-column type="selection" width="55" />',
    ) +
    ctx.columns
      .filter((column) => column.listOperationResult)
      .map(tableColumn)
      .join('') +
    lines(
      '      <el-table-column label="操作" align="center" min-width="120px">',
      '        <template #default="scope">',
      '          <el-button',
      '            link',
      '            type="primary"',
      "            @click=\"openForm('update', scope.row.id)\"",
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
      '    </el-table>',
      '    <!-- 分页 -->',
      '    <Pagination',
      '      :total="total"',
      '      v-model:page="queryParams.pageNo"',
      '      v-model:limit="queryParams.pageSize"',
      '      @pagination="getList"',
      '    />',
      '  </ContentWrap>',
      '',
      '  <!-- 表单弹窗：添加/修改 -->',
      `  <${simple}Form ref="formRef" @success="getList" />`,
      '</template>',
      '',
      '<script setup lang="ts">',
      "import { getIntDictOptions, getStrDictOptions, getBoolDictOptions, DICT_TYPE } from '@/utils/dict'",
      "import { isEmpty } from '@/utils/is'",
      "import { dateFormatter } from '@/utils/formatTime'",
      "import download from '@/utils/download'",
      `import { ${simple}Api, ${simple} } from '@/api/${table.moduleName}/${table.businessName}'`,
      `import ${simple}Form from './${simple}Form.vue'`,
      '',
      `/** ${table.classComment} 列表 */`,
      `defineOptions({ name: '${table.className}' })`,
      '',
      'const message = useMessage() // 消息弹窗',
      'const { t } = useI18n() // 国际化',
      '',
      'const loading = ref(true) // 列表的加载中',
      `const list = ref<${simple}[]>([]) // 列表的数据`,
      'const total = ref(0) // 列表的总页数',
      'const queryParams = reactive({',
      '  pageNo: 1,',
      '  pageSize: 10,',
    ) +
    queried
      .map((column) =>
        column.listOperationCondition === 'BETWEEN' && !column.isCollection
          ? lines(`  ${column.javaField}: [],`)
          : lines(`  ${column.javaField}: undefined,`),
      )
      .join('') +
    lines(
      '})',
      'const queryFormRef = ref() // 搜索的表单',
      'const exportLoading = ref(false) // 导出的加载中',
      '',
      '/** 查询列表 */',
      'const getList = async () => {',
      '  loading.value = true',
      '  try {',
      `    const data = await ${simple}Api.get${simple}Page(queryParams)`,
      '    list.value = data.list',
      '    total.value = data.total',
      '  } finally {',
      '    loading.value = false',
      '  }',
      '}',
      '',
      '/** 搜索按钮操作 */',
      'const handleQuery = () => {',
      '  queryParams.pageNo = 1',
      '  getList()',
      '}',
      '',
      '/** 重置按钮操作 */',
      'const resetQuery = () => {',
      '  queryFormRef.value.resetFields()',
      '  handleQuery()',
      '}',
      '',
      '/** 添加/修改操作 */',
      'const formRef = ref()',
      'const openForm = (type: string, id?: number) => {',
      '  formRef.value.open(type, id)',
      '}',
      '',
      '/** 删除按钮操作 */',
      'const handleDelete = async (id: number) => {',
      '  try {',
      '    // 删除的二次确认',
      '    await message.delConfirm()',
      '    // 发起删除',
      `    await ${simple}Api.delete${simple}(id)`,
      "    message.success(t('common.delSuccess'))",
      '    // 刷新列表',
      '    await getList()',
      '  } catch {}',
      '}',
      '',
      `/** 批量删除${table.classComment} */`,
      'const handleDeleteBatch = async () => {',
      '  try {',
      '    // 删除的二次确认',
      '    await message.delConfirm()',
      `    await ${simple}Api.delete${simple}List(checkedIds.value);`,
      '    checkedIds.value = [];',
      "    message.success(t('common.delSuccess'))",
      '    await getList();',
      '  } catch {}',
      '}',
      '',
      'const checkedIds = ref<number[]>([])',
      `const handleRowCheckboxChange = (records: ${simple}[]) => {`,
      '  checkedIds.value = records.map((item) => item.id!);',
      '}',
      '',
      '/** 导出按钮操作 */',
      'const handleExport = async () => {',
      '  try {',
      '    // 导出的二次确认',
      '    await message.exportConfirm()',
      '    // 发起导出',
      '    exportLoading.value = true',
      `    const data = await ${simple}Api.export${simple}(queryParams)`,
      `    download.excel(data, '${table.classComment}.xls')`,
      '  } catch {',
      '  } finally {',
      '    exportLoading.value = false',
      '  }',
      '}',
      '',
      '/** 初始化 **/',
      'onMounted(() => {',
      '  getList()',
      '})',
      '</script>',
    )
  );
}

function dictOptions(column: GenColumn, tag: string, withLabel: boolean): string {
  return lines(
    `          <${tag}`,
    `            v-for="dict in ${column.dictMethod}(DICT_TYPE.${column.dictTypeUpper})"`,
    `            :key="${dictKey(column)}"`,
    ...(withLabel ? ['            :label="dict.label"'] : []),
    '            :value="dict.value"',
  );
}

function formItem(column: GenColumn): string {
  const { columnComment: comment, javaField: field } = column;
  const open = `      <el-form-item label="${comment}" prop="${field}">`;
  const close = '      </el-form-item>';
  const hasDict = column.dictType !== '';
  if (column.htmlType === 'input' && !column.primaryKey) {
    return lines(open, `        <el-input v-model="formData.${field}" placeholder="请输入${comment}" />`, close);
  }
  switch (column.htmlType) {
    case 'imageUpload':
      return lines(open, `        <UploadImg v-model="formData.${field}" />`, close);
    case 'fileUpload':
      return lines(open, `        <UploadFile v-model="formData.${field}" />`, close);
    case 'editor':
      return lines(open, `        <Editor v-model="formData.${field}" height="150px" />`, close);
    case 'select':
      return (
        lines(open, `        <el-select v-model="formData.${field}" placeholder="请选择${comment}">`) +
        (hasDict ? dictOptions(column, 'el-option', true) + lines('          />') : lines('          <el-option label="请选择字典生成" value="" />')) +
        lines('        </el-select>', close)
      );
    case 'checkbox':
      return (
        lines(open, `        <el-checkbox-group v-model="formData.${field}">`) +
        (hasDict ? dictOptions(column, 'el-checkbox', true) + lines('          />') : lines('          <el-checkbox label="请选择字典生成" />')) +
        lines('        </el-checkbox-group>', close)
      );
    case 'radio':
      return (
        lines(open, `        <el-radio-group v-model="formData.${field}">`) +
        (hasDict
          ? dictOptions(column, 'el-radio', false) + lines('          >', '            {{ dict.label }}', '          </el-radio>')
          : lines('          <el-radio value="1">请选择字典生成</el-radio>')) +
        lines('        </el-radio-group>', close)
      );
    case 'datetime':
      return lines(
        open,
        '        <el-date-picker',
        `          v-model="formData.${field}"`,
        '          type="date"',
        '          value-format="x"',
        `          placeholder="选择${comment}"`,
        '        />',
        close,
      );
    case 'textarea':
      return lines(open, `        <el-input v-model="formData.${field}" type="textarea" placeholder="请输入${comment}" />`, close);
    default:
      return '';
  }
}

function isFormColumn(column: GenColumn): boolean {
  return column.createOperation || column.updateOperation;
}

/** views/form.vue.vm：新增、修改的弹窗表单。 */
export function formTemplate(ctx: GenContext): string {
  const simple = ctx.simpleClassName;
  const { table } = ctx;
  const formColumns = ctx.columns.filter(isFormColumn);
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
    formColumns.map(formItem).join('') +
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
      `import { ${simple}Api, ${simple} } from '@/api/${table.moduleName}/${table.businessName}'`,
      '',
      `/** ${table.classComment} 表单 */`,
      `defineOptions({ name: '${simple}Form' })`,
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
    formColumns
      .filter((column) => !column.nullable && !column.primaryKey)
      .map((column) =>
        column.isCollection
          ? lines(`  ${column.javaField}: [{ required: true, type: 'array', message: '${column.columnComment}不能为空', trigger: 'change' }],`)
          : lines(
              `  ${column.javaField}: [{ required: true, message: '${column.columnComment}不能为空', trigger: ${
                column.htmlType === 'select' ? "'change'" : "'blur'"
              } }],`,
            ),
      )
      .join('') +
    lines(
      '})',
      'const formRef = ref() // 表单 Ref',
      '',
      '/** 打开弹窗 */',
      'const open = async (type: string, id?: number) => {',
      '  dialogVisible.value = true',
      "  dialogTitle.value = t('action.' + type)",
      '  formType.value = type',
      '  resetForm()',
      '  // 修改时，设置数据',
      '  if (id) {',
      '    formLoading.value = true',
      '    try {',
      `      formData.value = await ${simple}Api.get${simple}(id)`,
    ) +
    ctx.columns
      .filter((column) => column.isCollectionFormColumn)
      .map((column) =>
        column.isLongCollection
          ? lines(`      formData.value.${column.javaField} = (formData.value.${column.javaField} ?? []).map(String) // 多选字段：历史数据可能为 null`)
          : lines(`      formData.value.${column.javaField} = formData.value.${column.javaField} ?? [] // 多选字段：历史数据可能为 null`),
      )
      .join('') +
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
      `    const data = formData.value as unknown as ${simple}`,
      "    if (formType.value === 'create') {",
      `      await ${simple}Api.create${simple}(data)`,
      "      message.success(t('common.createSuccess'))",
      '    } else {',
      `      await ${simple}Api.update${simple}(data)`,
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

function apiField(column: GenColumn): string {
  const name = `${column.javaField}${column.optionalInTs ? '?' : ''}`;
  let type = column.javaTypeLower;
  if (column.isCollection) {
    type = column.collectionTsType;
  } else if (['long', 'integer', 'short', 'double', 'bigdecimal'].includes(column.javaTypeLower)) {
    type = 'number';
  } else if (['date', 'localdate', 'localdatetime'].includes(column.javaTypeLower)) {
    type = 'string | Dayjs';
  }
  return lines(`          ${name}: ${type}; // ${column.columnComment}`);
}

/** api/api.ts.vm：接口类型与请求方法。 */
export function apiTemplate(ctx: GenContext): string {
  const simple = ctx.simpleClassName;
  const comment = ctx.table.classComment;
  return (
    lines("import request from '@/config/axios'", "import type { Dayjs } from 'dayjs';", '', `/** ${comment}信息 */`, `export interface ${simple} {`) +
    ctx.columns.filter(isFormColumn).map(apiField).join('') +
    lines(
      '  }',
      '',
      `// ${comment} API`,
      `export const ${simple}Api = {`,
      `  // 查询${comment}分页`,
      `  get${simple}Page: async (params: any) => {`,
      `    return await request.get({ url: \`${ctx.baseUrl}/page\`, params })`,
      '  },',
      '',
      `  // 查询${comment}详情`,
      `  get${simple}: async (id: number) => {`,
      `    return await request.get({ url: \`${ctx.baseUrl}/get?id=\` + id })`,
      '  },',
      '',
      `  // 新增${comment}`,
      `  create${simple}: async (data: ${simple}) => {`,
      `    return await request.post({ url: \`${ctx.baseUrl}/create\`, data })`,
      '  },',
      '',
      `  // 修改${comment}`,
      `  update${simple}: async (data: ${simple}) => {`,
      `    return await request.put({ url: \`${ctx.baseUrl}/update\`, data })`,
      '  },',
      '',
      `  // 删除${comment}`,
      `  delete${simple}: async (id: number) => {`,
      `    return await request.delete({ url: \`${ctx.baseUrl}/delete?id=\` + id })`,
      '  },',
      '',
      `  /** 批量删除${comment} */`,
      `  delete${simple}List: async (ids: number[]) => {`,
      `    return await request.delete({ url: \`${ctx.baseUrl}/delete-list?ids=\${ids.join(',')}\` })`,
      '  },',
      '',
      `  // 导出${comment} Excel`,
      `  export${simple}: async (params) => {`,
      `    return await request.download({ url: \`${ctx.baseUrl}/export-excel\`, params })`,
      '  },',
      '}',
    )
  );
}
