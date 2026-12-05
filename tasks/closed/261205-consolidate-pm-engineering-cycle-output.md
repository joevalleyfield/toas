Filed as: 261205-consolidate-pm-engineering-cycle-output
FKA:
AKA: consolidate pm-engineering cycle output
Legacy index:

keywords: historical, docs, governance, workboard

Related: `261129-repo-owned-pm-engineering-cycle`

# Consolidate PM-engineering cycle output

## Intent

Convert exploratory handoffs into actionable tasks with minimal reproduction
evidence and give each scratch revision an explicit disposition before the
cycle closes.

## Context

Four December heads came from temporary Jujutsu workspaces that were
forgotten after committing. The merge at `b68a66fd` integrated them. Future
cycles need to review what belongs in the task queue and on the primary line
before forgetting a workspace.

## Acceptance Criteria

1. The PM checks the handoff against current primary and assigns a disposition.
2. An actionable finding has enough information to reproduce and execute it
   from the owning task. Repetitive evidence stays in scratch.
3. The PM checks integrated revisions and accounts for any scratch heads
   retained after the cycle.
4. Review preserves the working transcript's authority for ordinary step.

## Completion evidence

The [cycle runbook](../../docs/pm-engineering-cycle.md#triage-and-consolidate-the-handoff)
now requires each of these steps before teardown.
