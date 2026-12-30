resource "azurerm_log_analytics_workspace" "logs" {
  name                = "log-${local.name}"
  resource_group_name = azurerm_resource_group.rg.name
  location            = var.location
  sku                 = "PerGB2018"
  retention_in_days   = 30
  daily_quota_gb      = 1
  tags                = local.tags
}

resource "azurerm_monitor_action_group" "ops" {
  name                = "ag-${local.name}"
  resource_group_name = azurerm_resource_group.rg.name
  short_name          = "satops"
  email_receiver {
    name          = "ops"
    email_address = var.alert_email
  }
}

resource "azurerm_monitor_diagnostic_setting" "kv_audit" {
  name                       = "audit"
  target_resource_id         = azurerm_key_vault.kv.id
  log_analytics_workspace_id = azurerm_log_analytics_workspace.logs.id
  enabled_log {
    category = "AuditEvent"
  }
}

locals {
  log_alerts = {
    ingestion-failures = "ContainerAppConsoleLogs_CL | extend j = parse_json(Log_s) | where j.event in ('processing_failed', 'dead_lettered', 'redis_unavailable')"
    ingestion-latency  = "ContainerAppConsoleLogs_CL | extend j = parse_json(Log_s) | where j.event == 'packet_processed' and tolong(j.lag_ms) > 5000"
    critical-telemetry = "ContainerAppConsoleLogs_CL | extend j = parse_json(Log_s) | where j.event == 'alert_raised' and j.severity == 'critical'"
  }
}

# Created with the apps, because the log table does not exist before they write to it.
resource "azurerm_monitor_scheduled_query_rules_alert_v2" "log" {
  for_each              = var.deploy_apps ? local.log_alerts : {}
  name                  = "alert-${each.key}"
  resource_group_name   = azurerm_resource_group.rg.name
  location              = var.location
  scopes                = [azurerm_log_analytics_workspace.logs.id]
  severity              = 2
  evaluation_frequency  = "PT5M"
  window_duration       = "PT5M"
  skip_query_validation = true
  criteria {
    query                   = each.value
    time_aggregation_method = "Count"
    operator                = "GreaterThan"
    threshold               = 0
  }
  action {
    action_groups = [azurerm_monitor_action_group.ops.id]
  }
}

resource "azurerm_application_insights_workbook" "ops" {
  name                = uuidv5("url", "workbook-${local.name}")
  resource_group_name = azurerm_resource_group.rg.name
  location            = var.location
  display_name        = "Satellite ingestion health"
  data_json = jsonencode({
    version = "Notebook/1.0"
    items = [for title, query in {
      "Packets per minute"   = "ContainerAppConsoleLogs_CL | extend j=parse_json(Log_s) | where j.event=='packet_processed' | summarize count() by bin(TimeGenerated,1m) | render timechart"
      "p95 lag (ms)"         = "ContainerAppConsoleLogs_CL | extend j=parse_json(Log_s) | where j.event=='packet_processed' | summarize percentile(tolong(j.lag_ms),95) by bin(TimeGenerated,1m) | render timechart"
      "Alerts per satellite" = "ContainerAppConsoleLogs_CL | extend j=parse_json(Log_s) | where j.event=='alert_raised' | summarize count() by tostring(j.satellite_id), tostring(j.severity)"
      } : {
      type = 3
      content = {
        version      = "KqlItem/1.0"
        title        = title
        query        = query
        queryType    = 0
        resourceType = "microsoft.operationalinsights/workspaces"
      }
    }]
    fallbackResourceIds = [azurerm_log_analytics_workspace.logs.id]
  })
}

resource "azurerm_consumption_budget_resource_group" "budget" {
  name              = "budget-${local.name}"
  resource_group_id = azurerm_resource_group.rg.id
  amount            = var.monthly_budget
  time_grain        = "Monthly"
  time_period {
    start_date = var.budget_start
  }
  dynamic "notification" {
    for_each = { actual = 80, forecast = 100 }
    content {
      threshold      = notification.value
      operator       = "GreaterThan"
      threshold_type = notification.key == "actual" ? "Actual" : "Forecasted"
      contact_emails = [var.alert_email]
    }
  }
}
