# Integration setup

Tandem has direct connectors for GitHub, Google (Gmail, Calendar, Drive and Classroom), Linear and Notion. The
onboarding Integrations step also uses Composio's live toolkit catalog for providers supported by your Composio
project.

## Composio

1. Create a Composio project and set up an authentication configuration for each toolkit you want to connect.
   Tandem does not create OAuth applications or auth configs on your behalf.
2. Set `COMPOSIO_API_KEY` in Tandem's environment, or store it through Tandem's secret settings. If you changed
   `connectors.composio_api_key_env` in `tandem.yaml`, use that variable name instead. Restart Tandem after changing
   environment variables.
3. In onboarding, search for the provider and choose **Connect**. Tandem creates a Composio auth-link session;
   Composio handles provider authorization. Complete any callback setup required by your Composio project.
4. Connected accounts can be paused/resumed or disconnected from onboarding. Disconnect revokes the Composio
   connection credentials.

Tandem refreshes connected-account status in the background every five minutes. It does **not** mirror provider
content into a local database: provider data is fetched live when an agent invokes a tool. The catalog and connection
management require a valid Composio API key, and a provider needs a configured Composio auth config before it can be
connected. Composio's tool execution endpoint is an external action and still requires Tandem's approval.

## Direct connectors

- **GitHub:** set `GITHUB_TOKEN` to a fine-grained token with only the repository/Actions/issue permissions you need.
- **Google:** create a Google OAuth client of type Desktop app, set `connectors.google_client_id` and its configured
  client-secret environment variable, then run `tandem connect google`.
- **Linear:** set `LINEAR_API_KEY`; optionally set `connectors.linear_team`.
- **Notion:** set `NOTION_TOKEN`, then share relevant pages with the Notion integration.

Secrets belong in Tandem's encrypted secret store or environment variables, never in `tandem.yaml`. Direct connector
results are untrusted; sends and writes wait for approval.
