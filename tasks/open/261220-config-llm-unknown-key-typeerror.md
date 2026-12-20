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
