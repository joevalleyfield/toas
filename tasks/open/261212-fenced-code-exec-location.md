# Make fenced execution location visible

Filed as: 261212-fenced-code-exec-location
FKA:
AKA: fenced-code exec target, assigned execution location
Legacy index:
keywords: surface, investigation, active, usability, transcript

## Operator report

Local TOAS dogfooding intake on 2026-12-12 reports that the default
fenced-code initiation prompt does not show how to write to a chosen
location. With no location supplied, the assigned location does not
round-trip to the assistant.

## Next action

On baseline `20ce6562`, render the default fenced-code initiation prompt
and step a harmless fence once with default location and once with an
explicit location. Distinguish the script destination from the child
working directory. Inspect both the returned RESULT and durable facts,
then check what an adopted RESULT exposes to the model.

If the existing fence contract settles the requested behavior, fix the
discoverability or projection gap and verify the same sequence again.
Preserve authored transcript bytes, append-only journal semantics, and
the existing execution authority. If the location contract leaves a
product choice open, record the smallest replay and exact choice here.
