# Obsidian MySQL MCP Release and C-Phase Design Plan

> **Execution status (2026-11-26):** Tasks 1-3 and 5-7 are complete. Task 4 is
> intentionally deferred because GitHub publication was stopped by the user.
> The C-stage implementation and its live MySQL verification were delivered in
> later commits. The unchecked boxes below preserve the original plan.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Publish the verified A-stage implementation as an independent private repository, then lock down the C-stage bidirectional-sync rules before any code can modify `wiki/`, `raw/`, or `我/`.

**Architecture:** Markdown remains the canonical note body. MySQL remains the index, revision ledger, change log, and audit store. This plan releases the current working tree without involving the outer `insight-report` Git repository, then produces a testable three-way sync contract using Markdown, MySQL current state, and a persisted common baseline.

**Tech Stack:** Python 3.10+, MCP Python SDK, Starlette, PyMySQL, MySQL 8, pytest, GitHub Actions, PyInstaller, PowerShell on Windows.

**Spec:** `README.md` is the A-stage specification. The C-stage requirements are fixed by Tasks 5-6 in this plan; implementation must wait for the resulting design review.

## Global Constraints

- Obsidian Markdown files are the editable source of truth.
- MySQL stores search data, document identity, revisions, sync metadata, conflicts, and audit records.
- MCP writes remain limited to `inbox/` throughout this plan.
- Do not grant MCP write access to `wiki/`, `raw/`, or `我/`.
- Never store the MySQL password in source, configuration examples, logs, commits, or the plan.
- MySQL must be a normal local MySQL 8 installation. Do not introduce enterprise-only features or Docker.
- Work only in `C:\Toms_computer\codex\obsidian-mysql-mcp` for repository operations.
- Never use the outer `insight-report` Git remote for this project.
- Keep `document_id` stable across content updates and unambiguous renames.
- Use `pytest` as the automated verification gate.
- The current `/health` and `/mcp` lifespan fix must be committed before any GitHub release.
- Run the existing 24-test suite before changing it.
- Release the first GitHub repository as private. Making it public requires a separate explicit user decision.

## File Structure

**Release-only changes**

- Modify: `tests/test_mcp_transport.py` - prove that a real MCP initialize request succeeds through the same application that serves `/health`.
- Review: `.gitignore` - keep build artifacts, local config, logs, caches, and PyInstaller specs out of Git.
- Review: `.github/workflows/tests.yml` - Windows CI must execute the same pytest suite.
- Review: `README.md` - installation, password handling, MCP transport, and A-stage write boundary must match the code.

**C-stage design output**

- Create: `docs/superpowers/specs/2026-11-24-obsidian-mysql-sync-design.md` - authoritative conflict, rename, deletion, apply-order, and manual-resolution rules.
- Create: `tests/test_sync_design_examples.py` only during the later C-stage implementation plan, after this design is approved. Do not write sync implementation code in this plan.

### Task 1: Reconfirm the Release Baseline

**Files:**

- Review: `.gitignore`
- Review: `.github/workflows/tests.yml`
- Test: entire `tests/` directory

- [ ] **Step 1: Confirm the working directory and parent repository boundary**

Run:

```powershell
$project = (Resolve-Path 'C:\Toms_computer\codex\obsidian-mysql-mcp').Path
$project
git -C $project rev-parse --show-toplevel
```

Expected: the first command prints `C:\Toms_computer\codex\obsidian-mysql-mcp`. The second command may print `C:/Toms_computer/codex` until Task 3 initializes the independent repository. This is a warning only; do not stage or commit through the parent repository.

- [ ] **Step 2: Run the existing suite before changing release tests**

Run:

```powershell
$env:PYTHONPATH = 'src'
python -m pytest -q
```

Expected: `24 passed`. If the count differs, record the exact failures before continuing.

- [ ] **Step 3: Verify the ignore rules cover generated and private files**

Run:

```powershell
git check-ignore -v build dist .pytest_cache config.local.toml mcp-server.log ObsidianMySQLMCP.spec
```

Expected: every path is matched by a rule in `.gitignore`. `tests/test_packaging.py` may still read `build.ps1`; the generated `.spec` files themselves must remain untracked.

- [ ] **Step 4: Scan source candidates for a literal password**

Run:

```powershell
rg -n --hidden --glob '!build/**' --glob '!dist/**' --glob '!*.spec' --glob '!.pytest_cache/**' --glob '!__pycache__/**' 'mysql_password\s*=\s*"[^"]+"|OBSIDIAN_MYSQL_PASSWORD\s*=\s*"[^"<][^"]*"' .
```

Expected: no match containing a real credential. Test literals such as `password="test"` in `tests/test_service_mysql_setup.py` are acceptable only after confirming they are synthetic.

- [ ] **Step 5: Confirm the README matches the implemented transport and write boundary**

Run:

```powershell
Select-String -Path README.md -Pattern '/health','/mcp','inbox/','OBSIDIAN_MYSQL_PASSWORD'
```

Expected: the README names loopback-only streamable HTTP, `inbox/` as the only MCP write target, and password-only environment/GUI handling.

### Task 2: Add a Protocol-Level MCP Regression Test

**Files:**

- Modify: `tests/test_mcp_transport.py`
- Test: `tests/test_mcp_transport.py`

**Interfaces:**

- Consumes: `create_server(service: KnowledgeService) -> MCPServer`
- Consumes: `MCPServer.streamable_http_app(...) -> Starlette`
- Produces: a regression test requiring `/health` and `/mcp` to share the MCP lifespan.

- [ ] **Step 1: Replace the weak non-500 assertion with an initialize handshake test**

Use this complete test file content:

```python
from starlette.testclient import TestClient

from obsidian_mysql_mcp.mcp_server import create_server
from obsidian_mysql_mcp.repository import MemoryRepository
from obsidian_mysql_mcp.service import KnowledgeService


def test_health_and_mcp_share_app_lifespan(tmp_path):
    service = KnowledgeService(MemoryRepository(), str(tmp_path))
    app = create_server(service).streamable_http_app(
        streamable_http_path="/mcp", stateless_http=True, host="127.0.0.1"
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        health = client.get("/health")
        response = client.post(
            "/mcp",
            headers={
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest", "version": "1.0"},
                },
            },
        )

    assert health.status_code == 200
    assert health.json() == {"ok": True, "mcp_path": "/mcp"}
    assert response.status_code == 200
    assert "obsidian-mysql-mcp" in response.text
    assert "Task group is not initialized" not in response.text
```

- [ ] **Step 2: Run the transport test and diagnose any SDK mismatch**

Run:

```powershell
$env:PYTHONPATH = 'src'
python -m pytest tests/test_mcp_transport.py -q
```

Expected: `1 passed`. If the MCP SDK rejects the protocol version, use the version advertised by the installed SDK, keep the initialize request, and keep the assertion that the response is not the old lifespan `500`.

- [ ] **Step 3: Run the complete suite**

Run:

```powershell
$env:PYTHONPATH = 'src'
python -m pytest -q
```

Expected: all tests pass, with an initialize assertion stronger than the previous `GET /mcp != 500` check.

### Task 3: Initialize and Commit the Independent Release Repository

**Files:**

- Review: `.gitignore`
- Review: `LICENSE`
- Review: `README.md`
- Create: repository metadata under `.git/`

- [ ] **Step 1: Initialize a standalone repository inside the project only if none exists**

Run:

```powershell
$project = (Resolve-Path 'C:\Toms_computer\codex\obsidian-mysql-mcp').Path
if (-not (Test-Path (Join-Path $project '.git'))) {
    git -C $project init -b main
}
git -C $project rev-parse --show-toplevel
```

Expected: the final output is `C:/Toms_computer/codex/obsidian-mysql-mcp`. If it remains `C:/Toms_computer/codex`, stop because the project would otherwise be committed into `insight-report`.

- [ ] **Step 2: Inspect every candidate file before staging**

Run:

```powershell
$project = (Resolve-Path 'C:\Toms_computer\codex\obsidian-mysql-mcp').Path
git -C $project status --short --untracked-files=all
```

Expected: source, tests, docs, examples, `build.ps1`, `.gitignore`, `.github/`, `LICENSE`, and this plan are present. `build/`, `dist/`, `.pytest_cache/`, `__pycache__/`, `config.local.toml`, `mcp-server.log`, and generated `.spec` files are absent.

- [ ] **Step 3: Stage and review the initial release snapshot**

Run:

```powershell
$project = (Resolve-Path 'C:\Toms_computer\codex\obsidian-mysql-mcp').Path
git -C $project add .
git -C $project diff --cached --stat
git -C $project diff --cached --name-only
```

Expected: no generated binary, database dump, credential, temporary file, or parent-repository file is staged.

- [ ] **Step 4: Create the initial A-stage commit**

Run:

```powershell
$project = (Resolve-Path 'C:\Toms_computer\codex\obsidian-mysql-mcp').Path
git -C $project commit -m "feat: release obsidian mysql MCP index"
```

Expected: one initial commit contains the current A-stage source, tests, documentation, CI, the `/mcp` lifespan fix, and the strengthened transport regression.

### Task 4: Publish and Verify the Private GitHub Repository

**Files:**

- Review: `.github/workflows/tests.yml`
- External state: `https://github.com/TomJiang123/obsidian-mysql-mcp`

**Interfaces:**

- Consumes: the independent Git repository created in Task 3
- Produces: a private `origin` remote and a successful GitHub Actions test run

- [ ] **Step 1: Check whether the destination repository already exists**

Run:

```powershell
gh repo view TomJiang123/obsidian-mysql-mcp
```

Expected: either repository metadata is displayed or GitHub reports that the repository was not found. Do not push to `TomJiang123/insight-report` under any condition.

- [ ] **Step 2: Create the private repository and push the current branch**

Run only when Step 1 reports that the repository does not exist:

```powershell
$project = (Resolve-Path 'C:\Toms_computer\codex\obsidian-mysql-mcp').Path
gh repo create TomJiang123/obsidian-mysql-mcp --private --source $project --remote origin --push
```

Expected: GitHub creates a private repository and pushes `main`. If the repository already exists, add the remote explicitly and push:

```powershell
$project = (Resolve-Path 'C:\Toms_computer\codex\obsidian-mysql-mcp').Path
if (git -C $project remote get-url origin 2>$null) {
    git -C $project remote set-url origin https://github.com/TomJiang123/obsidian-mysql-mcp.git
} else {
    git -C $project remote add origin https://github.com/TomJiang123/obsidian-mysql-mcp.git
}
git -C $project push -u origin main
```

- [ ] **Step 3: Verify local and remote repository identity**

Run:

```powershell
$project = (Resolve-Path 'C:\Toms_computer\codex\obsidian-mysql-mcp').Path
git -C $project remote -v
git -C $project status --short --branch
git -C $project rev-parse --show-toplevel
```

Expected: `origin` points to `TomJiang123/obsidian-mysql-mcp`, the branch is `main` with no pending release files, and the repository root is the project directory.

- [ ] **Step 4: Verify the CI result for the pushed commit**

Run:

```powershell
gh run list --repo TomJiang123/obsidian-mysql-mcp --limit 3
gh run watch --repo TomJiang123/obsidian-mysql-mcp --exit-status
```

Expected: the Windows pytest workflow completes successfully. If Actions fails, fix the failing test or workflow in a separate commit; do not tag or announce the release while CI is failing.

### Task 5: Write the C-Phase Sync Design

**Files:**

- Create: `docs/superpowers/specs/2026-11-24-obsidian-mysql-sync-design.md`
- Review: `src/obsidian_mysql_mcp/models.py`
- Review: `src/obsidian_mysql_mcp/schema.sql`
- Review: `src/obsidian_mysql_mcp/repository.py`
- Review: `src/obsidian_mysql_mcp/indexer.py`
- Review: `src/obsidian_mysql_mcp/service.py`

**Interfaces:**

- Consumes: `Note.document_id`, `Note.path`, `Note.content_hash`, `Note.revision`, and `Note.writer_owner`
- Consumes: existing `documents`, `sync_changes`, and `write_audit` tables
- Produces: one decision table that later `plan_sync()` and `apply_sync()` implementations must satisfy exactly

- [ ] **Step 1: Define the three observed states in the design document**

The document must define these exact values:

```text
base_hash   = content hash shared by Markdown and MySQL after the last successful synchronization
local_hash  = current SHA-256 of the Markdown file
remote_hash = current SHA-256 stored for the MySQL document
```

It must also state:

```text
local_changed  = local_hash  != base_hash
remote_changed = remote_hash != base_hash
```

- [ ] **Step 2: Add the complete content-change decision table**

The design must include this table with no unassigned state:

| Local changed | Remote changed | Hash relation | Required action |
| --- | --- | --- | --- |
| No | No | local == remote == base | Skip and keep the existing baseline |
| Yes | No | local != base; remote == base | Index Markdown into MySQL, then advance the baseline to `local_hash` |
| No | Yes | local == base; remote != base | Atomically replace only the authorized Markdown target with MySQL content, then advance the baseline to `remote_hash` |
| Yes | Yes | local == remote != base | Treat as convergence, advance the baseline, and emit no file write |
| Yes | Yes | local != remote | Create one unresolved conflict and modify neither source |

- [ ] **Step 3: Add the complete rename and deletion decision table**

The design must require:

| Situation | Required action |
| --- | --- |
| Exactly one missing old path and one new path with matching `base_hash` | Preserve `document_id`, update the path, and emit `rename` |
| Multiple new paths match one old document | Create a rename conflict; do not assign the old identity to any candidate |
| New local file has a `document_id` that already belongs to another path | Create an identity conflict; do not overwrite either path |
| Markdown missing, MySQL unchanged from base | Soft-delete MySQL, record a Markdown delete baseline, and emit no filesystem write |
| MySQL deleted, Markdown unchanged from base | Remove or trash the authorized Markdown file only after the manual-resolution gate, then record the deletion |
| One side deletes while the other changed content | Create a delete/edit conflict and modify neither source |
| Both sides deleted | Advance to a deletion baseline and record the tombstone |

- [ ] **Step 4: Define atomic apply and recovery rules**

The design must require this order for every applicable operation:

```text
1. Generate a dry-run plan containing hashes and target paths.
2. Verify every target path remains inside the configured vault root.
3. Acquire the local sync lock.
4. Write a temporary file beside the final target and flush it to disk.
5. Recheck the source hash before replacing the target.
6. Replace the target atomically.
7. Commit the MySQL document and baseline in one transaction.
8. Release the lock and append the audit record.
```

It must state that a failure before step 6 leaves the original file untouched, and that a failure after step 6 produces a recovery record rather than silently retrying a changed file.

- [ ] **Step 5: Keep the write-authorization boundary explicit**

The design must state:

```text
This design does not authorize MCP writes outside inbox/.
Remote-to-Markdown apply is initially limited to an explicit CLI command in dry-run mode.
Any later path allowlist expansion requires a separate user-approved design and tests.
```

- [ ] **Step 6: Review the design against the handoff requirements**

Run:

```powershell
rg -n 'base_hash|local_hash|remote_hash|conflict|rename|delete|atomic|inbox/' docs/superpowers/specs/2026-11-24-obsidian-mysql-sync-design.md
```

Expected: every required concept appears in a concrete rule or acceptance criterion. If any rule can produce two outcomes for the same hashes, fix the rule before proceeding.

### Task 6: Define the C-Phase Acceptance Matrix

**Files:**

- Modify: `docs/superpowers/specs/2026-11-24-obsidian-mysql-sync-design.md`
- Future test file: `tests/test_sync_design_examples.py`

**Interfaces:**

- Consumes: the Task 5 decision tables
- Produces: exact test scenarios for the later sync implementation plan

- [ ] **Step 1: Record the minimum required test scenarios**

Append these named scenarios to the design document:

```text
clean_local_update_indexes_mysql
clean_remote_update_publishes_markdown
both_sides_converge_without_write
divergent_edits_create_conflict_without_write
rename_preserves_document_id
ambiguous_rename_creates_conflict
local_delete_soft_deletes_mysql
remote_delete_requires_manual_resolution_initially
delete_edit_conflict_modifies_neither_source
both_sides_delete_records_tombstone
path_traversal_is_rejected_before_write
source_changed_after_plan_is_rejected
mysql_commit_failure_preserves_markdown
```

- [ ] **Step 2: Specify required assertions for every scenario**

The acceptance matrix must assert at least these outputs:

```text
returned action kind
final Markdown bytes
final MySQL body and content_hash
final baseline hash
number of sync_changes rows
number of unresolved sync_conflicts rows
write audit presence or absence
```

- [ ] **Step 3: Define the implementation gate**

Add this exact gate to the design:

```text
C-stage implementation may start only after all thirteen scenario rows have one unambiguous expected result and the user has reviewed the inbox-only write boundary.
```

- [ ] **Step 4: Verify the document is complete**

Run:

```powershell
$design = 'docs/superpowers/specs/2026-11-24-obsidian-mysql-sync-design.md'
$names = 'clean_local_update_indexes_mysql','clean_remote_update_publishes_markdown','both_sides_converge_without_write','divergent_edits_create_conflict_without_write','rename_preserves_document_id','ambiguous_rename_creates_conflict','local_delete_soft_deletes_mysql','remote_delete_requires_manual_resolution_initially','delete_edit_conflict_modifies_neither_source','both_sides_delete_records_tombstone','path_traversal_is_rejected_before_write','source_changed_after_plan_is_rejected','mysql_commit_failure_preserves_markdown'
$names | ForEach-Object { if (-not (Select-String -Quiet -Path $design -SimpleMatch $_)) { throw "missing scenario: $_" } }
```

Expected: the command exits with code 0 and prints no missing scenario.

- [ ] **Step 5: Commit the C-phase design and this plan**

Run:

```powershell
$project = (Resolve-Path 'C:\Toms_computer\codex\obsidian-mysql-mcp').Path
git -C $project add docs/superpowers/specs/2026-11-24-obsidian-mysql-sync-design.md docs/superpowers/plans/2026-11-24-obsidian-mysql-mcp-release-and-c-phase.md
git -C $project commit -m "docs: define bidirectional sync conflict rules"
```

Expected: the commit contains the design, acceptance matrix, and this plan. It contains no changes to MCP write permissions or note files.

### Task 7: Hand Off the Next Implementation Plan

**Files:**

- Review: `docs/superpowers/specs/2026-11-24-obsidian-mysql-sync-design.md`
- Review: `docs/superpowers/plans/2026-11-24-obsidian-mysql-mcp-release-and-c-phase.md`

- [ ] **Step 1: Run the full A-stage suite once more**

Run:

```powershell
$env:PYTHONPATH = 'src'
python -m pytest -q
```

Expected: every test passes after the protocol regression addition.

- [ ] **Step 2: Confirm no C-stage write capability escaped into the A-stage release**

Run:

```powershell
rg -n 'wiki/|raw/|我/' src tests docs
```

Expected: matches, if any, are documentation statements about the existing write restriction or future non-authorized scope. No service code writes to those directories.

- [ ] **Step 3: Record the exact next-plan boundary**

The next implementation plan must start with schema and repository changes for a persisted common baseline and conflict records, followed by a pure dry-run planner, then apply logic. It must not begin by widening MCP write permissions.

- [ ] **Step 4: Report release and design status to the user**

The final handoff must state:

```text
A-stage repository URL
initial release commit SHA
GitHub Actions result
current pytest result
C-stage design path
explicit statement that inbox-only MCP writes are unchanged
```

Expected: the user can verify the release and review the sync rules without reading application code.

## Self-Review

- Release scope maps to Tasks 1-4 and includes the uncommitted `/mcp` lifespan fix.
- Security scope maps to Tasks 1 and 5-7, with the MySQL password excluded from all files.
- C-stage conflict requirements map to Tasks 5-6 and cover clean updates, convergent edits, divergent edits, rename ambiguity, deletion, path traversal, stale plans, and transactional recovery.
- No task modifies MCP write permissions or writes to `wiki/`, `raw/`, or `我/`.
- All implementation interfaces consume existing `Note` fields and the existing repository boundary; no speculative Rust or database replacement is introduced.
