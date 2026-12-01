# Phase 03 source synchronization and commit plan

## Observed state

The Windows working directory is a source workspace without Git metadata. `git rev-parse --show-toplevel` failed, and the workspace, its parent and the local shutdown snapshot folders did not contain a `.git` marker. This establishes the missing metadata. The cause and history of how the copy was made remain unknown.

The authenticated Pi production worktree at `/home/admin/projects/smart-wash-pro` was clean on `main` at `46658c9c993162d12533dd3353ad9f8d6bbf920a`. Read-only GitHub `ls-remote` reported the same commit for `HEAD` and `refs/heads/main`. Its tracked `firmware` subtree contained only `firmware/esp32/.gitkeep`. Existing production documentation may share names with Windows documents, so integrate its changes by hunk.

## Staged plan

1. Preserve the Windows workspace and verified Phase 03.1 ZIP as inputs. Leave the production Pi checkout alone. Create a new empty checkout under a unique, explicitly named Windows staging directory after starting the integration task.
2. Clone the confirmed GitHub repository into the fresh directory. Confirm the fetched `origin/main` revision. If it has advanced, inspect the intervening commits before applying any delta. Create a local work branch from the verified base.
3. Inventory tracked production paths and reviewed Windows additions. Compare the same-named documentation with `git diff --no-index`, preserving production history and inserting only reviewed Phase 03 sections. Add the reviewed firmware source, build defaults and the isolated Phase 03.2 reader and tests. Treat the older Windows build record and output staging directories as supporting inputs with their own provenance.
4. Verify each candidate file and inspect the complete diff. Keep private factory firmware, release ZIPs and generated binaries, backups, private logs and serial IDs, credentials, DBs, generated sdkconfig, and tool installations outside the Git change. Preserve any unrelated or uncommitted changes as separate inputs. Add ignore rules only where the fresh checkout requires them.
5. Run offline reader tests and validate benchmark source/config provenance. If production code enters scope, run the relevant production tests with a temporary SQLite database. Present the exact base, files, exclusions and test evidence for owner review.
6. Obtain separate approval for any commit or push. Keep any future production deployment separate from source synchronization.

Repository: [Smart Wash Pro](https://github.com/mdmustafizur5363-web/Smart-Wash-Pro).

## Prepared Windows review checkout

Fetched `origin/main` resolved to `46658c9c993162d12533dd3353ad9f8d6bbf920a`. A clean, independent checkout was created under the Windows bench staging directory and a local `phase03/bench-review` branch was anchored to that exact commit. The existing Windows workspace retains its original files and missing Git metadata. Production stays on its existing checkout.

The overlay is unstaged for owner review. It adds the accepted Phase 03.1 firmware source and build defaults, Phase 03.2 reader, tests and preflight, and the Phase 03 acceptance documents. It inserts Phase 03 sections into the tracked roadmap and progress rather than replacing production history. The effective configuration, ZIPs, hardware capture, published backups and private factory flash files stay with their evidence and release directories. The early `firmware/bravion_esp32s3_bench/BUILD-RECORD.md` predates the accepted A2 report and is retained as local historical evidence. Phase 03.3 is a new isolated project and decoder in the review checkout.
