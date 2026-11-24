# Obsidian MySQL Bidirectional Sync Design

**Status:** approved for implementation planning, not implemented

**Scope:** Define conflict, rename, deletion, atomic-apply, and recovery behavior for the C stage. The current MCP interface remains an A-stage read/index/append service.

## Invariants

- Markdown is the editable source of truth.
- `document_id` is stable across content updates and unambiguous renames.
- A successful synchronization persists the same `base_hash` for the Markdown file and the MySQL document.
- The planner is pure: it reads Markdown and MySQL state and returns actions without changing either source.
- The applier is the only component allowed to write authorized Markdown files.
- A conflict modifies neither Markdown nor MySQL content.
- Audit records identify the initiating actor, plan, source hashes, target paths, and outcome.

## Persisted State

The existing `documents.content_hash` remains the MySQL content hash. C-stage schema changes must add these records before implementation:

```text
sync_baselines(document_id PRIMARY KEY, base_hash CHAR(64), base_path VARCHAR(700), updated_at DATETIME(6))
sync_conflicts(id BIGINT PRIMARY KEY, document_id CHAR(64), kind VARCHAR(32), local_hash CHAR(64),
               remote_hash CHAR(64), base_hash CHAR(64), created_at DATETIME(6), resolved_at DATETIME(6) NULL)
sync_apply_journal(id BIGINT PRIMARY KEY, conflict_id BIGINT NULL, target_path VARCHAR(700),
                   expected_before_hash CHAR(64), replacement_hash CHAR(64), status VARCHAR(32),
                   created_at DATETIME(6), completed_at DATETIME(6) NULL)
```

`sync_changes` records observed content and path changes. `sync_baselines` records the last common state. `sync_conflicts` preserves unresolved decisions. `sync_apply_journal` detects an interrupted Markdown replacement and prevents a blind retry.

## Three-Way Comparison

```text
base_hash   = content hash shared by Markdown and MySQL after the last successful synchronization
local_hash  = current SHA-256 of the Markdown file
remote_hash = current SHA-256 stored for the MySQL document

local_changed  = local_hash  != base_hash
remote_changed = remote_hash != base_hash
```

Every planned action carries `document_id`, `base_hash`, `local_hash`, `remote_hash`, `source_path`, and `target_path`. Every applier rechecks the source state against the plan before making a change.

## Content Decision Table

| Local changed | Remote changed | Hash relation | Required action |
| --- | --- | --- | --- |
| No | No | local == remote == base | Skip and keep the existing baseline |
| Yes | No | local != base; remote == base | Index Markdown into MySQL, then advance the baseline to `local_hash` |
| No | Yes | local == base; remote != base | Atomically replace only the authorized Markdown target with MySQL content, then advance the baseline to `remote_hash` |
| Yes | Yes | local == remote != base | Treat as convergence, advance the baseline, and emit no file write |
| Yes | Yes | local != remote | Create one unresolved conflict and modify neither source |

## Rename and Deletion Decision Table

| Situation | Required action |
| --- | --- |
| Exactly one missing old path and one new path with matching `base_hash` | Preserve `document_id`, update the path, and emit `rename` |
| Multiple new paths match one old document | Create a rename conflict; do not assign the old identity to any candidate |
| New local file has a `document_id` that already belongs to another path | Create an identity conflict; do not overwrite either path |
| Markdown missing, MySQL unchanged from base | Soft-delete MySQL, record a Markdown delete baseline, and emit no filesystem write |
| MySQL deleted, Markdown unchanged from base | Remove or trash the authorized Markdown file only after the manual-resolution gate, then record the deletion |
| One side deletes while the other changed content | Create a delete/edit conflict and modify neither source |
| Both sides deleted | Advance to a deletion baseline and record the tombstone |

Path matching must normalize separators and verify that the resolved target remains under the configured vault root before planning or applying an action.

## Atomic Apply and Recovery

Every applicable operation follows this order:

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

A failure before step 6 leaves the original file untouched. A failure after step 6 produces a recovery record rather than silently retrying a changed file. A stale plan whose Markdown hash changed after planning is rejected before replacement.

## Write Authorization

```text
This design does not authorize MCP writes outside inbox/.
Remote-to-Markdown apply is initially limited to an explicit CLI command in dry-run mode.
Any later path allowlist expansion requires a separate user-approved design and tests.
```

The A-stage MCP tools remain search, read, status, and append-to-inbox. A sync design does not by itself add an MCP mutation tool or change the current write boundary.

## Acceptance Scenarios

Every scenario asserts the returned action kind, final Markdown bytes, final MySQL body and `content_hash`, final baseline hash, number of `sync_changes` rows, number of unresolved `sync_conflicts` rows, and write-audit presence or absence.

| Scenario | Starting state | Required result |
| --- | --- | --- |
| `clean_local_update_indexes_mysql` | Only Markdown changed | MySQL receives the new content and baseline equals `local_hash` |
| `clean_remote_update_publishes_markdown` | Only MySQL changed | Approved Markdown target receives the MySQL content and baseline equals `remote_hash` |
| `both_sides_converge_without_write` | Both changed to identical content | No file write; baseline advances |
| `divergent_edits_create_conflict_without_write` | Both changed differently | One unresolved conflict; neither content changes |
| `rename_preserves_document_id` | One old path disappears and one new path matches `base_hash` | `document_id` and baseline survive the rename |
| `ambiguous_rename_creates_conflict` | Multiple new paths match | No identity assignment; unresolved rename conflict |
| `local_delete_soft_deletes_mysql` | Markdown deleted, MySQL unchanged | MySQL is soft-deleted; no file is written |
| `remote_delete_requires_manual_resolution_initially` | MySQL deleted, Markdown unchanged | No automatic deletion before manual resolution |
| `delete_edit_conflict_modifies_neither_source` | One side deletes, the other edits | Unresolved delete/edit conflict; both sources retain their content |
| `both_sides_delete_records_tombstone` | Both sides deleted | Deletion baseline and tombstone are recorded |
| `path_traversal_is_rejected_before_write` | Target escapes the vault root | Planning or apply is rejected before any write |
| `source_changed_after_plan_is_rejected` | Source hash differs from the plan | Plan is rejected before replacement |
| `mysql_commit_failure_preserves_markdown` | MySQL commit fails after replacement | Recovery journal records the interrupted operation; no silent retry |

```text
C-stage implementation may start only after all thirteen scenario rows have one unambiguous expected result and the user has reviewed the inbox-only write boundary.
```
