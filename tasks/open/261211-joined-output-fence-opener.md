Filed as: 261211-joined-output-fence-opener
FKA:
AKA: investigate joined output fence opener
Legacy index:

keywords: active, investigation, runtime, transcript, projection

# Investigate joined output fence opener

## Intent

Find where the newline between a stream label and its output fence disappears before transcript adoption.

## Observed evidence

- In local session `.toas/session-261211-1854-close-model-effort-configuration.md`
  at line 1901, a Python result has `stdout: ` on the same line as its
  `toas-output kind=stdout` fence opener. The parser reads the bare fence
  at line 1929 as an opener and absorbs the first assistant reply into
  the preceding user turn on the next step.
- Re-rendering the recorded Python result from journal line 1039 with the
  installed TOAS places the label and opener on separate lines. The first
  durable message adopting the result, at line 1042, already has them joined.
- In an in-memory copy, restoring the newline makes the first assistant
  heading parse as a turn boundary again.

## Investigation

Reproduce with a harmless Python stdout fixture. Compare the exact bytes and
chunk boundaries at result rendering, host projection, Vim buffer insertion
and finalization, and transcript submission. Identify the first stage where
the newline differs, or record the earliest and latest known versions of the
text if the fault cannot be reproduced. Check which transports or result
types share the affected path.

Record a minimal reproduction and the owning component if identified. Use
the findings to decide whether to promote this task to a fix or file separate
follow-ons. Removing redundant stream labels is a separate candidate change
and does not establish where this newline disappeared.
