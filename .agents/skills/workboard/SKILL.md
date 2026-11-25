---
name: workboard
description: Preview or apply a TOAS repository task closure or reopening and refresh the workboard. Use when asked to move a task between the open and closed queues.
---

# Workboard

Task files are authoritative. Read the task and record any requested closure
rationale in the task file. The companion script moves the file and runs the
repository's workboard generator. Use the same script from TOAS or another
agent host.

From the repository root, preview the requested move:

```bash
python3 .agents/skills/workboard/scripts/move_task.py close TASK-ID --dry-run
```

Use `reopen` for the reverse move. Apply a requested move by repeating the
command without `--dry-run`. Use the task filename stem as the ID. For a review
or proposal, show the preview and stop there.
