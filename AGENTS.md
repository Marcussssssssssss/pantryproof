\# Workspace Rules

1\. Never create backup folders, handoff clones, or scratch directories outside `D:\\Heng\\FYP2\\pantryproof`.

2\. Put all new research outputs, `--out` targets, and temporary files inside `local\_workspace/`.

3\. Use Git branches inside this repo for experiments instead of copying the folder.

4\. Never commit files inside `local\_workspace/` or raw receipt images.

## Development synchronization

For PantryProof implementation work, review the full Git status and fetch GitHub references before committing. Inspect relevant upstream changes, run focused verification, and update the affected documentation. Commit repository-safe work at coherent milestones, push the designated branch without force, then fetch and verify that the local and remote tips match. Report the branch, commit, and relevant pull request status. Protect private data, model binaries, credentials, signing material, and local build or evidence artifacts. Merging to the default branch or changing another contributor’s branch requires separate authorization.

