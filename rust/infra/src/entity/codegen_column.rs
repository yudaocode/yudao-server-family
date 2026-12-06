//! `infra_codegen_column`，对应 Java `CodegenColumnDO`（`@TenantIgnore`）。`deleted` 不映射，读写经 `yudao_framework::db`。

use sea_orm::entity::prelude::*;

#[derive(Clone, Debug, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "infra_codegen_column")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i64,
    pub table_id: i64,
    pub column_name: String,
    pub data_type: String,
    pub column_comment: String,
    pub nullable: bool,
    pub primary_key: bool,
    pub ordinal_position: i32,
    pub java_type: String,
    pub java_field: String,
    pub dict_type: Option<String>,
    pub example: Option<String>,
    pub create_operation: bool,
    pub update_operation: bool,
    pub list_operation: bool,
    pub list_operation_condition: String,
    pub list_operation_result: bool,
    pub html_type: String,
    pub creator: Option<String>,
    pub create_time: DateTime,
    pub updater: Option<String>,
    pub update_time: DateTime,
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {}

impl ActiveModelBehavior for ActiveModel {}
