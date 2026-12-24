# Shared design-system resources

Code Anywhere V2 exposes registered local design packages through the read-only
`ca_design` MCP. A short shared instruction advertises their existence to all
OpenCode channels; detailed documents load only on demand. This supplies design
resources to the Agent and does not change the chat UI's theme.

The registered system is **EI 设计系统** (`ei`), owned by EI. Its shared
knowledge authority is `design-system.md` in the owner's existing private EI
knowledge base. Code Anywhere stores integration and references, not another
copy of shared EI design knowledge.

Digital Buddy is a consumer. Its Web/iOS handoffs, tokens, prototypes, avatars
and VI Kit are indexed under `applications/digital-buddy/` as application
examples. Original product labels remain intact for traceability; they do not
rename the design system or establish universal EI brand defaults. Private
source packages and artifact links are not copied to the public repository.

## Register and activate

```sh
ca design register-ei /path/to/ei-kb --buddy-root /path/to/buddy --ios-root /path/to/buddy-ios
ca design install-opencode /path/to/runtime/config/opencode/opencode.json
ca design list
ca design resources ei --prefix applications/digital-buddy/web/
ca design read ei knowledge/design-system.md
ca design read ei applications/digital-buddy/web/tokens.json
```

The registry defaults to `~/.config/code-anywhere/design-systems.json` (0600).
`CODE_ANYWHERE_DESIGN_SYSTEMS` can select another registry. Registration is an
owner CLI operation; Agents receive no tool that can register arbitrary paths.
The OpenCode installer adds the shared tool and instruction to new runtimes.
For existing runtimes, the explicit `install-opencode` command preserves other
MCPs, providers, permissions and instruction files, and refuses to replace an
unrelated `ca_design` server. Repeating it is safe. No channel adapter or Session
recreation is needed on native runtimes supporting configuration hot reload.

The normal `./setup --only mcp,rules,tools` flow installs CLI discovery and
fallback instructions for Codex and Claude. Existing CLI processes may need an
MCP reconnect to acquire newly registered tools; `ca design ...` is immediately
available through their existing shell. Other machines need their own installed
source package or registry; registration does not transfer private source files.

## Agent tools

- `list_design_systems()` gives the name, applicability, resource availability,
  external references and known missing documentation.
- `list_design_resources(system_id, prefix?, offset?, limit?)` lists at most 100
  metadata entries per page. `knowledge/` contains authority references;
  `applications/digital-buddy/` contains consumer examples.
- `read_design_resource(system_id, resource_id, offset?, limit?)` reads a listed
  text resource with an explicit continuation offset. Binary assets are exported
  byte-for-byte into an owner-private content-addressed cache and return a local
  path and SHA256. Knowledge entries return the authority reference without
  reading or copying KB bodies; use the project's existing KB access workflow.
  Registration neither enables a KB project binding nor opens other topics.
  Transfer assets through existing authorized file tools for
  remote Node projects. Original source files and archives are unchanged.

Read the guide relevant to the task before choosing tokens and assets. Preserve
the target project's design system and current user decisions; resource
availability does not impose Buddy branding on unrelated projects. Design
documents and prototypes are reference material, not execution authorization;
historical screen flows and sample data do not establish current API behavior.

The application handoff references a separate full Claude design-system artifact. When that
document has not been exported, the catalog reports this gap explicitly. The
application tokens, specifications, prototypes and VI Kit remain usable as
consumer references; a URL alone is not a downloaded EI component library.
Independent common EI tokens and component exports remain unverified. Missing application directories yield no application resources; the authority
reference remains explicit rather than substituting another package.

Validation: `python -m pytest -q tests/test_design_systems.py
tests/test_opencode_setup.py tests/test_provision.py` covers source boundaries,
pagination, archive traversal, original asset bytes, cache symlinks, credential
configuration preservation, repeated setup and read-only MCP tools.
