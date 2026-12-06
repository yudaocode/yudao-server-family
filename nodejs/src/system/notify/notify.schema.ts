/**
 * 站内信的租户作用域。表名、启动时的表结构要求、错误码在 entity/tables.ts、schema.ts、error-code.ts。
 *
 *   - system_notify_template：NotifyTemplateDO 标注 @TenantIgnore，所有租户共用，表里没有 tenant_id 列；
 *   - system_notify_message：继承 BaseDO（带 tenant_id），按租户隔离，发送时写入当前请求的租户。
 */
import { TenantScope } from '../../framework/tenant/tenant-scope.js';

/** NotifyTemplateDO 的 @TenantIgnore：模板的查询与写入不带租户条件。 */
export const NOTIFY_TEMPLATE_SCOPE = TenantScope.ignore('NotifyTemplateDO 标注 @TenantIgnore，站内信模板所有租户共用');
