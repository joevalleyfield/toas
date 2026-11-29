Filed as: 261129-repo-owned-pm-engineering-cycle
FKA:
AKA: repo-owned pm-engineering cycle
Legacy index:

keywords: historical, docs, governance

# Repo-owned PM-engineering cycle

## Intent

Keep the TOAS PM-engineering cycle in a versioned runbook. Make the existing schedule load that runbook from the project checkout.

## Completion evidence

- The [cycle runbook](../../docs/pm-engineering-cycle.md) defines both roles,
  their handoff, and verification and commit expectations.
- The existing local automation now reads the runbook from the TOAS checkout.
  The saved configuration retains the automation ID, target, model, reasoning
  effort, five-hour cadence, and active status.
- Verified the runbook's relative links and the saved prompt's target. The
  next scheduled run will exercise the new entry point.
