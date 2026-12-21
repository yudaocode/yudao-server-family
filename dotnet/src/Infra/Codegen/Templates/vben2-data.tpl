<%dictMethod = "$dictMethod"%>
import type {BasicColumn, FormSchema} from '@/components/Table'
import {useRender} from '@/components/Table'
import {DICT_TYPE, getDictOptions} from '@/utils/dict'

export const columns: BasicColumn[] = [
<%for c in Columns%>
<%if c.ListOperationResult%>
<%if c.JavaType == "LocalDateTime"%>
  {
    title: '<%c.ColumnComment%>',
    dataIndex: '<%c.JavaField%>',
    width: 180,
    customRender: ({ text }) => {
      return useRender.renderDate(text)
    },
  },
<%else if "" != c.DictType%>
  {
    title: '<%c.ColumnComment%>',
    dataIndex: '<%c.JavaField%>',
    width: 180,
    customRender: ({ text }) => {
      return useRender.renderDict(text, DICT_TYPE.<%c.DictTypeUpper%>)
    },
  },
<%else%>
  {
    title: '<%c.ColumnComment%>',
    dataIndex: '<%c.JavaField%>',
    width: 160,
  },
<%end%>
<%end%>
<%end%>
]

export const searchFormSchema: FormSchema[] = [
<%for c in Columns%>
<%if c.ListOperation%>
<%if c.JavaType == "Integer" || c.JavaType == "Long" || c.JavaType == "Byte" || c.JavaType == "Short"%>
<%dictMethod = "number"%>
<%else if c.JavaType == "String"%>
<%dictMethod = "string"%>
<%else if c.JavaType == "Boolean"%>
<%dictMethod = "boolean"%>
<%end%>
  {
    label: '<%c.ColumnComment%>',
    field: '<%c.JavaField%>',
<%if c.HtmlType == "input"%>
    component: 'Input',
<%else if c.HtmlType == "select"%>
    component: 'Select',
    componentProps: {
<%if "" != c.DictType%>
        options: getDictOptions(DICT_TYPE.<%c.DictTypeUpper%>, '<%dictMethod%>'),
<%else%>
        options: [],
<%end%>
    },
<%else if c.HtmlType == "radio"%>
    component: 'RadioButtonGroup',
    componentProps: {
<%if "" != c.DictType%>
        options: getDictOptions(DICT_TYPE.<%c.DictTypeUpper%>, '<%dictMethod%>'),
<%else%>
        options: [],
<%end%>
    },
<%else if c.HtmlType == "datetime"%>
    component: 'RangePicker',
    componentProps: {
      showTime: true,
      format: 'YYYY-MM-DD HH:mm:ss',
      valueFormat: 'YYYY-MM-DD HH:mm:ss',
      allowClear: true,
    },
<%end%>
    colProps: { span: 8 },
  },
<%end%>
<%end%>
]

export const createFormSchema: FormSchema[] = [
  {
    label: '编号',
    field: 'id',
    show: false,
    component: 'Input',
  },
<%for c in Columns%>
<%if c.CreateOperation%>
<%if c.JavaType == "Integer" || c.JavaType == "Long" || c.JavaType == "Byte" || c.JavaType == "Short"%>
<%dictMethod = "number"%>
<%else if c.JavaType == "String"%>
<%dictMethod = "string"%>
<%else if c.JavaType == "Boolean"%>
<%dictMethod = "boolean"%>
<%end%>
<%if !c.PrimaryKey%>
  {
    label: '<%c.ColumnComment%>',
    field: '<%c.JavaField%>',
<%if (c.CreateOperation || c.UpdateOperation) && !c.Nullable && !c.PrimaryKey%>
    required: true,
<%end%>
<%if c.HtmlType == "input"%>
    component: 'Input',
<%else if c.HtmlType == "imageUpload"%>
    component: 'FileUpload',
    componentProps: {
      fileType: 'image',
      maxCount: 1,
    },
<%else if c.HtmlType == "fileUpload"%>
    component: 'FileUpload',
    componentProps: {
      fileType: 'file',
      maxCount: 1,
    },
<%else if c.HtmlType == "editor"%>
    component: 'Editor',
<%else if c.HtmlType == "select"%>
    component: 'Select',
    componentProps: {
<%if "" != c.DictType%>
        options: getDictOptions(DICT_TYPE.<%c.DictTypeUpper%>, '<%dictMethod%>'),
<%else%>
        options:[],
<%end%>
    },
<%else if c.HtmlType == "checkbox"%>
    component: 'Checkbox',
    componentProps: {
<%if "" != c.DictType%>
        options: getDictOptions(DICT_TYPE.<%c.DictTypeUpper%>, '<%dictMethod%>'),
<%else%>
        options:[],
<%end%>
    },
<%else if c.HtmlType == "radio"%>
    component: 'RadioButtonGroup',
    componentProps: {
<%if "" != c.DictType%>
        options: getDictOptions(DICT_TYPE.<%c.DictTypeUpper%>, '<%dictMethod%>'),
<%else%>
        options:[],
<%end%>
    },
<%else if c.HtmlType == "datetime"%>
    component: 'DatePicker',
    componentProps: {
      showTime: true,
      format: 'YYYY-MM-DD HH:mm:ss',
      valueFormat: 'x',
    },
<%else if c.HtmlType == "textarea"%>
    component: 'InputTextArea',
<%end%>
  },
<%end%>
<%end%>
<%end%>
]

export const updateFormSchema: FormSchema[] = [
  {
    label: '编号',
    field: 'id',
    show: false,
    component: 'Input',
  },
<%for c in Columns%>
<%if c.UpdateOperation%>
<%if c.JavaType == "Integer" || c.JavaType == "Long" || c.JavaType == "Byte" || c.JavaType == "Short"%>
<%dictMethod = "number"%>
<%else if c.JavaType == "String"%>
<%dictMethod = "string"%>
<%else if c.JavaType == "Boolean"%>
<%dictMethod = "boolean"%>
<%end%>
<%if !c.PrimaryKey%>
  {
    label: '<%c.ColumnComment%>',
    field: '<%c.JavaField%>',
<%if (c.CreateOperation || c.UpdateOperation) && !c.Nullable && !c.PrimaryKey%>
    required: true,
<%end%>
<%if c.HtmlType == "input"%>
    component: 'Input',
<%else if c.HtmlType == "imageUpload"%>
    component: 'FileUpload',
    componentProps: {
      fileType: 'image',
      maxCount: 1,
    },
<%else if c.HtmlType == "fileUpload"%>
    component: 'FileUpload',
    componentProps: {
      fileType: 'file',
      maxCount: 1,
    },
<%else if c.HtmlType == "editor"%>
    component: 'Editor',
<%else if c.HtmlType == "select"%>
    component: 'Select',
    componentProps: {
<%if "" != c.DictType%>
      options: getDictOptions(DICT_TYPE.<%c.DictTypeUpper%>, '<%dictMethod%>'),
<%else%>
      options:[],
<%end%>
    },
<%else if c.HtmlType == "checkbox"%>
    component: 'Checkbox',
    componentProps: {
<%if "" != c.DictType%>
      options: getDictOptions(DICT_TYPE.<%c.DictTypeUpper%>, '<%dictMethod%>'),
<%else%>
      options:[],
<%end%>
    },
<%else if c.HtmlType == "radio"%>
    component: 'RadioButtonGroup',
    componentProps: {
<%if "" != c.DictType%>
      options: getDictOptions(DICT_TYPE.<%c.DictTypeUpper%>, '<%dictMethod%>'),
<%else%>
      options:[],
<%end%>
    },
<%else if c.HtmlType == "datetime"%>
    component: 'DatePicker',
    componentProps: {
      showTime: true,
      format: 'YYYY-MM-DD HH:mm:ss',
      valueFormat: 'x',
    },
<%else if c.HtmlType == "textarea"%>
    component: 'InputTextArea',
<%end%>
  },
<%end%>
<%end%>
<%end%>
]