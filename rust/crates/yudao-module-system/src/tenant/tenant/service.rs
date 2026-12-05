use sea_orm::DatabaseConnection;
use yudao_framework::Result;

use super::repo;
use crate::entity::tenant;

#[derive(Clone)]
pub(super) struct TenantService {
    db: DatabaseConnection,
}

impl TenantService {
    pub(super) fn new(db: DatabaseConnection) -> Self {
        Self { db }
    }

    pub(super) async fn get_tenant_by_name(&self, name: &str) -> Result<Option<tenant::Model>> {
        repo::select_by_name(&self.db, name).await
    }
}
