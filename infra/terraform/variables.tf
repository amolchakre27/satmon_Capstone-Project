variable "project" {
  type    = string
  default = "satmon"
}
variable "environment" {
  type    = string
  default = "dev"
}
variable "location" {
  type    = string
  default = "centralindia"
}
variable "secondary_location" {
  type        = string
  default     = null
  description = "Set (e.g. southindia) to add a Cosmos DB replica with automatic failover."
}
variable "alert_email" {
  type = string
}
variable "monthly_budget" {
  type        = number
  default     = 150
  description = "In the subscription's billing currency."
}
variable "budget_start" {
  type        = string
  description = "First day of the current month, e.g. 2027-01-01T00:00:00Z"
}
variable "deploy_apps" {
  type        = bool
  default     = false
  description = "Set true after the image has been pushed to the registry."
}
variable "image_tag" {
  type    = string
  default = "latest"
}
variable "neo4j_uri" {
  type        = string
  description = "Neo4j Aura URI (neo4j+s://...). Aura is created outside this module."
}
variable "neo4j_user" {
  type    = string
  default = "neo4j"
}
variable "neo4j_password" {
  type      = string
  sensitive = true
}
variable "jwt_secret" {
  type      = string
  sensitive = true
  validation {
    condition     = length(var.jwt_secret) >= 32
    error_message = "jwt_secret must be at least 32 characters."
  }
}
variable "api_clients" {
  type        = string
  sensitive   = true
  description = "id:secret:role,... with roles viewer, operator, ingestor, admin"
}
