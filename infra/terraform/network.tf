resource "azurerm_virtual_network" "vnet" {
  name                = "vnet-${local.name}"
  resource_group_name = azurerm_resource_group.rg.name
  location            = var.location
  address_space       = ["10.20.0.0/16"]
  tags                = local.tags
}

resource "azurerm_subnet" "apps" {
  name                 = "apps"
  resource_group_name  = azurerm_resource_group.rg.name
  virtual_network_name = azurerm_virtual_network.vnet.name
  address_prefixes     = ["10.20.0.0/23"]
  delegation {
    name = "aca"
    service_delegation {
      name    = "Microsoft.App/environments"
      actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
    }
  }
}

resource "azurerm_subnet" "data" {
  name                 = "data"
  resource_group_name  = azurerm_resource_group.rg.name
  virtual_network_name = azurerm_virtual_network.vnet.name
  address_prefixes     = ["10.20.2.0/24"]
}

locals {
  private_targets = {
    mongo     = { zone = "privatelink.mongo.cosmos.azure.com", id = azurerm_cosmosdb_account.mongo.id, group = "MongoDB" }
    cassandra = { zone = "privatelink.cassandra.cosmos.azure.com", id = azurerm_cosmosdb_account.cassandra.id, group = "Cassandra" }
    redis     = { zone = "privatelink.redis.azure.net", id = azurerm_managed_redis.redis.id, group = "redisEnterprise" }
  }
}

resource "azurerm_private_dns_zone" "zone" {
  for_each            = local.private_targets
  name                = each.value.zone
  resource_group_name = azurerm_resource_group.rg.name
}

resource "azurerm_private_dns_zone_virtual_network_link" "link" {
  for_each              = local.private_targets
  name                  = "link-${each.key}"
  resource_group_name   = azurerm_resource_group.rg.name
  private_dns_zone_name = azurerm_private_dns_zone.zone[each.key].name
  virtual_network_id    = azurerm_virtual_network.vnet.id
}

resource "azurerm_private_endpoint" "pe" {
  for_each            = local.private_targets
  name                = "pe-${each.key}-${local.name}"
  resource_group_name = azurerm_resource_group.rg.name
  location            = var.location
  subnet_id           = azurerm_subnet.data.id
  private_service_connection {
    name                           = each.key
    private_connection_resource_id = each.value.id
    subresource_names              = [each.value.group]
    is_manual_connection           = false
  }
  private_dns_zone_group {
    name                 = "default"
    private_dns_zone_ids = [azurerm_private_dns_zone.zone[each.key].id]
  }
}
