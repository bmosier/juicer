targetScope = 'resourceGroup'

@description('Deployment environment name (e.g. dev, prod).')
@allowed(['dev', 'staging', 'prod'])
param environment string = 'dev'

@description('Azure region for all resources.')
param location string = resourceGroup().location

@description('Short workload name used for resource naming.')
param workloadName string = 'juicer'

@description('Target UPN domain to monitor (e.g. contoso.com).')
param upnDomainFilter string = 'contoso.com'

@description('Base URL of the Jira Cloud site.')
param jiraBaseUrl string = 'https://your-org.atlassian.net'

@description('Jira automation user email.')
param jiraEmail string = 'automation@contoso.com'

@description('Jira Service Desk project key for New Hire & Offboarding tickets.')
param jiraServiceDeskProject string = 'ITSD'

@description('Jira Alert project key for untracked identity changes.')
param jiraAlertProject string = 'IAMALERT'

@description('Jira custom field ID storing EmployeeId.')
param jiraEmployeeIdField string = 'customfield_10100'

var suffix = '${workloadName}-${environment}-${location}'
var storageName = toLower(replace('st${workloadName}${environment}${uniqueString(resourceGroup().id)}', '-', ''))

module storage 'modules/storage.bicep' = {
  name: 'deploy-storage'
  params: {
    storageAccountName: take(storageName, 24)
    location: location
  }
}

module eventhub 'modules/eventhub.bicep' = {
  name: 'deploy-eventhub'
  params: {
    namespaceName: 'evhns-${suffix}'
    location: location
  }
}

module keyvault 'modules/keyvault.bicep' = {
  name: 'deploy-keyvault'
  params: {
    keyVaultName: take('kv-${workloadName}-${environment}-${uniqueString(resourceGroup().id)}', 24)
    location: location
  }
}

module functionapp 'modules/functionapp.bicep' = {
  name: 'deploy-functionapp'
  params: {
    functionAppName: 'func-${suffix}'
    planName: 'asp-${suffix}'
    appInsightsName: 'appi-${suffix}'
    location: location
    storageAccountName: storage.outputs.storageAccountName
    storageTableEndpoint: storage.outputs.tableEndpoint
    eventHubNamespaceName: eventhub.outputs.namespaceName
    eventHubFullyQualifiedNamespace: eventhub.outputs.fullyQualifiedNamespace
    entraEventHubName: eventhub.outputs.entraEventHubName
    jiraEventHubName: eventhub.outputs.jiraEventHubName
    keyVaultName: keyvault.outputs.keyVaultName
    keyVaultUri: keyvault.outputs.keyVaultUri
    upnDomainFilter: upnDomainFilter
    jiraBaseUrl: jiraBaseUrl
    jiraEmail: jiraEmail
    jiraServiceDeskProject: jiraServiceDeskProject
    jiraAlertProject: jiraAlertProject
    jiraEmployeeIdField: jiraEmployeeIdField
  }
}

output functionAppName string = functionapp.outputs.functionAppName
output functionAppPrincipalId string = functionapp.outputs.principalId
output eventHubNamespace string = eventhub.outputs.namespaceName
output storageAccountName string = storage.outputs.storageAccountName
output keyVaultUri string = keyvault.outputs.keyVaultUri
