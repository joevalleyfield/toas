Filed as: 261223-linux-xtrace-shell-runtime
FKA:
AKA: Ubuntu xtrace attribution CI failures
Legacy index:

keywords: correctness, shell, xtrace, linux

Related: `261219-xtrace-attribution-fidelity`; `261219-xtrace-pipeline-attribution`

# Restore Linux xtrace attribution with the default shell runtime

## Intent

Restore numbered traces, assignment context, and pipeline reader blocks on
Ubuntu. Its default `sh` is Dash, whose trace omits `LINENO` and combines
inline assignments with the traced command.

## Implementation and verification

Default Linux xtrace launches use Bash in POSIX mode for inline and file
scripts. Explicit and configured shell runtimes retain their selection.
File-script traces use a zero line number when the selected shell cannot
supply one, so these commands can still be rendered as trace sections.

On Ubuntu, the seven attributed-output failures reproduced at `1d878ad`.
All 35 tests in `tests/test_attributed_shell_output.py` then passed. Actual
`toas step` and fresh-process `toas transcript` output both retained an
inline assignment and the same file block for `cat sample.py | head -n 2`.

The configured Dash file-script path also passed a CLI smoke check. The
full repository check passed on Ubuntu 26.04.1 ARM64 with Python 3.12:
5,576 tests passed, 48 skipped, 100% coverage, and 17 acceptance tests.
The release gate passed with the existing upstream tags fetched locally.

## Release Note

Default Linux xtrace launches now use `bash --posix` so inline assignments, line numbers, and pipeline reader blocks attribute accurately on Ubuntu Dash hosts, while explicit and configured shell runtimes keep their selection.
