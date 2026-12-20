Filed as: 261220-config-llm-unknown-key-typeerror
FKA:
AKA:
Legacy index:

keywords: surface, implementation, active, usability

# Unknown `[llm]` keys in `config.toml` raise raw `TypeError`

## Observation

During live practitioner setup with `.toas/config.toml` containing `api_key = "local"` under `[llm]`, every `toas` command failed during logging/config bootstrap with an unhandled traceback:

```text
TypeError: LLMPolicy.__init__() got an unexpected keyword argument 'api_key'
```

(`src/toas/config_overrides.py:176`, `_build_llm_policy`)

## Expected

Invalid or unknown config keys under `[llm]` (especially common guesses like `api_key`) should produce a structured config validation error (or diagnostic) naming the unsupported key and, where helpful, pointing to `api_key_source` / `api_key_ref` / `TOAS_LLM_API_KEY`.

## Acceptance

Exercise the actual CLI, preserve existing transcript selection and stdout contracts, and pass the full check.

## Resolution (verified 2026-12-20)

Configuration construction validates top-level `[llm]` keys against the
policy schema after legacy aliases have been resolved. CLI bootstrap reports
invalid configuration as a concise failure before dispatch. Real `toas step`
with `api_key = "sentinel-secret"` exited 1 with empty stdout and a diagnostic
naming `llm.api_key`, the supported credential references, and the default env
variable. The diagnostic contained neither the secret nor a traceback. A second
run with `bogus` named only `llm.bogus` and omitted credential advice.

## Release Note

Unknown `[llm]` configuration keys now produce concise startup diagnostics
with guidance on credential references instead of a Python traceback.
