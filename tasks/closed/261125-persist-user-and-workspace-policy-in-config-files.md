Filed as: 261125-persist-user-and-workspace-policy-in-config-files
FKA:
AKA: persist user and workspace policy in config files
Legacy index:

keywords: active, bugfix, shell, policy, config, scope

# Persist user and workspace policy in config files

## Intent

Store global, user, and workspace policy in their respective configuration files. Global is the machine-wide layer above built-in defaults. User policy follows the operator across projects. Workspace policy applies across branches of the project. Only session and transient policy depend on branch lineage.

## Context & Motivation

The [scoped policy design](../closed/261030-unified-scoped-policy-engine.md) specified file-backed user and workspace layers. The unified writer stores scoped shell edits in session history, and the [branch-isolation change](../closed/261107-branch-isolated-policy-state.md) filters those records by ancestry. A grant can therefore disappear on a sibling branch or survive only because it was copied into successor-session state.

## In Scope

- [x] Compose the file-backed layers once, then apply session and transient overrides once. Keep the file-backed shell baseline intact when reducing event-derived grant edits.
- [x] Route global, user, and workspace policy mutations to the corresponding config file. Resolve reads and writes with the same configuration path rules.
- [x] Model the machine-wide layer on jj system config. Use a platform-appropriate default location, such as `/etc/toas/config.toml` on Unix-like systems, and provide an explicit relocation mechanism.
- [x] Keep built-in defaults below system config, followed by user, workspace, session, and transient layers.
- [x] Stop replaying legacy global, user, and workspace policy records as live grants or copying them into successor sessions. Preserve existing history. Any transfer of a legacy grant into broader file-backed scope requires an explicit operator action.
- [x] Make config and shell grant inspection agree on effective grants and show the actual file provenance for file-backed settings.

## Acceptance Criteria

1. A global grant written to a relocated system config applies across projects and user configs, subject to higher-priority overrides. Verify platform default path selection without writing to host config.
2. A user grant applies in two unrelated projects. A workspace grant applies on sibling branches of its own project. Higher-priority layers can override each grant.
3. Session and transient grants follow branch ancestry. Older global, user, and workspace event records remain inspectable in history and have no effect on authorization or continuation.
4. Add, remove, unset, and reset operate on the selected file layer. Failed writes report failure and produce no effective grant. Unrelated file settings survive the edit.
5. Verify the result through actual operator commands, including `/shell list` and `/config show shell.allowed_commands --sources`.

## Completion

Shell mutations now edit the selected TOML layer atomically. The system file uses the platform default or `TOAS_SYSTEM_CONFIG`. Effective grant inspection uses the same file-backed baseline as execution. Legacy broad-scope records remain auditable and have no effect when stepping or continuing.

Exercised global and user grants across projects, workspace overrides, unset, provenance, and failed writes through the CLI. Confirmed a file-scope mutation generated no policy override event.
