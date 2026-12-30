Filed as: 261230-mcp-bounded-dispatch
FKA:
AKA: MCP action authority
Legacy index:
keywords: runtime, implementation, follow-on, correctness, mcp, policy, authority
Parent: `261229-toas-mcp-server-adapter`
Depends on: `261230-mcp-workspace-inspection`

# Dispatch bounded TOAS work over MCP

## Intent

Let an external client submit and observe a bounded local model task in
the pinned workspace. Start with one policy-gated delegation or step and
its cancellation path. Trace authority from admission through execution,
continuation and recovery before choosing the public operation.

## Acceptance

Exercise the actual host and external client. A permitted request yields
an inspectable outcome and durable records. A denied or unavailable
policy fails closed and exposes the block for human review. Check direct
shell shorthand, `USER /run`, approval, existing grants, edited plans and
automatic continuation for bypasses. Keep human authority explicit.
Bound the run and verify cancellation ownership and clean EOF teardown.
Resolve any new authority decision with the operator before enabling it.
