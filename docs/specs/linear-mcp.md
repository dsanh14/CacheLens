# Claude Code and Linear (CAC-13)

The project [`.mcp.json`](../../.mcp.json) registers the official Linear server
using Streamable HTTP. It contains no credential or third-party proxy.
Configuration follows [Linear's MCP instructions](https://linear.app/docs/mcp).

## Verified status, Oct 27, 2026

- Claude Code **2.1.289** is installed. Initially `claude mcp get linear`
  reported no server by that name.
- `claude mcp add --scope project --transport http linear https://mcp.linear.app/mcp`
  generated the checked-in project config.
- `claude mcp get linear` now recognizes the HTTP server, project scope, and
  endpoint, but reports **Pending approval (run `claude` to approve)**.
- Authenticated Claude Code read/create operations have **not** been verified.
  This chat's working Linear connector does not prove Claude Code access.
- Automatic PR linking has **not** been verified. Adding the MCP config cannot
  establish the separate GitHub integration.

CAC-13 remains incomplete until the following acceptance checks are observed.
No smoke issue was created through another client to substitute for this proof.

## Finish approval and authentication

Start `claude` from the repository containing `.mcp.json`, approve the project
server, then use `/mcp` to complete Linear's authentication flow. The CLI also
provides `claude mcp login linear` for authentication. Sign in to the CacheLens
workspace with read/write access; this ticket requires creating an issue.

Run `claude mcp get linear` again and verify an authenticated connection.
Each teammate approves/authenticates on their own machine. Keep OAuth tokens
in the client's credential storage; never put a bearer token or API key into
the project config or a PR. The deprecated `/sse` endpoint is unnecessary.

## Read/create smoke test in Claude Code

1. Ask Claude Code: “Using Linear, fetch CAC-13 in CacheLens - 146s and show
   its title and URL.” Verify them against the actual ticket.
2. Ask it to create one issue in that team named
   `MCP smoke test — Claude Code — <date>` with a description identifying the
   integration test. Fetch the returned ID to prove it was saved.
3. Cancel that smoke issue after verification. Record the ID and observed
   read/create result as evidence; do not leave it as an unassigned Todo.

## Automatic PR linking is separate

The [native GitHub integration](https://linear.app/docs/github-integration)
must be enabled by an authorized workspace/repository administrator. Use the
CAC identifier in branch names and PR titles (for example `CAC-13-linear`).
Verify that a real PR appears on its Linear issue and links back to it; do not
treat an issue ID in plain PR text as proof that the integration is configured.

The C1 draft PRs carry their CAC IDs. Their creation alone does not complete
this acceptance check. This setup adds no issue-status automation or simulated
linking mechanism.
