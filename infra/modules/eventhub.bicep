param namespaceName string
param location string

resource namespace 'Microsoft.EventHub/namespaces@2024-01-01' = {
  name: namespaceName
  location: location
  sku: {
    name: 'Standard'
    tier: 'Standard'
    capacity: 1
  }
  properties: {
    minimumTlsVersion: '1.2'
    disableLocalAuth: true
  }
}

resource entraHub 'Microsoft.EventHub/namespaces/eventhubs@2024-01-01' = {
  parent: namespace
  name: 'evh-juicer-entra'
  properties: {
    partitionCount: 4
    messageRetentionInDays: 7
  }
}

resource entraConsumerGroup 'Microsoft.EventHub/namespaces/eventhubs/consumergroups@2024-01-01' = {
  parent: entraHub
  name: 'juicer-processor'
}

resource jiraHub 'Microsoft.EventHub/namespaces/eventhubs@2024-01-01' = {
  parent: namespace
  name: 'evh-juicer-jira'
  properties: {
    partitionCount: 4
    messageRetentionInDays: 7
  }
}

resource jiraConsumerGroup 'Microsoft.EventHub/namespaces/eventhubs/consumergroups@2024-01-01' = {
  parent: jiraHub
  name: 'juicer-processor'
}

output namespaceName string = namespace.name
output fullyQualifiedNamespace string = '${namespace.name}.servicebus.windows.net'
output entraEventHubName string = entraHub.name
output jiraEventHubName string = jiraHub.name
