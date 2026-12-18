# Vinc plugin for ChatGPT and Codex

| Part | File |
|---|---|
| Plugin identity and directory card (Agent Plugins 1.0) | `plugin.json` |
| The hosted Vinc MCP server with OAuth DCR (`https://mcp.vincs.io/mcp`) | `mcp.json` |
| Listing logo and light/dark composer icons | `assets/` |
| Running your Vinc roles with their reading, gates and person-only stops | `skills/vinc-roles/SKILL.md` |
| Subscribing to Vinc events in a Work chat or a dot | `skills/vinc-events/SKILL.md` |

## Add your own roles as skills

```bash
pip install vincs
export VINC_API_KEY=vinc_ro_...
vinc --target account role export agent-checker --out skills
```

That writes `skills/agent-checker/SKILL.md`, the same file the Vinc MCP server serves through
the MCP Skills Extension. Export again after the role changes.

## Package as a ZIP

Zip the contents of this directory from its root so `plugin.json`, `mcp.json`, `assets/`,
`skills/`, and `LICENSE` sit directly at the archive root, then upload the archive in the
OpenAI Platform Dashboard (**Plugins -> Upload new or existing plugin**).

## Install

- **ChatGPT / Codex:** Install from the Plugins Directory or add a custom MCP server with
  `https://mcp.vincs.io/mcp` and OAuth. For a local copy, place this folder in
  `~/.codex/plugins/vinc` and list it in `~/.agents/plugins/marketplace.json`.
- **Dots** use the plugins enabled for the account. Whether a plugin added this way reaches a dot
  is not confirmed yet.

Events need a Work chat or a dot, and the Vinc server must have event webhooks turned on.
