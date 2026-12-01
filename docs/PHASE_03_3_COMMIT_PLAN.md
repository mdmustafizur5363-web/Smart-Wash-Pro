# Phase 03.3 source and documentation commit plan

Status on 2026-12-02: **Steps 1–6 prepared under owner approval and stopped at the commit approval checkpoint.**

- An isolated clone on the Pi, at branch `phase03/bench-acceptance` from `46658c9`, holds the uncommitted overlay.
- The two proposed commit trees were built with private temporary indexes.
- Nothing is committed or pushed.
- Each step marked *approval* needs a separate owner decision.

The three Windows PowerShell helper scripts were syntax-checked on Windows (parse errors 0) and were not executed.

## Verified state (read-only, 19:0xZ)

- **GitHub `main`:** `46658c9c993162d12533dd3353ad9f8d6bbf920a`, confirmed by anonymous HTTPS `ls-remote`.
- **Production checkout on the Pi:** `/home/admin/projects/smart-wash-pro`, clean at the same commit, tracking `origin/main`.
  - Origin uses SSH (`git@github.com`). From the `admin` account this returns `Permission denied (publickey)`, so the Pi cannot push or fetch over SSH without the owner's key.
- **Already tracked Phase 03 content:** only `firmware/esp32/.gitkeep`. None of the Phase 03.1–03.3 firmware, bench tools or Phase 03 documents is in Git yet.
- **Windows tooling:** no `git.exe` exists on the Windows machine, so commits cannot be made there without installing Git.
- **Windows review checkout:** `.bench-build/source-phase03-20261130T114321Z`, branch `phase03/bench-review`, anchored to `46658c9`. It holds the unstaged Phase 03.1–03.2 overlay that Codex prepared and that the owner has not reviewed yet (see `PHASE_03_SOURCE_SYNC_PLAN.md`).
- **Staged-file comparison:** 16 of the 19 verified staged Phase 03.3 files are already in that overlay with identical SHA-256. Three are missing:
  - `firmware/bench-tools/pi_v2_serial_bench.py`, the live runner;
  - `verify_pi_runner_offline.py`, which sits at the stage root and locates tools via `Path(__file__).parent / "firmware/bench-tools"`;
  - `docs/PHASE_03_3_PI_V2_ACCEPTANCE.md`, whose final version lives in the Windows workspace.
- `docs/PHASE_03_4_HX711_LOAD_CELL_PLAN.md` and this plan are also new.

## Recommended approach

Work in a **new isolated clone on the Pi**, never in the production checkout and never on Windows.

- The Pi already has Git 2.47.3 and Python 3.13, and runs the offline tests natively.
- Cloning locally from the production checkout needs no network and does not touch production.
- The push stays with the owner, as it did for `46658c9`.

## Steps

1. **Prepare the clone** (no approval needed, nothing leaves the bench area).
   1. `git clone --no-hardlinks /home/admin/projects/smart-wash-pro /home/admin/bravion-bench/source-phase03.3-<ts>`.
   2. Set `origin` to the GitHub URL and verify HEAD `46658c9` against the HTTPS `ls-remote`.
   3. Create branch `phase03/bench-acceptance`.
2. **Apply the overlay.**
   1. Transfer the Windows review checkout's working-tree files (not its `.git`) as a tar with SHA-256.
   2. Overlay them onto the clone.
   3. Add the three missing Phase 03.3 files from the verified stage, the final acceptance document, the 03.4 plan and this plan.
3. **Relocate `verify_pi_runner_offline.py`** (owner approved 2026-12-02). It moves to `firmware/bench-tools/`, and its tool path becomes `Path(__file__).resolve().parent`. Only that line and the docstring change, and the result is verified by running it from the new location. The stage original stays unchanged in the Phase 03.3 release.
4. **Review the full diff.** I will present `git status`, `git diff --stat` and the complete diff for the existing tracked files `docs/ROADMAP.md`, `docs/PROGRESS.md` and `.gitignore`. Production history must be preserved and only Phase 03 sections inserted. Items to check:
   - `firmware/bravion_esp32s3_bench/sdkconfig.n8r8`: confirm it is a hand-written defaults profile, not a generated `sdkconfig`.
   - The Windows-only helpers `audit_bench_firmware.ps1`, `build_bench_firmware.ps1` and `esp32_identify_windows.ps1`: scan them for local paths and identifiers.
   - `.gitignore`: add `firmware/**/build/`, `firmware/**/sdkconfig` and `*.jsonl` only if needed.
5. **Exclusion and sanitization scan** across the whole diff. Nothing from this list may enter the change:
   - LAN addresses, raw USB serials or by-id names, e-mail, keys, passwords;
   - DBs, ZIPs, `.bin`/`.elf`, generated `sdkconfig`, captures/JSONL, backups, factory images, toolchains.

   The sanitized evidence stays in the releases.
6. **Tests in the clone.**
   - `run_telemetry_offline_tests.sh`, which must give 31/31 plus 4/4 golden vectors.
   - The heartbeat v1 tests.
   - `verify_pi_runner_offline.py`.
   - Production backend tests with a temporary SQLite database. These are not strictly required, because no backend code changes, but they are cheap as a regression guard. The live database is never used.
7. **Commit** (*approval*). The recommendation is two commits on `phase03/bench-acceptance`, in this order:
   1. `Add Phase 03.1–03.2 ESP32-S3 bench firmware, UART heartbeat reader and acceptance docs`
   2. `Add Phase 03.3 v2 telemetry firmware, decoder, read-only serial bench runner and Pi acceptance`

   The author identity is taken from the existing repository configuration. Hooks and signing must not be bypassed.
8. **Push** (*separate approval, owner-executed*).
   - The owner pushes the branch, or fast-forwards `main`. The owner's credential is needed because the Pi `admin` SSH key is not authorised on GitHub.
   - The recommendation is to push the branch first and merge through a pull request, so `main` gets reviewable history.
9. **Production checkout and deployment.** Leave the production checkout on `46658c9`. Pulling the new commits into production is a deployment change with its own approval. The commits add only `firmware/` and `docs/` files, so no service restart is involved.

## Not in scope

- Kiosk `NRestarts=1` diagnosis and the retry-procedure review (Phase 03.3 open items).
- RTC battery and journald maintenance.
- Any firmware build or flash.
- Phase 03.4 implementation.
