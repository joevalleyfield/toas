Filed as: 261204-skill-delegated-isolated-inference
FKA:
AKA: skill-delegated isolated inference worker
Legacy index:

keywords: active, feature, skills, delegation, inference-worker, context-isolation, permissions, handoff

Related: `261106-standard-agent-skills-integration`; `261106-skill-specialization-and-script-distillation`; `260509-multi-operator-orchestration`

# Skill-delegated isolated inference worker

## Intent

Allow a skill invocation to delegate a bounded task to an isolated inference worker with a curated context packet, explicit permissions, and structured handoff.

## Context & Motivation

Currently, invoking `skill` in TOAS activates procedural guidance (`SKILL.md`
instructions and companion script paths) in the active thread. When a caller
passes prose instructions via `arguments` (for example, asking a task-recording
or maintenance skill to inspect conventions, update a file, and run a sync
script), the `skill` operation does not delegate that work—the main assistant
still has to read the instructions and execute every step in the primary
conversation's reasoning budget.

Distinguishing **skill guidance activation** from **isolated inference
delegation** would let a skill invocation (or an explicit delegated-skill mode)
hand off a bounded task to a separate inference worker with a curated packet of
context, explicit workspace capabilities, and a structured return contract.

## In Scope

- [ ] **Guidance vs. delegation boundary**: Clearly separate activating skill
  instructions in-thread from delegating a bounded task to an isolated
  inference worker.
- [ ] **Context selection & sanitization**: Define how the parent constructs a
  curated context packet before delegation, with no implicit access to
  sensitive parent-thread context.
- [ ] **Explicit workspace & tool permissions**: Specify the worker's allowed
  tools, paths, and write boundaries up front.
- [ ] **Bounded scope & separate budget**: Run the worker under its own
  inference/context budget and explicit completion criteria.
- [ ] **Structured artifact & result handoff**: Return completed artifacts or a
  structured result/evidence summary to the main thread.
- [ ] **Failure & cancellation semantics**: Define clear failure, timeout, and
  cancellation behavior without corrupting parent transcript or durable history.

## Out of Scope

- Implicitly sharing full parent conversation history with delegated workers.
- Unbounded autonomous loops or hidden background execution outside durable
  TOAS history/control semantics.

## Acceptance Criteria

1. Design contract distinguishes in-thread skill guidance activation from
   skill-delegated isolated inference execution.
2. Context packet construction enforces explicit selection/sanitization (no
   implicit parent-thread leakage).
3. Worker invocation specifies explicit workspace/tool permissions, bounded
   scope/budget, and a structured return contract.
4. Failure and cancellation paths leave parent transcript and durable history
   consistent and inspectable.
5. Follow-on implementation slices have clear runtime/CLI ownership and tests.
