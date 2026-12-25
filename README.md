<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset=".github/assets/mark-dark.svg">
    <img alt="Vincs" src=".github/assets/mark-light.svg" width="64" height="64">
  </picture>
</p>

<h1 align="center">Vincs</h1>

<p align="center">
  An ontology for individuals, small teams, and departments where AI agents join a work layer and a data layer at one boundary.
</p>

<p align="center">
  <a href="https://github.com/Vinculums/Vincs-app/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/Vinculums/Vincs-app?label=latest&color=4A4F8C"></a>
  <a href="https://github.com/Vinculums/Vincs-app/releases"><img alt="Downloads" src="https://img.shields.io/github/downloads/Vinculums/Vincs-app/total?color=4A4F8C"></a>
  <a href="https://vincs.io/docs/"><img alt="Docs" src="https://img.shields.io/badge/docs-vincs.io-4A4F8C"></a>
  <a href="LICENSE"><img alt="FSL-1.1-ALv2" src="https://img.shields.io/badge/licence-FSL--1.1--ALv2-4A4F8C"></a>
</p>

<p align="center">
  <a href="https://vincs.io">Website</a> ·
  <a href="https://vincs.io/demo/">Live demo</a> ·
  <a href="https://vincs.io/docs/">Docs</a> ·
  <a href="https://vincs.io/docs/mcp/">MCP setup</a> ·
  <a href="https://github.com/Vinculums/Vincs-app/discussions">Discussions</a> ·
  <a href="https://github.com/Vinculums/Vincs-app/releases">Releases</a>
</p>

The work layer holds concepts, dated decisions, records and events. The data layer holds entities and their classes. Both layers sit in one graph. Bring in documents and notes, read the graph on one dial, and let the assistants you already use read and write the same graph over MCP.

Graph opens that dial. The work layer is on the left, the boundary is in the middle, and the data layer is on the right. Single, All and Folded choose how far the groups unfold. The hops control sets how far links reach. Show inferred draws inferred links. Time, Filter and Legend sit with those controls. Selecting a node opens its card beside the dial. The card names the node, its kind, its topic, and the nodes inside the hop range.

The current space is at the top of the sidebar. Home and Agents sit under it, then the Documents and Graph switch, then the topic tree. Search sits in the top bar on every screen.

<p align="center">
  <img alt="Document home in the dark theme. Personal is the space at the top of the sidebar. Home is selected, Agents is under it, and Documents is the view. The topic tree lists vinc, design, dev and sales. Search is in the top bar, with Ctrl K. The main pane is titled Documents, 7 documents, sorted by Recently updated, with New document, Import files, Import folder and Tidy." src="docs/images/home.png" width="900">
</p>
<p align="center">
  <em>Document home. The space switcher says Personal. Search is in the top bar. Seven documents are sorted by Recently updated.</em>
</p>

## Two ways to start

Hosted Free and Desktop Local Mode are the two ways to start. Each one is free for what it covers.

| Way | What you get |
|---|---|
| Hosted Free | The remote MCP endpoint is `https://mcp.vincs.io/mcp`. Each space includes 300 assistant calls a day, shared by MCP, the CLI and the REST API. Browsing the desktop or web app is not counted, and local mode is not counted. The desktop app connects a host in one step with OAuth. Vincs is listed in the Claude Connectors Directory as a community connector. |
| Desktop Local Mode | The graph stays in a folder on the device. No account is required. You can sign in later from the top bar. Local MCP is reached through the app, and the hosts you connect see the graph on that device. |

Team Self-Hosted is a separate on-premises track for a team that runs Vincs on its own machines. A single-user run needs no separate key. It is there so you can evaluate your infrastructure and your own Neo4j before adoption. The compose file is [`packaging/selfhost/compose.yaml`](packaging/selfhost/compose.yaml).

## Get started

Download the newest release for your platform.

| Platform | Requirement | Download |
|---|---|---|
| macOS | Apple silicon, macOS 15 or later | [`Vincs-aarch64.dmg`](https://github.com/Vinculums/Vincs-app/releases/latest/download/Vincs-aarch64.dmg) |
| Windows | x64 | [`Vincs-x64-setup.exe`](https://github.com/Vinculums/Vincs-app/releases/latest/download/Vincs-x64-setup.exe) |
| Linux | AppImage | [`Vincs-amd64.AppImage`](https://github.com/Vinculums/Vincs-app/releases/latest/download/Vincs-amd64.AppImage) |
| Linux | Debian, Ubuntu | [`Vincs-amd64.deb`](https://github.com/Vinculums/Vincs-app/releases/latest/download/Vincs-amd64.deb) |
| Linux, terminal only | servers and headless machines | [`Vinc-cli-linux-x86_64.tar.gz`](https://github.com/Vinculums/Vincs-app/releases/latest/download/Vinc-cli-linux-x86_64.tar.gz) |

Fedora and openSUSE use the `.rpm`, and managed Windows installs use the `.msi`. Both are on the [releases page](https://github.com/Vinculums/Vincs-app/releases/latest). The terminal archive holds the `vinc` command alone. Sign in with `VINC_API_KEY` as the [CLI docs](https://vincs.io/docs/cli/) describe. Every release lists its assets in `SHA256SUMS`, signed with minisign. The public key is published beside it.

Check a download. Put `SHA256SUMS`, `SHA256SUMS.minisig` and `release-signing.pub` from the [releases page](https://github.com/Vinculums/Vincs-app/releases/latest) next to the file you downloaded, then check the signature and the checksum:

```bash
minisign -Vm SHA256SUMS -p release-signing.pub
sha256sum --check --ignore-missing SHA256SUMS
```

`release-signing.pub` is the key the app updater already trusts. For the terminal archive alone, its own `.sha256` works too: `sha256sum --check Vinc-cli-linux-x86_64.tar.gz.sha256`.

On first launch the app offers two starts. Sign in with email, or continue with Google, to open the graph in your account. Choose "Use on this device" to keep the graph in a folder on this computer. That choice needs no account. While a sign-in waits you can cancel, open the page again, or copy its address.

The macOS app is signed with an Apple Developer ID and notarized by Apple. Open the `.dmg`, drag Vincs into Applications, and open it. The Windows installer is not code-signed, so SmartScreen may show "Windows protected your PC". Choose More info, then Run anyway. Updates are signed separately: the app checks each update signature before it installs anything.

Upgrading from 0.9.9. The first launch backs up the local store to a timestamped copy and then moves it to the new schema. Your documents and nodes stay.

Add a document (`.md`, `.txt`, `.rst`, `.pdf`) or a pack (`.vincpack`, `.json`) by dragging it onto the window, or start from a single note. You can also connect an assistant ([Works with](#works-with)) and let it write into the graph.

## Decisions and time

A decision carries `valid_from` and `valid_until`, at day precision. A changed decision is kept. The new decision points at the old one with a `SUPERSEDES` edge, and the write must include evidence. The old decision leaves default search and `vinc_decide` only after an end date is set. The write response warns when that date is still empty. A past date is visible again through a past-time read.

`as_of` reads what was valid on a date. `known_at` reads what the graph knew at a date. `as_of` also applies to type and relation definitions, so the read uses the definitions that were valid on that date.

`vinc_decide` returns the decisions in force for a subject, and it reports structural conflicts: two decisions on the same subject, or a cycle. It does not call a model. `vinc_decide_paths` lists the current decisions and records that govern the file paths you pass. It does not pass or fail the change.

## Data layer and inference

A type has parent types through `inherits_from`. A cycle, where a type is its own ancestor, is rejected. `disjoint_with` names types that cannot overlap. A write that would give one type two disjoint ancestors is rejected. An entity that sits in two disjoint types is reported by `vinc_diagnose`.

Relations can be symmetric, asymmetric, irreflexive, or transitive, and they can set `at_most_one` or `sub_relation_of`. A transitive relation requires an integer `max_depth` of at least 1.

Query-time inference is off by default. Pass `infer:true` together with an entity type or a relation type to `vinc_search`, `vinc_brief`, `vinc_neighbors`, `vinc_edges`, `vinc_path`, or `vinc_graph`. The read then includes subtypes, sub-relations, inverse relations, symmetric edges and transitive edges, and inferred rows are marked. Inferred rows are not written back to the graph. Transitive depth defaults to 6 and stops at 12. The walk follows stored type and relation definitions. It does not call a model.

When `vinc_brief` reads an entity, `decisions_in_force` lists the current decisions on that entity, on its types, and on ancestor types. Decisions that share a subject and the same rule key are ranked: a decision on the entity beats a decision on a type, and a more specific type beats a less specific type. The losing decisions stay listed under `overridden`.

## What it does

| Capability | What you get |
|---|---|
| Documents | The document home lists the documents in the space. Sort is Recently updated. New document, Import files, Import folder and Tidy sit above the list. Each row shows the title, the topic and the day it was updated. Opening a document shows it in place, with its headings and body. |
| Search and Ask | Search sits in the top bar (Ctrl or Cmd K). A query groups results into Documents and Nodes. A document row can include a line from the body, and Search inside documents is the control under that list. Korean is indexed two characters at a time, with no dictionary and no morphological analyzer, so a word is found with a particle attached. A question in Korean can still match an English note. Ask answers from passages in your own documents. `vinc_brief` gathers those passages and citations for one question, and it does not run a model inside the read. |
| Node detail | Selecting a node opens a card beside the dial. The card names the work layer, the boundary and the data layer for that node, then its kind, title and topic, and the nodes inside the hop range. A decision card also shows the day it is valid from. Details opens the rest of the node. |
| Packs | Share sends the part of the graph you selected as a `.vincpack`. The sheet shows what will go and lets you leave items out. Records and decisions travel with it. Import a pack, or open one, and it joins the graph. |
| Spaces | The sidebar shows the current space, and you switch between your personal graph and a team graph from there. Settings, Spaces lists the spaces you work in. Every screen follows the space you pick. |
| MCP, CLI and SDKs | Web assistants reach the account graph at `https://mcp.vincs.io/mcp`. A team graph has its own address, `https://mcp.vincs.io/t/<team-id>/mcp`, shown on the team page. Settings, Web assistants includes a copy button for the address. An assistant on this computer sees what the app shows: the account graph in account mode, this computer's graph in local mode. The `vinc` command (`vincs` on PyPI), REST v1, and the Python packages for LangGraph, Microsoft Agent Framework and OpenClaw reach the same graph ([CLI](https://vincs.io/docs/cli/), [API](https://vincs.io/docs/api/), [Frameworks](https://vincs.io/docs/frameworks/)). |
| Storage | Settings, Storage shows where the graph lives. Keep it on this device stores the graph in a folder you pick. The account holds no copy. Storage can also check and connect a Neo4j database of your own. `vinc storage status`, `connect` and `move` do the same from the CLI. |
| Updates | The app checks for a new release and offers to install it. The update signature is checked before anything is installed. |

## Agents and roles

A role is a graph node. It carries a mission, what to read, allowed and denied capabilities, what to ask first (`ask_first`), what only a person may do (`person_only`), what it must never do, its procedures, a budget and a model grade. It has a version hash.

One role exports to 11 formats: Claude Code, Codex, Cursor, Antigravity, ChatGPT, Grok Bot, AGENTS.md, the AGENTS.md router, SKILL.md, `.vincpack` and MCP. The AGENTS.md router is a file under 2 KB in three layers: a static router with the space pin, role contracts loaded on demand, and checks applied outside the file.

How far a rule actually blocks depends on the host. Claude Code receives denied capabilities and `ask_first` as `disallowedTools`, and Claude Code blocks those tools. Codex and Cursor exports carry model and effort settings. The rest of the role, on those hosts and on Antigravity, ChatGPT, Grok Bot, AGENTS.md and SKILL.md, is written instructions. The exported file says so. `vinc role rules` shows, rule by rule, which hosts block a rule and which only print it.

The role output gate checks a submitted result without a model. It stops a final answer that claims a merge or a passing test with no evidence, and it stops when the result proposes work that only a person may do. The gate runs when the host submits the result. Vincs does not intercept tool calls. A run records the checks, the budget and the citations. The stored run keeps hashes, and only tool calls the host signed count as evidence. `ask_first` waits while the host asks its own person (one hour by default, twelve hours at most). `person_only` stops the run and names the action for a person to take. Vincs has no approval screen.

A role can also carry evaluation cards from its runs: pass at 1, pass at k, cost per success, and the violation rate. `vinc gate check` shows the decisions that touch a pull request. The default is a warning. It does not block the pull request.

Lessons attached to a role are available as `role.lesson_added` events when the host calls `vinc_events` with a cursor. Vincs does not push them into the host, and it does not insert them into the next run brief.

## See it in action

<p align="center">
  <img alt="Graph dial in the dark theme. Graph is selected. The dial has Work layer, Boundary and Data layer columns. Controls are Time, Filter, Legend, 2 hops, Show inferred, and Single, All, Folded, with All selected. A decision card on the right is titled Northwind pays on net 60 terms, valid from 2026-11-24, topic vinc/sales." src="docs/images/view-dial.png" width="900">
</p>
<p align="center">
  <em>The dial. Work layer, boundary and data layer are three columns. All is selected and hops is 2. The open card is the decision Northwind pays on net 60 terms.</em>
</p>

<p align="center">
  <img alt="Design token selected on the dial. The design topic is expanded in the sidebar and Design token is highlighted. The card on the right is a Concept titled Design token, topic vinc/design, with a two-hop list that includes Semantic layer, the hero-line measurement, and Tokens are the single source, CSS is generated." src="docs/images/node-detail.png" width="900">
</p>
<p align="center">
  <em>Design token on the dial. The design topic is open in the tree, and the card lists the nodes within two hops.</em>
</p>

The Design token card lists Semantic layer, the measurement of the hero line, and the decision Tokens are the single source, CSS is generated. An assistant reads that neighborhood with `vinc_graph`. Abridged, from the demo graph:

```text
vinc_graph  url="...?space=personal#view/trace/concept%3Adesign-0/d1"

{
  "seed": "concept:design-0", "depth": 1, "found": true,
  "nodes": [
    { "id": "concept:design-0",  "label": "Design token",   "kind": "concept",  "domain": "vinc/design" },
    { "id": "decision:design-0", "label": "Tokens are the single source, CSS is generated", "kind": "decision" },
    { "id": "record:design-0",   "label": "Measured: the hero line is 969.6px at the clamp ceiling", "kind": "record" },
    { "id": "concept:design-1",  "label": "Semantic layer", "kind": "concept" }
  ],
  "edges": [
    { "source": "decision:design-0", "target": "concept:design-0", "type": "ABOUT" },
    { "source": "record:design-0",   "target": "concept:design-0", "type": "ATTACHES_TO" },
    { "source": "concept:design-0",  "target": "concept:design-1", "type": "RELATED_TO" }
  ]
}
```

From there the assistant can walk one hop at a time with `vinc_neighbors`, trace how two concepts connect with `vinc_path`, read a whole document with `vinc_doc_get`, and write nodes and links back with `vinc_ingest`. The full list of `vinc_` tools is in [`vinc_mcp/tool_reference.json`](vinc_mcp/tool_reference.json) and the [MCP docs](https://vincs.io/docs/mcp/).

<table>
  <tr>
    <td width="50%"><img alt="Top bar search for the query token. Results are grouped into Documents and Nodes. Documents lists Design tokens, from file to screen with a body line and topic vinc/design. Nodes lists Tokens are the single source, CSS is generated. Search inside documents sits under the list." src="docs/images/find-results.png"></td>
    <td width="50%"><img alt="Agents screen. Agents is selected in the sidebar. A panel titled Use these Agents in your tool shows Desktop app, the terminal command vinc --space personal role sync, and a download row. Tabs read Agents 3, Procedures 5, Policies 2 and Common rules 1. The map shows Curator, Maker and Checker, one colour each, with their procedures." src="docs/images/agents.png"></td>
  </tr>
  <tr>
    <td><em>Search is in the top bar. The query token returns a document and a node, each with its topic. Search inside documents is the link under the results.</em></td>
    <td><em>Agents. Curator, Maker and Checker share one map. The tabs are Agents, Procedures, Policies and Common rules. Add agent, Add procedure and Add policy sit above the tabs.</em></td>
  </tr>
</table>

<p align="center">
  <img alt="Document Design tokens, from file to screen, open in place. The breadcrumb is All documents, vinc, design. Headings in the body are Where tokens live, Reading in Dark mode, and Type and motion. The design topic is expanded in the sidebar and this document is selected." src="docs/images/doc-read.png" width="900">
</p>
<p align="center">
  <em>The document opens in place. The breadcrumb is All documents, vinc, design, and the design topic stays selected in the sidebar.</em>
</p>

## Works with

Assistants connect to the graph in your account through one address: `https://mcp.vincs.io/mcp`. A team's shared graph has its own address, `https://mcp.vincs.io/t/<team-id>/mcp`, shown on the team page. Each host signs in to your Vincs account the first time. The desktop app connects Claude Desktop, Claude Code, Cursor and Codex in one step from Settings. Vincs is listed in the Claude Connectors Directory as a community connector. VS Code connects as an MCP host as well.

| Host | How to add Vincs |
|---|---|
| ChatGPT | Add a custom connector with the address. ChatGPT keeps custom connectors behind developer mode, and a company workspace needs an admin to allow it. Vincs is not in the ChatGPT plugin catalog. You can also use [`integrations/plugins/chatgpt/`](integrations/plugins/chatgpt/). |
| claude.ai | Customize, Connectors, Add custom connector, then paste the address. Claude Desktop, signed in, uses the same connectors. |
| Claude Code | `claude mcp add --scope user --transport http vinc https://mcp.vincs.io/mcp`, then run `/mcp` in a session, choose vinc and authenticate. |
| Codex CLI | `codex mcp add vinc --url https://mcp.vincs.io/mcp`, then `codex mcp login vinc`. |
| Cursor | Point Cursor's MCP configuration at the address, or use [`integrations/plugins/cursor/`](integrations/plugins/cursor/). |
| VS Code and any other HTTP MCP host | Point the host's MCP configuration at the address. |

Step by step, per host: [vincs.io/docs/mcp](https://vincs.io/docs/mcp/).

## What is in this repository

This repository publishes the Vincs core, the desktop and web app, the MCP server, the `vincs` CLI, official starter packs, and the integration packages.

The core, the desktop and web app, the MCP server and the `vincs` CLI are Fair Source under [FSL-1.1-ALv2](LICENSE). FSL-1.1-ALv2 is source available. It is not an open source license. The integration packages `vinc-client`, `vinc-langgraph`, `vinc-agent-framework` and the plugins are open source under Apache-2.0. Official topic and agent packs are CC BY 4.0.

| Directory | Contents | License |
|---|---|---|
| [`api/`](api/), [`store/`](store/), [`engines/`](engines/), [`vinc_rag/`](vinc_rag/), [`schema/`](schema/), [`native/graph_algo/`](native/graph_algo/) | Core API, embedded LadybugDB and Neo4j graph store, graph engines, retrieval, schema definitions, and native graph algorithms | [FSL-1.1-ALv2](LICENSE) |
| [`store/vault/`](store/vault/) | Markdown vault codec ported from Relate | [Apache-2.0](store/vault/LICENSE) |
| [`vinc_mcp/`](vinc_mcp/) | MCP server, HTTP and hub transport, role output gate, and API contracts (`openapi_v1.json`, `tool_reference.json` under Apache-2.0) | [FSL-1.1-ALv2](LICENSE) / Apache-2.0 |
| [`app/`](app/) | Vite and TypeScript frontend, and the Tauri desktop shell (`app/src-tauri/`) | [FSL-1.1-ALv2](LICENSE) |
| [`packaging/`](packaging/) | Sidecar bundling, Docker entrypoint, bundled LadybugDB extensions, and the self-hosted compose file | [FSL-1.1-ALv2](LICENSE) |
| [`integrations/vincs/`](integrations/vincs/) | The `vincs` Python package (releases after `0.1.9`), bundling the local runtime, the `vinc` CLI, `vinc.kit`, and framework adapters | [FSL-1.1-ALv2](integrations/vincs/python/LICENSE) |
| [`integrations/client/`](integrations/client/), [`integrations/langgraph/`](integrations/langgraph/), [`integrations/agent-framework/`](integrations/agent-framework/), [`integrations/openclaw/`](integrations/openclaw/), [`integrations/plugins/`](integrations/plugins/) | Python client (`vinc-client`), LangGraph adapter (`vinc-langgraph`), Microsoft Agent Framework adapter (`vinc-agent-framework`), OpenClaw plugin, and ChatGPT and Cursor plugins | [Apache-2.0](https://www.apache.org/licenses/LICENSE-2.0) |
| [`starter-packs/`](starter-packs/) | Official `.vincpack` topic packs and agent starter packs under CC BY 4.0. `starter-packs/tools/` is under FSL-1.1-ALv2 | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) / [FSL-1.1-ALv2](LICENSE) |
| [`tests/`](tests/), [`integrations/parity/`](integrations/parity/), [`integrations/fixtures/`](integrations/fixtures/) | Standalone test suites and fixtures | [FSL-1.1-ALv2](LICENSE) |

## Your data

By default the graph lives in your account. The desktop app sends each read and write to your account through its local engine. The key for this device is kept in the system keychain. Where there is no keychain, it is kept in the app folder, where anything running as your user can read it.

Local mode keeps the graph in a folder you pick. The account holds no copy, and you can start with no account. You can sign in later from the top bar. If a cloud drive syncs that folder, Vincs warns you: a copy taken while Vincs is writing can break the graph. A folder on a network drive gets the same warning.

If this device already holds a graph from an earlier version, Vincs keeps opening it from this device. Turning local mode off offers two ways. "Move to my account and turn off" moves the graph on the device to your account, after you confirm, your own types and their links included. Newer content in the account is kept. "Switch without moving" shows your account graph and leaves this device's graph in its folder. Either way the folder stays as it is.

Sharing is a pack you choose. A pack carries only the part of the graph you selected.

The app ships no analytics or tracking library. It contacts GitHub Releases to check for updates. On every plan, your content is not used to train models.

## Build and test from source

Core Python engine and MCP server (Python 3.11+):

```bash
pip install ladybug==0.21.2 numpy==2.5.3 neo4j==6.4.1 argon2-cffi pyyaml pytest pytest-xdist pypdf -r tests/requirements-rdflib.txt
export VINC_LBUG_EXT_DIR="$PWD/packaging/lbug_extensions"
VINC_PK_NAMESPACED=on python -m pytest -q -m "not slow" -n auto tests
```

`vincs` package (`integrations/vincs/python`):

```bash
pip install build
python -m build --outdir dist/vincs integrations/vincs/python
```

Frontend (`app/`), Node 22+:

```bash
cd app
npm ci
npm run typecheck
npx vite build
```

## Troubleshooting

Windows will not open the app. The Windows installer is not code-signed. Follow the steps under [Get started](#get-started), or the [download page](https://vincs.io/download).

Search or saving pauses right after an update. The first launch after an update can rebuild the search index. A line at the top says so. It takes a minute or two, and it goes away when the index is ready.

The screens are empty after sign-in. If a line at the top says Vincs cannot reach your account, the graph is in the account and the screens stay empty until the connection is back. Press Try again. On a new account the graph is simply empty until you add a file.

Does it work offline? The first sign-in needs a network. In account mode the app needs to reach your account. Local mode reads the graph from a folder on this device, and the first local setup needs no account.

A graph made before signing in is not on the web. It stayed on this device. To move it into your account, turn off local mode in Settings, Storage, and choose "Move to my account and turn off". Vincs asks before it moves anything.

A large file will not import. In account mode a single import has a size limit, and a PDF reaches it sooner than text. Vincs says so when a file is over it.

An assistant cannot open a node address. Check that the assistant is signed in to the same Vincs account, and that the `space` in the address is one you can reach.

## Licensing and community

Code in this repository is covered by the licenses in [LICENSING.md](LICENSING.md).

The core engine, desktop and web app, MCP server, sidecar, packaging, and the `vincs` package (releases after `0.1.9`) are under the Functional Source License, [`FSL-1.1-ALv2`](LICENSE). You may use, copy, modify and redistribute the software for any purpose except a Competing Use. Each version converts to Apache-2.0 two years after it is released. Versions published before 29 October 2026 (`<= 0.1.9` for `vincs`) were distributed under the MIT License and remain available under it.

The integration SDKs and plugins (`vinc-client`, `vinc-langgraph`, `vinc-agent-framework`, OpenClaw, ChatGPT and Cursor plugins) are open source under [Apache-2.0](https://www.apache.org/licenses/LICENSE-2.0). `store/vault/`, `vinc_mcp/openapi_v1.json` and `vinc_mcp/tool_reference.json` are Apache-2.0 as well.

Official topic and agent packs under `starter-packs/` (`.vincpack`, `starter-packs/agents/`, `starter-packs/work/`) are licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Tooling scripts in `starter-packs/tools/` follow the root [`FSL-1.1-ALv2`](LICENSE).

Questions, bug reports and releases live on [Vinculums/Vincs-app](https://github.com/Vinculums/Vincs-app):

- Community Q&A and ideas: [GitHub Discussions](https://github.com/Vinculums/Vincs-app/discussions)
- Bug reports and feature requests: [GitHub Issues](https://github.com/Vinculums/Vincs-app/issues)
- Security or commercial licensing inquiries: [support@vincs.io](mailto:support@vincs.io) or [vincs.io/support](https://vincs.io/support)
- Release downloads and notes: [GitHub Releases](https://github.com/Vinculums/Vincs-app/releases) and [vincs.io/release](https://vincs.io/release)

<p align="center">
  <sub>© 2026 Vincs · <a href="https://vincs.io/licensing/">Licensing</a> · <a href="https://vincs.io/privacy">Privacy</a> · <a href="https://vincs.io/terms">Terms</a></sub>
</p>
