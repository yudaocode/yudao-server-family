/**
 * 短信模板、短信日志导出（SmsTemplateController#exportSmsTemplateExcel、SmsLogController#exportSmsLogExcel）。
 * 短信模板的「短信签名」列在 Java 里是模板类型（`type`，字典 system_sms_template_type）。短信日志的「短信参数」是 JsonConvert
 * （`JsonUtils.toJsonString`）；验证码模板的验证码与分页一样遮蔽（`logResp`）。
 */
import type { ExcelSheetDef, ExcelWriteContext } from '../../framework/excel/excel-column.js';
import { dateTimeColumn, dictColumn, longColumn, stringColumn } from '../../framework/excel/excel-column.js';
import { exportPageExcel } from '../../framework/excel/excel-export.js';
import type { ExcelDownload } from '../../framework/excel/excel-writer.js';
import { ExcelDictTypes } from '../enums/excel-dict-types.js';
import { logResp, type SmsLogRespVO } from './sms.dto.js';
import type { SmsLog, SmsLogPageQuery, SmsTemplate, SmsTemplatePageQuery } from './sms.repository.js';
import type { SmsService } from './sms.service.js';

/** `短信模板.xls`，工作表「数据」。 */
export const SMS_TEMPLATE_EXCEL: ExcelSheetDef<SmsTemplate> = {
  fileName: '短信模板.xls',
  sheetName: '数据',
  columns: [
    longColumn('编号', (row) => row.id),
    dictColumn('短信签名', ExcelDictTypes.SMS_TEMPLATE_TYPE, (row) => row.type),
    dictColumn('开启状态', ExcelDictTypes.COMMON_STATUS, (row) => row.status),
    stringColumn('模板编码', (row) => row.code),
    stringColumn('模板名称', (row) => row.name),
    stringColumn('模板内容', (row) => row.content),
    stringColumn('备注', (row) => row.remark),
    stringColumn('短信 API 的模板编号', (row) => row.apiTemplateId),
    longColumn('短信渠道编号', (row) => row.channelId),
    dictColumn('短信渠道编码', ExcelDictTypes.SMS_CHANNEL_CODE, (row) => row.channelCode),
    dateTimeColumn('创建时间', (row) => row.createTime),
  ],
};

/** `短信日志.xls`，工作表「数据」；行是遮蔽验证码之后的 SmsLogRespVO。 */
export const SMS_LOG_EXCEL: ExcelSheetDef<SmsLogRespVO> = {
  fileName: '短信日志.xls',
  sheetName: '数据',
  columns: [
    longColumn('编号', (row) => row.id),
    longColumn('短信渠道编号', (row) => row.channelId),
    stringColumn('短信渠道编码', (row) => row.channelCode),
    longColumn('模板编号', (row) => row.templateId),
    stringColumn('模板编码', (row) => row.templateCode),
    dictColumn('短信类型', ExcelDictTypes.SMS_TEMPLATE_TYPE, (row) => row.templateType),
    stringColumn('短信内容', (row) => row.templateContent),
    // JsonConvert：值为 null 时 Fesod 不调用转换器，为空单元格
    stringColumn('短信参数', (row) => (row.templateParams.isNull ? null : row.templateParams.toJson())),
    stringColumn('短信 API 的模板编号', (row) => row.apiTemplateId),
    stringColumn('手机号', (row) => row.mobile),
    longColumn('用户编号', (row) => row.userId),
    dictColumn('用户类型', ExcelDictTypes.USER_TYPE, (row) => row.userType),
    dictColumn('发送状态', ExcelDictTypes.SMS_SEND_STATUS, (row) => row.sendStatus),
    dateTimeColumn('发送时间', (row) => row.sendTime),
    stringColumn('短信 API 发送结果的编码', (row) => row.apiSendCode),
    stringColumn('短信 API 发送失败的提示', (row) => row.apiSendMsg),
    stringColumn('短信 API 发送返回的唯一请求 ID', (row) => row.apiRequestId),
    stringColumn('短信 API 发送返回的序号', (row) => row.apiSerialNo),
    dictColumn('接收状态', ExcelDictTypes.SMS_RECEIVE_STATUS, (row) => row.receiveStatus),
    dateTimeColumn('接收时间', (row) => row.receiveTime),
    stringColumn('API 接收结果的编码', (row) => row.apiReceiveCode),
    stringColumn('API 接收结果的说明', (row) => row.apiReceiveMsg),
    dateTimeColumn('创建时间', (row) => row.createTime),
  ],
};

/** `GET /system/sms-template/export-excel`：权限 system:sms-template:export，`@Valid SmsTemplatePageReqVO`。 */
export function exportSmsTemplateExcel(
  sms: Pick<SmsService, 'getSmsTemplatePage'>,
  query: SmsTemplatePageQuery,
  context: ExcelWriteContext,
): Promise<ExcelDownload> {
  return exportPageExcel(SMS_TEMPLATE_EXCEL, query, (q) => sms.getSmsTemplatePage(q), context);
}

/** `GET /system/sms-log/export-excel`：权限 system:sms-log:export，`@Valid SmsLogPageReqVO`。 */
export function exportSmsLogExcel(
  sms: Pick<SmsService, 'getSmsLogPage'>,
  query: SmsLogPageQuery,
  context: ExcelWriteContext,
): Promise<ExcelDownload> {
  return exportPageExcel(
    SMS_LOG_EXCEL,
    query,
    async (q) => {
      const page = await sms.getSmsLogPage(q);
      return { list: page.list.map((row: SmsLog) => logResp(row)), total: page.total };
    },
    context,
  );
}
