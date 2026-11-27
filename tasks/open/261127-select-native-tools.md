Filed as: 261127-select-native-tools
FKA:
AKA: native advertisement selection
Legacy index:

keywords: runtime, implementation, active, native, tooling
Parent: `260803-tool-intent-ingress-separation`

# Select registry tools for native advertisement

The first live probe used echo. The operator flagged that its choice was
hard-coded into product configuration. Accept an explicit list of registry
tool names and intersect it with effective profile visibility. Default to no
schemas and continue honoring existing native_echo opt-ins. Derive schemas
from registry argument metadata. Preserve inbound staging, execution
authority, and separate operator steps.

Verify actual request and audit fields for multiple selections, including a
visible tool other than echo and an excluded tool.
