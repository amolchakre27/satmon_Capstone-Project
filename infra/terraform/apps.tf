resource "azurerm_container_registry" "acr" {
  name                = replace("acr${local.name}", "-", "")
  resource_group_name = azurerm_resource_group.rg.name
  location            = var.location
  sku                 = "Basic"
  admin_enabled       = false
}

resource "azurerm_role_assignment" "acr_pull" {
  scope                = azurerm_container_registry.acr.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.app.principal_id
}

resource "azurerm_container_app_environment" "env" {
  name                       = "cae-${local.name}"
  resource_group_name        = azurerm_resource_group.rg.name
  location                   = var.location
  logs_destination           = "log-analytics"
  log_analytics_workspace_id = azurerm_log_analytics_workspace.logs.id
  infrastructure_subnet_id   = azurerm_subnet.apps.id
  tags                       = local.tags
  workload_profile {
    name                  = "Consumption"
    workload_profile_type = "Consumption"
  }
}

locals {
  image = "${azurerm_container_registry.acr.login_server}/satmon:${var.image_tag}"
  plain_env = {
    CASSANDRA_HOSTS = "${azurerm_cosmosdb_account.cassandra.name}.cassandra.cosmos.azure.com"
    CASSANDRA_PORT  = "10350"
    CASSANDRA_TLS   = "true"
    CASSANDRA_USER  = azurerm_cosmosdb_account.cassandra.name
    NEO4J_URI       = var.neo4j_uri
    NEO4J_USER      = var.neo4j_user
    MANAGED_SCHEMA  = "true"
  }
  secret_env = {
    REDIS_URL          = "redis-url"
    MONGO_URI          = "mongo-uri"
    CASSANDRA_PASSWORD = "cassandra-password"
    NEO4J_PASSWORD     = "neo4j-password"
    JWT_SECRET         = "jwt-secret"
    CLIENTS            = "api-clients"
  }
  apps = var.deploy_apps ? {
    api       = { command = null, min = 2, max = 6 }
    ingestion = { command = ["python", "-m", "satmon.ingestion.worker"], min = 1, max = 8 }
    alert     = { command = ["python", "-m", "satmon.alert.worker"], min = 1, max = 3 }
  } : {}
}

resource "azurerm_container_app" "app" {
  for_each                     = local.apps
  name                         = "ca-${each.key}"
  resource_group_name          = azurerm_resource_group.rg.name
  container_app_environment_id = azurerm_container_app_environment.env.id
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"
  tags                         = local.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.app.id]
  }
  registry {
    server   = azurerm_container_registry.acr.login_server
    identity = azurerm_user_assigned_identity.app.id
  }
  dynamic "secret" {
    for_each = local.secret_names
    content {
      name                = secret.value
      key_vault_secret_id = azurerm_key_vault_secret.s[secret.value].versionless_id
      identity            = azurerm_user_assigned_identity.app.id
    }
  }

  dynamic "ingress" {
    for_each = each.key == "api" ? [1] : []
    content {
      external_enabled           = true
      target_port                = 8000
      allow_insecure_connections = false
      traffic_weight {
        latest_revision = true
        percentage      = 100
      }
    }
  }

  template {
    min_replicas = each.value.min
    max_replicas = each.value.max
    container {
      name    = each.key
      image   = local.image
      cpu     = 0.5
      memory  = "1Gi"
      command = each.value.command
      dynamic "env" {
        for_each = local.plain_env
        content {
          name  = env.key
          value = env.value
        }
      }
      dynamic "env" {
        for_each = local.secret_env
        content {
          name        = env.key
          secret_name = env.value
        }
      }
    }
    dynamic "http_scale_rule" {
      for_each = each.key == "api" ? [1] : []
      content {
        name                = "http"
        concurrent_requests = "50"
      }
    }
    dynamic "custom_scale_rule" {
      for_each = each.key == "ingestion" ? [1] : []
      content {
        name             = "stream-lag"
        custom_rule_type = "redis-streams"
        metadata = {
          address       = "${azurerm_managed_redis.redis.hostname}:10000"
          stream        = "telemetry.raw"
          consumerGroup = "ingestion"
          lagCount      = "500"
          enableTLS     = "true"
        }
        authentication {
          secret_name       = "redis-key"
          trigger_parameter = "password"
        }
      }
    }
  }
  depends_on = [azurerm_role_assignment.kv_reader, azurerm_role_assignment.acr_pull, azurerm_private_endpoint.pe]
}

# One-off job that loads the Neo4j graph: az containerapp job start -n job-init -g <rg>
resource "azurerm_container_app_job" "init" {
  count                        = var.deploy_apps ? 1 : 0
  name                         = "job-init"
  resource_group_name          = azurerm_resource_group.rg.name
  location                     = var.location
  container_app_environment_id = azurerm_container_app_environment.env.id
  workload_profile_name        = "Consumption"
  replica_timeout_in_seconds   = 600
  manual_trigger_config {
    parallelism              = 1
    replica_completion_count = 1
  }
  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.app.id]
  }
  registry {
    server   = azurerm_container_registry.acr.login_server
    identity = azurerm_user_assigned_identity.app.id
  }
  secret {
    name                = "neo4j-password"
    key_vault_secret_id = azurerm_key_vault_secret.s["neo4j-password"].versionless_id
    identity            = azurerm_user_assigned_identity.app.id
  }
  template {
    container {
      name    = "init"
      image   = local.image
      cpu     = 0.5
      memory  = "1Gi"
      command = ["python", "-m", "satmon.tools.init_db"]
      dynamic "env" {
        for_each = local.plain_env
        content {
          name  = env.key
          value = env.value
        }
      }
      env {
        name        = "NEO4J_PASSWORD"
        secret_name = "neo4j-password"
      }
    }
  }
  depends_on = [azurerm_role_assignment.kv_reader, azurerm_role_assignment.acr_pull]
}
