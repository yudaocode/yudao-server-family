<?php $dictMethod = '$dictMethod'; ?>
import type {BasicColumn, FormSchema} from '@/components/Table'
import {useRender} from '@/components/Table'
import {DICT_TYPE, getDictOptions} from '@/utils/dict'

export const columns: BasicColumn[] = [
<?php foreach ($ctx->columns as $c): ?>
<?php if ($c->listOperationResult): ?>
<?php if ($c->javaType === 'LocalDateTime'): ?>
  {
    title: '<?= $c->columnComment ?>',
    dataIndex: '<?= $c->javaField ?>',
    width: 180,
    customRender: ({ text }) => {
      return useRender.renderDate(text)
    },
  },
<?php elseif ('' !== $c->dictType): ?>
  {
    title: '<?= $c->columnComment ?>',
    dataIndex: '<?= $c->javaField ?>',
    width: 180,
    customRender: ({ text }) => {
      return useRender.renderDict(text, DICT_TYPE.<?= $c->dictTypeUpper ?>)
    },
  },
<?php else: ?>
  {
    title: '<?= $c->columnComment ?>',
    dataIndex: '<?= $c->javaField ?>',
    width: 160,
  },
<?php endif ?>
<?php endif ?>
<?php endforeach ?>
]

export const searchFormSchema: FormSchema[] = [
<?php foreach ($ctx->columns as $c): ?>
<?php if ($c->listOperation): ?>
<?php if ($c->javaType === 'Integer' || $c->javaType === 'Long' || $c->javaType === 'Byte' || $c->javaType === 'Short'): ?>
<?php $dictMethod = 'number'; ?>
<?php elseif ($c->javaType === 'String'): ?>
<?php $dictMethod = 'string'; ?>
<?php elseif ($c->javaType === 'Boolean'): ?>
<?php $dictMethod = 'boolean'; ?>
<?php endif ?>
  {
    label: '<?= $c->columnComment ?>',
    field: '<?= $c->javaField ?>',
<?php if ($c->htmlType === 'input'): ?>
    component: 'Input',
<?php elseif ($c->htmlType === 'select'): ?>
    component: 'Select',
    componentProps: {
<?php if ('' !== $c->dictType): ?>
        options: getDictOptions(DICT_TYPE.<?= $c->dictTypeUpper ?>, '<?= $dictMethod ?>'),
<?php else: ?>
        options: [],
<?php endif ?>
    },
<?php elseif ($c->htmlType === 'radio'): ?>
    component: 'RadioButtonGroup',
    componentProps: {
<?php if ('' !== $c->dictType): ?>
        options: getDictOptions(DICT_TYPE.<?= $c->dictTypeUpper ?>, '<?= $dictMethod ?>'),
<?php else: ?>
        options: [],
<?php endif ?>
    },
<?php elseif ($c->htmlType === 'datetime'): ?>
    component: 'RangePicker',
    componentProps: {
      showTime: true,
      format: 'YYYY-MM-DD HH:mm:ss',
      valueFormat: 'YYYY-MM-DD HH:mm:ss',
      allowClear: true,
    },
<?php endif ?>
    colProps: { span: 8 },
  },
<?php endif ?>
<?php endforeach ?>
]

export const createFormSchema: FormSchema[] = [
  {
    label: '编号',
    field: 'id',
    show: false,
    component: 'Input',
  },
<?php foreach ($ctx->columns as $c): ?>
<?php if ($c->createOperation): ?>
<?php if ($c->javaType === 'Integer' || $c->javaType === 'Long' || $c->javaType === 'Byte' || $c->javaType === 'Short'): ?>
<?php $dictMethod = 'number'; ?>
<?php elseif ($c->javaType === 'String'): ?>
<?php $dictMethod = 'string'; ?>
<?php elseif ($c->javaType === 'Boolean'): ?>
<?php $dictMethod = 'boolean'; ?>
<?php endif ?>
<?php if (!$c->primaryKey): ?>
  {
    label: '<?= $c->columnComment ?>',
    field: '<?= $c->javaField ?>',
<?php if (($c->createOperation || $c->updateOperation) && !$c->nullable && !$c->primaryKey): ?>
    required: true,
<?php endif ?>
<?php if ($c->htmlType === 'input'): ?>
    component: 'Input',
<?php elseif ($c->htmlType === 'imageUpload'): ?>
    component: 'FileUpload',
    componentProps: {
      fileType: 'image',
      maxCount: 1,
    },
<?php elseif ($c->htmlType === 'fileUpload'): ?>
    component: 'FileUpload',
    componentProps: {
      fileType: 'file',
      maxCount: 1,
    },
<?php elseif ($c->htmlType === 'editor'): ?>
    component: 'Editor',
<?php elseif ($c->htmlType === 'select'): ?>
    component: 'Select',
    componentProps: {
<?php if ('' !== $c->dictType): ?>
        options: getDictOptions(DICT_TYPE.<?= $c->dictTypeUpper ?>, '<?= $dictMethod ?>'),
<?php else: ?>
        options:[],
<?php endif ?>
    },
<?php elseif ($c->htmlType === 'checkbox'): ?>
    component: 'Checkbox',
    componentProps: {
<?php if ('' !== $c->dictType): ?>
        options: getDictOptions(DICT_TYPE.<?= $c->dictTypeUpper ?>, '<?= $dictMethod ?>'),
<?php else: ?>
        options:[],
<?php endif ?>
    },
<?php elseif ($c->htmlType === 'radio'): ?>
    component: 'RadioButtonGroup',
    componentProps: {
<?php if ('' !== $c->dictType): ?>
        options: getDictOptions(DICT_TYPE.<?= $c->dictTypeUpper ?>, '<?= $dictMethod ?>'),
<?php else: ?>
        options:[],
<?php endif ?>
    },
<?php elseif ($c->htmlType === 'datetime'): ?>
    component: 'DatePicker',
    componentProps: {
      showTime: true,
      format: 'YYYY-MM-DD HH:mm:ss',
      valueFormat: 'x',
    },
<?php elseif ($c->htmlType === 'textarea'): ?>
    component: 'InputTextArea',
<?php endif ?>
  },
<?php endif ?>
<?php endif ?>
<?php endforeach ?>
]

export const updateFormSchema: FormSchema[] = [
  {
    label: '编号',
    field: 'id',
    show: false,
    component: 'Input',
  },
<?php foreach ($ctx->columns as $c): ?>
<?php if ($c->updateOperation): ?>
<?php if ($c->javaType === 'Integer' || $c->javaType === 'Long' || $c->javaType === 'Byte' || $c->javaType === 'Short'): ?>
<?php $dictMethod = 'number'; ?>
<?php elseif ($c->javaType === 'String'): ?>
<?php $dictMethod = 'string'; ?>
<?php elseif ($c->javaType === 'Boolean'): ?>
<?php $dictMethod = 'boolean'; ?>
<?php endif ?>
<?php if (!$c->primaryKey): ?>
  {
    label: '<?= $c->columnComment ?>',
    field: '<?= $c->javaField ?>',
<?php if (($c->createOperation || $c->updateOperation) && !$c->nullable && !$c->primaryKey): ?>
    required: true,
<?php endif ?>
<?php if ($c->htmlType === 'input'): ?>
    component: 'Input',
<?php elseif ($c->htmlType === 'imageUpload'): ?>
    component: 'FileUpload',
    componentProps: {
      fileType: 'image',
      maxCount: 1,
    },
<?php elseif ($c->htmlType === 'fileUpload'): ?>
    component: 'FileUpload',
    componentProps: {
      fileType: 'file',
      maxCount: 1,
    },
<?php elseif ($c->htmlType === 'editor'): ?>
    component: 'Editor',
<?php elseif ($c->htmlType === 'select'): ?>
    component: 'Select',
    componentProps: {
<?php if ('' !== $c->dictType): ?>
      options: getDictOptions(DICT_TYPE.<?= $c->dictTypeUpper ?>, '<?= $dictMethod ?>'),
<?php else: ?>
      options:[],
<?php endif ?>
    },
<?php elseif ($c->htmlType === 'checkbox'): ?>
    component: 'Checkbox',
    componentProps: {
<?php if ('' !== $c->dictType): ?>
      options: getDictOptions(DICT_TYPE.<?= $c->dictTypeUpper ?>, '<?= $dictMethod ?>'),
<?php else: ?>
      options:[],
<?php endif ?>
    },
<?php elseif ($c->htmlType === 'radio'): ?>
    component: 'RadioButtonGroup',
    componentProps: {
<?php if ('' !== $c->dictType): ?>
      options: getDictOptions(DICT_TYPE.<?= $c->dictTypeUpper ?>, '<?= $dictMethod ?>'),
<?php else: ?>
      options:[],
<?php endif ?>
    },
<?php elseif ($c->htmlType === 'datetime'): ?>
    component: 'DatePicker',
    componentProps: {
      showTime: true,
      format: 'YYYY-MM-DD HH:mm:ss',
      valueFormat: 'x',
    },
<?php elseif ($c->htmlType === 'textarea'): ?>
    component: 'InputTextArea',
<?php endif ?>
  },
<?php endif ?>
<?php endif ?>
<?php endforeach ?>
]