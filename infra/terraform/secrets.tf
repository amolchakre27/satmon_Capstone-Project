resource "azurerm_key_vault" "kv" {
  name                       = "kv-${local.name}"
  resource_group_name        = azurerm_resource_group.rg.name
  location                   = var.location
  tenant_id                  = data.azurerm_client_config.me.tenant_id
  sku_name                   = "standard"
  rbac_authorization_enabled = true
  soft_delete_retention_days = 7
  tags                       = local.tags
}

resource "azurerm_role_assignment" "kv_admin" {
  scope                = azurerm_key_vault.kv.id
  role_definition_name = "Key Vault Secrets Officer"
  principal_id         = data.azurerm_client_config.me.object_id
}

resource "azurerm_user_assigned_identity" "app" {
  name                = "id-${local.name}"
  resource_group_name = azurerm_resource_group.rg.name
  location            = var.location
}

resource "azurerm_role_assignment" "kv_reader" {
  scope                = azurerm_key_vault.kv.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = azurerm_user_assigned_identity.app.principal_id
}

locals {
  secrets = {
    redis-url          = "rediss://:${urlencode(azurerm_managed_redis.redis.default_database[0].primary_access_key)}@${azurerm_managed_redis.redis.hostname}:10000/0"
    redis-key          = azurerm_managed_redis.redis.default_database[0].primary_access_key
    mongo-uri          = azurerm_cosmosdb_account.mongo.primary_mongodb_connection_string
    cassandra-password = azurerm_cosmosdb_account.cassandra.primary_key
    neo4j-password     = var.neo4j_password
    jwt-secret         = var.jwt_secret
    api-clients        = var.api_clients
  }
  secret_names = toset(["redis-url", "redis-key", "mongo-uri", "cassandra-password", "neo4j-password", "jwt-secret", "api-clients"])
}

resource "azurerm_key_vault_secret" "s" {
  for_each     = local.secret_names
  name         = each.key
  value        = local.secrets[each.key]
  key_vault_id = azurerm_key_vault.kv.id
  depends_on   = [azurerm_role_assignment.kv_admin]
}
