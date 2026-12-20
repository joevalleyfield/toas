Filed as: 261219-remove-toas-stdio-contract-prototype
FKA:
AKA: toas_stdio_contract.vim; stdio contract prototype cleanup
Legacy index:

keywords: vim, cleanup, historical

# Remove `toas_stdio_contract.vim` Prototype and Test Driver

## Intent

Remove the superseded `toas_stdio_contract.vim` experiment and its isolated test harness now that `vim/plugin/toas.vim` owns the local-host stdio transport.

## Scope

Remove the 4 self-contained files:
- `vim/plugin/toas_stdio_contract.vim`
- `tests/vim/stdio_contract_host_service.py`
- `tests/vim/vim_driver_contract_plugin.py`
- `tests/test_vim_driver_contract_plugin.py`

Nothing in `src/`, `vim/plugin/toas.vim`, CI, or other tests references these files.

## Status

- Done (2026-12-19).

Landed in `f59af707`; all four listed prototype files are absent and the integrated `e3fe1dd7` full check passed. The only remaining non-task reference is an historical test timing measurement.

## Release Note

none
