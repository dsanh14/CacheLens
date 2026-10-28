# Claude Code and Linear (CAC-13)

The project [`.mcp.json`](../../.mcp.json) registers the official Linear server
using Streamable HTTP. It contains no credential or third-party proxy.
Configuration follows [Linear's MCP instructions](https://linear.app/docs/mcp).

## Verified status, Oct 27, 2026

- Claude Code **2.1.289** is installed. Initially `claude mcp get linear`
  reported no server by that name.
- `claude mcp add --scope project --transport http linear https://mcp.linear.app/mcp`
  generated the checked-in project config.
- Marc approved the project server and completed the native OAuth flow.
  `claude mcp get linear` now reports **Connected**.
- Authenticated **Claude Code** read/create operations passed the smoke test
  below. The proof is from that client, not this chat's separate connector.
- Automatic PR linking has **not** been verified. Adding the MCP config cannot
  establish the separate GitHub integration.

The MCP read/create acceptance is verified. CAC-13 still needs proof of native
automatic PR linking; the manually linked C1 PRs do not establish that feature.

## Observed native-client smoke test

Claude Code ran with only the project Linear MCP server and no built-in
filesystem/command tools. Its actual tool trace recorded six successful calls:
fetch CAC-13, search for an existing smoke issue, create, fetch, cancel, and
fetch the canceled issue. It created exactly one unassigned issue,
[CAC-48](https://linear.app/cachelens-146s/issue/CAC-48/mcp-smoke-test-claude-code-cac-13-2026-10-27),
named `MCP smoke test - Claude Code - CAC-13 - 2026-10-27` in CacheLens - 146s.

The client batched its last cancel/fetch pair. A separate **read-only Claude
Code invocation after that process ended** fetched CAC-48 again and confirmed
`Canceled`, with `canceledAt` **2026-10-28T01:13:31.697Z** (Oct 27 Pacific).
An independent connector read also confirmed the saved title, team, no assignee,
and canceled status. No test issue remains open and no comment was posted.
This verifies actual native read/write and cleanup, without claiming that a
natural-language instruction always forces sequential tool dispatch.

The reusable prompt is versioned with the course evidence in
[CAC-41's PR](https://github.com/dsanh14/CacheLens/pull/20). Raw native-client
traces remain local and uncommitted; credentials are never copied into the repo.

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

A live metadata test temporarily removed the agent-added PR #19 resource and
edited its description to `Related to CAC-13`. No automatic resource appeared
on subsequent reads; the explicitly labeled manual link was restored. This
does not prove every integration surface is disabled, but automatic association
remains unverified. An administrator should check the native GitHub connection
and repository access, then verify an actual automatic link.
