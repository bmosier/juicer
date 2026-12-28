param functionAppName string
param planName string
param appInsightsName string
param location string
param storageAccountName string
param storageTableEndpoint string
param eventHubNamespaceName string
param eventHubFullyQualifiedNamespace string
param entraEventHubName string
param jiraEventHubName string
param keyVaultName string
param keyVaultUri string
param upnDomainFilter string
param jiraBaseUrl string
param jiraEmail string
param jiraServiceDeskProject string
param jiraAlertProject string
param jiraEmployeeIdField string

// Built-in Azure RBAC Role Definition IDs
var roleStorageBlobDataOwner = 'b7e6dc6d-f1e8-4753-8033-0f276bb0955b'
var roleStorageQueueDataContributor = '974c5e8b-45b9-4653-ba55-5f855dd0fb88'
var roleStorageTableDataContributor = '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3'
var roleEventHubsDataOwner = 'f526a384-b230-433a-b45c-95f59c4a2dec'
var roleKeyVaultSecretsUser = '4633458b-17de-408a-b874-0445c86b69e6'

resource storageAccount 'Microsoft.Storage/storageAccounts@2023-05-01' existing = {
  name: storageAccountName
}

resource eventHubNamespace 'Microsoft.EventHub/namespaces@2024-01-01' existing = {
  name: eventHubNamespaceName
}

resource keyVault 'Microsoft.KeyVault/vaults@2023-07-01' existing = {
  name: keyVaultName
}

resource appInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: appInsightsName
  location: location
  kind: 'web'
  properties: {
    Application_Type: 'web'
  }
}

resource hostingPlan 'Microsoft.Web/serverfarms@2023-12-01' = {
  name: planName
  location: location
  kind: 'functionapp'
  sku: {
    name: 'Y1'
    tier: 'Dynamic'
  }
  properties: {
    reserved: true
  }
}

resource functionApp 'Microsoft.Web/sites@2023-12-01' = {
  name: functionAppName
  location: location
  kind: 'functionapp,linux'
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    serverFarmId: hostingPlan.id
    httpsOnly: true
    siteConfig: {
      linuxFxVersion: 'PYTHON|3.11'
      minTlsVersion: '1.2'
      ftpsState: 'Disabled'
      appSettings: [
        { name: 'FUNCTIONS_EXTENSION_VERSION', value: '~4' }
        { name: 'FUNCTIONS_WORKER_RUNTIME', value: 'python' }
        { name: 'AzureWebJobsStorage__accountName', value: storageAccountName }
        { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: appInsights.properties.ConnectionString }
        { name: 'EVH_CONNECTION__fullyQualifiedNamespace', value: eventHubFullyQualifiedNamespace }
        { name: 'EVH_NAME_ENTRAID', value: entraEventHubName }
        { name: 'EVH_CONSUMER_GROUP_ENTRAID', value: 'juicer-processor' }
        { name: 'EVH_NAME_JIRA', value: jiraEventHubName }
        { name: 'EVH_CONSUMER_GROUP_JIRA', value: 'juicer-processor' }
        { name: 'TABLE_SERVICE_ENDPOINT', value: storageTableEndpoint }
        { name: 'TABLE_NAME_ENTRA', value: 'IAMEventAggregator' }
        { name: 'TABLE_NAME_JIRA', value: 'JiraMirrorCache' }
        { name: 'UPN_DOMAIN_FILTER', value: upnDomainFilter }
        { name: 'JIRA_BASE_URL', value: jiraBaseUrl }
        { name: 'JIRA_EMAIL', value: jiraEmail }
        { name: 'JIRA_SERVICE_DESK_PROJECT', value: jiraServiceDeskProject }
        { name: 'JIRA_ALERT_PROJECT', value: jiraAlertProject }
        { name: 'JIRA_EMPLOYEE_ID_FIELD', value: jiraEmployeeIdField }
        { name: 'JIRA_API_TOKEN', value: '@Microsoft.KeyVault(SecretUri=${keyVaultUri}secrets/jira-api-token/)' }
        { name: 'JIRA_WEBHOOK_HMAC_SECRET', value: '@Microsoft.KeyVault(SecretUri=${keyVaultUri}secrets/jira-webhook-hmac-secret/)' }
      ]
    }
  }
}

resource storageBlobRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storageAccount.id, functionApp.id, roleStorageBlobDataOwner)
  scope: storageAccount
  properties: {
    principalId: functionApp.identity.principalId
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleStorageBlobDataOwner)
    principalType: 'ServicePrincipal'
  }
}

resource storageQueueRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storageAccount.id, functionApp.id, roleStorageQueueDataContributor)
  scope: storageAccount
  properties: {
    principalId: functionApp.identity.principalId
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleStorageQueueDataContributor)
    principalType: 'ServicePrincipal'
  }
}

resource storageTableRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storageAccount.id, functionApp.id, roleStorageTableDataContributor)
  scope: storageAccount
  properties: {
    principalId: functionApp.identity.principalId
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleStorageTableDataContributor)
    principalType: 'ServicePrincipal'
  }
}

resource eventHubRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(eventHubNamespace.id, functionApp.id, roleEventHubsDataOwner)
  scope: eventHubNamespace
  properties: {
    principalId: functionApp.identity.principalId
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleEventHubsDataOwner)
    principalType: 'ServicePrincipal'
  }
}

resource keyVaultRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(keyVault.id, functionApp.id, roleKeyVaultSecretsUser)
  scope: keyVault
  properties: {
    principalId: functionApp.identity.principalId
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleKeyVaultSecretsUser)
    principalType: 'ServicePrincipal'
  }
}

output functionAppName string = functionApp.name
output principalId string = functionApp.identity.principalId
