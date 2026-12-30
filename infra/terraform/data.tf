# ---- MongoDB API (documents) ----
resource "azurerm_cosmosdb_account" "mongo" {
  name                          = "mongo-${local.name}"
  resource_group_name           = azurerm_resource_group.rg.name
  location                      = var.location
  offer_type                    = "Standard"
  kind                          = "MongoDB"
  mongo_server_version          = "7.0"
  automatic_failover_enabled    = var.secondary_location != null
  public_network_access_enabled = false
  minimal_tls_version           = "Tls12"
  tags                          = local.tags
  capabilities {
    name = "EnableMongo"
  }
  consistency_policy {
    consistency_level = "Session"
  }
  geo_location {
    location          = var.location
    failover_priority = 0
  }
  dynamic "geo_location" {
    for_each = var.secondary_location == null ? [] : [var.secondary_location]
    content {
      location          = geo_location.value
      failover_priority = 1
    }
  }
}

resource "azurerm_cosmosdb_mongo_database" "db" {
  name                = "satmon"
  resource_group_name = azurerm_resource_group.rg.name
  account_name        = azurerm_cosmosdb_account.mongo.name
}

resource "azurerm_cosmosdb_mongo_collection" "col" {
  for_each = {
    telemetry = { ttl = 7776000, indexes = [["satellite_id", "ts"]] }
    alerts    = { ttl = -1, indexes = [["satellite_id", "ts"], ["ts"]] }
  }
  name                = each.key
  resource_group_name = azurerm_resource_group.rg.name
  account_name        = azurerm_cosmosdb_account.mongo.name
  database_name       = azurerm_cosmosdb_mongo_database.db.name
  shard_key           = "satellite_id"
  default_ttl_seconds = each.value.ttl
  autoscale_settings {
    max_throughput = 1000
  }
  index {
    keys   = ["_id"]
    unique = true
  }
  dynamic "index" {
    for_each = each.value.indexes
    content {
      keys = index.value
    }
  }
}

# ---- Cassandra API (time series) ----
resource "azurerm_cosmosdb_account" "cassandra" {
  name                          = "cass-${local.name}"
  resource_group_name           = azurerm_resource_group.rg.name
  location                      = var.location
  offer_type                    = "Standard"
  kind                          = "GlobalDocumentDB"
  automatic_failover_enabled    = var.secondary_location != null
  public_network_access_enabled = false
  minimal_tls_version           = "Tls12"
  tags                          = local.tags
  capabilities {
    name = "EnableCassandra"
  }
  consistency_policy {
    consistency_level = "Session"
  }
  geo_location {
    location          = var.location
    failover_priority = 0
  }
  dynamic "geo_location" {
    for_each = var.secondary_location == null ? [] : [var.secondary_location]
    content {
      location          = geo_location.value
      failover_priority = 1
    }
  }
}

resource "azurerm_cosmosdb_cassandra_keyspace" "ks" {
  name                = "satmon"
  resource_group_name = azurerm_resource_group.rg.name
  account_name        = azurerm_cosmosdb_account.cassandra.name
}

resource "azurerm_cosmosdb_cassandra_table" "telemetry" {
  name                  = "telemetry_by_sensor"
  cassandra_keyspace_id = azurerm_cosmosdb_cassandra_keyspace.ks.id
  default_ttl           = 31536000
  autoscale_settings {
    max_throughput = 1000
  }
  schema {
    dynamic "column" {
      for_each = {
        satellite_id = "text", sensor_id = "text", day = "date", ts = "timestamp", packet_id = "text",
        module_id    = "text", metric = "text", value = "double", unit = "text"
      }
      content {
        name = column.key
        type = column.value
      }
    }
    partition_key {
      name = "satellite_id"
    }
    partition_key {
      name = "sensor_id"
    }
    partition_key {
      name = "day"
    }
    cluster_key {
      name     = "ts"
      order_by = "Desc"
    }
    cluster_key {
      name     = "packet_id"
      order_by = "Asc"
    }
  }
}

# ---- Redis (streams + hot state) ----
resource "azurerm_managed_redis" "redis" {
  name                      = "redis-${local.name}"
  resource_group_name       = azurerm_resource_group.rg.name
  location                  = var.location
  sku_name                  = "Balanced_B0"
  high_availability_enabled = true
  public_network_access     = "Disabled"
  tags                      = local.tags
  default_database {
    access_keys_authentication_enabled            = true
    client_protocol                               = "Encrypted"
    clustering_policy                             = "NoCluster"
    eviction_policy                               = "NoEviction" # never evict queued telemetry
    persistence_append_only_file_backup_frequency = "1s"
  }
}
