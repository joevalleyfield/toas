Filed as: 261215-live-run-time-limit-keys
FKA:
AKA: adjust the active run's time limit from vim
Legacy index:

keywords: inception, surface, usability, vim, shell, timeout

Related: `260803-language-exec-fenced-block-lane`

# Adjust the active run's time limit from Vim

## Intent

Give the operator one keystroke to double the active shell run’s remaining time and another to remove its time limit. Both actions give immediate feedback.

## Operator scenario

A USER or ASSISTANT shell run is still making progress as its deadline
approaches. The operator wants to keep the current process running. A
prompt for a new duration can take longer than the time left.

## Acceptance criteria

- One Vim keystroke doubles the time remaining at the moment the active
  run accepts the action. With 5 seconds left, the new deadline is about
  10 seconds away. Repeated presses use the updated time remaining.
- Another Vim keystroke removes the active run's time limit. The shell
  continues until it exits or the operator cancels it.
- Both actions give immediate feedback in Vim. Show the updated time
  remaining or that the run has no time limit. If the run already
  timed out, say so and leave its terminal result intact.
- The controls apply to the current invocation in either shell lane.
  Existing cancellation remains available.
