Filed as: 261125-skill-advertisement-policy
FKA:
AKA: configure advertised skills
Legacy index:

keywords: feature, runtime, skills, prompts, configuration

Related: `261106-standard-agent-skills-integration`; `260524-workboard-as-control-surface`

# Configure advertised skills

## Intent

Choose which discovered skills appear in model-facing catalogs using configuration allowlists and denylists.

## Context & Motivation

TOAS discovers shared user skills in `~/.agents/skills` alongside workspace,
other user, and bundled skills. The model-facing catalog currently advertises
the entire resolved set. Operators need to control prompt visibility while
retaining explicit activation of discovered skills.

## In Scope

- Add allowlist and denylist settings for advertised skill names and report
  their effective values through existing configuration inspection.
- Apply the policy to the resolved catalog in both the dynamic prompt block and
  capability prompt. Match canonical skill names after shadow resolution.
- Explore named groups as reusable selections if a concrete profile needs them.
  Evaluate on-demand activation from a named skill as a separate composition
  pattern, using existing activation before adding any dependency mechanism.

## Proposed Semantics

An omitted allowlist starts with all discovered skills. An explicit empty
allowlist starts with none. Subtract denylisted names from the result,
including names also present in the allowlist. An absent policy preserves the
current catalog. Operator inventory and explicit activation retain their
current behavior.

## Acceptance Criteria

1. Both model-facing renderers advertise exactly the effective selection.
2. Tests cover default behavior, an empty allowlist, overlapping lists,
   workspace shadowing, and activation by name of an unadvertised skill.
3. Changing the policy applies to future catalog rendering through the local and
   daemon paths.


## Completion

Implemented 2026-11-25. Both prompt renderers consume the effective
`capability_advertisement.skill_allowlist` and `skill_denylist` settings.
Project TOML and session overrides support the same selection, including an
empty allowlist. Config save preserves the distinction between omitted and
empty. The operator inventory and explicit skill activation continue using
the complete discovered catalog. The operator inventory marks advertised
skills with an asterisk. Regression coverage verifies local and
daemon rendering, workspace shadowing, and activation of a hidden skill by
alias. Named groups and automatic dependency loading are deferred.
