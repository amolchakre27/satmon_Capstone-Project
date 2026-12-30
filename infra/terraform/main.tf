terraform {
  required_version = ">= 1.7"
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = "~> 4.54" }
    random  = { source = "hashicorp/random", version = "~> 3.6" }
  }
  # State holds secrets: keep it in an access-controlled storage account.
  backend "azurerm" {}
}

provider "azurerm" {
  features {}
}

data "azurerm_client_config" "me" {}

resource "random_string" "suffix" {
  length  = 5
  special = false
  upper   = false
}

locals {
  name = "${var.project}-${random_string.suffix.result}"
  tags = { project = var.project, environment = var.environment }
}

resource "azurerm_resource_group" "rg" {
  name     = "rg-${local.name}"
  location = var.location
  tags     = local.tags
}
