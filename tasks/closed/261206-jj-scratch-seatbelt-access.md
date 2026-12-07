Filed as: 261206-jj-scratch-seatbelt-access
FKA:
AKA: jj workspace creation under Seatbelt
Legacy index:

keywords: docs, workflow, permissions

# Document shared metadata writes during jj workspace creation

Status: DONE

Creating a scratch workspace under a writable temporary directory failed
when the colocated Git backend tried to create .git/worktrees metadata in
the source repository. The bundled and installed skills now explain
the shared metadata writes and the approval path for retrying creation.
They also cover checking for partial creation and identify the limitations
of a plain scratch copy.
