# Run rules: <run>

Overrides only. Anything the workspace already says is not repeated here. Never tell a worker to write its scripts to a
folder outside its worktree and `sessions/<item>/`, unless that folder stands under `run: writable_dirs` in
`workspace.yaml`: its file tools are refused there.

## Overrides
