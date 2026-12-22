//! 数据库通用辅助：连接、启动时的只读表结构检查、逻辑删除条件、单条查询、编号列表的 `IN` 处理，
//! 以及字段加解密（`encrypt`）。
//!
//! 业务 SQL 留在各功能的 repo 里，这里不出现业务表名。

mod connection;
mod dialect;
pub mod encrypt;
mod ids;
mod insert;
mod query;
mod schema;
mod soft_delete;

pub use connection::{connect, connect_options};
pub use dialect::{find_in_set, signed_id_select};
pub use ids::{present_ids, select_ids};
pub use insert::{
    insert, insert_get_id, insert_many, insert_returning, insert_with_sequence, request_id,
};
pub use query::{delete_batch_by_less_than, select_one};
pub use schema::{
    AFTER_IMPORT_SCRIPT, SchemaCheckError, SequenceTables, TableColumns, check_columns,
    check_sequences,
};
pub use soft_delete::{
    mark_deleted, mark_deleted_bool, mark_deleted_by, not_deleted, not_deleted_bool,
};
