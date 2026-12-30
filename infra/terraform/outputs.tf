output "resource_group" { value = azurerm_resource_group.rg.name }
output "registry_name" { value = azurerm_container_registry.acr.name }
output "api_url" { value = var.deploy_apps ? "https://${azurerm_container_app.app["api"].ingress[0].fqdn}" : null }
