//! `infra_codegen_table`，对应 Java `CodegenTableDO`（`@TenantIgnore`）。`deleted` 不映射，读写经 `yudao_framework::db`。

use sea_orm::entity::prelude::*;

#[derive(Clone, Debug, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "infra_codegen_table")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i64,
    pub data_source_config_id: i64,
    pub scene: i16,
    pub table_name: String,
    pub table_comment: String,
    pub remark: Option<String>,
    pub module_name: String,
    pub business_name: String,
    pub class_name: String,
    pub class_comment: String,
    pub author: String,
    pub template_type: i16,
    pub front_type: i16,
    pub parent_menu_id: Option<i64>,
    pub master_table_id: Option<i64>,
    pub sub_join_column_id: Option<i64>,
    pub sub_join_many: Option<bool>,
    pub tree_parent_column_id: Option<i64>,
    pub tree_name_column_id: Option<i64>,
    pub creator: Option<String>,
    pub create_time: DateTime,
    pub updater: Option<String>,
    pub update_time: DateTime,
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {}

impl ActiveModelBehavior for ActiveModel {}
