<script lang="ts" setup>
import <?= $ctx->simpleClassName ?>Modal from './<?= $ctx->simpleClassName ?>Modal.vue'
import { columns, searchFormSchema } from './<?= $ctx->classNameVar ?>.data'
import { ref } from 'vue'
import { useI18n } from '@/hooks/web/useI18n'
import { useMessage } from '@/hooks/web/useMessage'
import { useModal } from '@/components/Modal'
import { IconEnum } from '@/enums/appEnum'
import { BasicTable, TableAction, useTable } from '@/components/Table'
import {
  delete<?= $ctx->simpleClassName ?>,
  export<?= $ctx->simpleClassName ?>,
  get<?= $ctx->simpleClassName ?>Page,
} from '@/api/<?= $ctx->table->moduleName ?>/<?= $ctx->table->businessName ?>'

defineOptions({ name: '<?= $ctx->table->className ?>' })

const { t } = useI18n()
const { createConfirm, createMessage } = useMessage()
const [registerModal, { openModal }] = useModal()

const [registerTable, { getForm, reload }] = useTable({
  title: '<?= $ctx->table->classComment ?>列表',
  api: get<?= $ctx->simpleClassName ?>Page,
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
      await export<?= $ctx->simpleClassName ?>(getForm().getFieldsValue())
      createMessage.success(t('common.exportSuccessText'))
    },
  })
}

async function handleDelete(record: Recordable) {
  await delete<?= $ctx->simpleClassName ?>(record.id)
  createMessage.success(t('common.delSuccessText'))
  reload()
}
</script>
<template>
  <div>
    <BasicTable @register="registerTable">
      <template #toolbar>
        <a-button type="primary" v-auth="['<?= $ctx->permissionPrefix ?>:create']" :preIcon="IconEnum.ADD" @click="handleCreate">
          {{ t('action.create') }}
        </a-button>
        <a-button v-auth="['<?= $ctx->permissionPrefix ?>:export']" :preIcon="IconEnum.EXPORT" @click="handleExport">
          {{ t('action.export') }}
        </a-button>
      </template>
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'action'">
          <TableAction
            :actions="[
              { icon: IconEnum.EDIT, label: t('action.edit'), auth: '<?= $ctx->permissionPrefix ?>:update', onClick: handleEdit.bind(null, record) },
              {
                icon: IconEnum.DELETE,
                danger: true,
                label: t('action.delete'),
                auth: '<?= $ctx->permissionPrefix ?>:delete',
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
    <<?= $ctx->simpleClassName ?>Modal @register="registerModal" @success="reload()" />
  </div>
</template>