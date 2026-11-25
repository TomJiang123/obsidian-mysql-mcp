CREATE TABLE IF NOT EXISTS documents (
  document_id CHAR(64) PRIMARY KEY,
  source_type VARCHAR(32) NOT NULL DEFAULT 'obsidian',
  source_uri VARCHAR(700) NOT NULL,
  title VARCHAR(512) NOT NULL,
  body MEDIUMTEXT NOT NULL,
  content_hash CHAR(64) NOT NULL,
  revision BIGINT UNSIGNED NOT NULL DEFAULT 1,
  writer_owner VARCHAR(32) NOT NULL DEFAULT 'obsidian',
  size_bytes BIGINT UNSIGNED NOT NULL,
  modified_ns BIGINT NOT NULL,
  created_at DATETIME(6) NOT NULL,
  updated_at DATETIME(6) NOT NULL,
  deleted_at DATETIME(6) NULL,
  UNIQUE KEY uq_documents_source_uri (source_type, source_uri(631)),
  KEY idx_documents_updated (updated_at),
  FULLTEXT KEY ft_documents_body (title, body)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS app_meta (
  meta_key VARCHAR(128) PRIMARY KEY,
  meta_value TEXT NOT NULL,
  updated_at DATETIME(6) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sync_changes (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  document_id CHAR(64) NOT NULL,
  change_type VARCHAR(16) NOT NULL,
  old_path VARCHAR(1024) NULL,
  new_path VARCHAR(1024) NULL,
  content_hash CHAR(64) NOT NULL,
  created_at DATETIME(6) NOT NULL,
  applied_at DATETIME(6) NULL,
  KEY idx_sync_changes_document (document_id, id),
  KEY idx_sync_changes_unapplied (applied_at, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS write_audit (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  document_id CHAR(64) NOT NULL,
  target_path VARCHAR(1024) NOT NULL,
  writer_owner VARCHAR(64) NOT NULL,
  content_hash CHAR(64) NOT NULL,
  created_at DATETIME(6) NOT NULL,
  KEY idx_write_audit_document (document_id, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sync_baselines (
  document_id CHAR(64) PRIMARY KEY,
  base_hash CHAR(64) NOT NULL,
  base_path VARCHAR(700) NOT NULL,
  updated_at DATETIME(6) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sync_conflicts (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  document_id CHAR(64) NOT NULL,
  kind VARCHAR(32) NOT NULL,
  local_hash CHAR(64) NULL,
  remote_hash CHAR(64) NULL,
  base_hash CHAR(64) NOT NULL,
  created_at DATETIME(6) NOT NULL,
  resolved_at DATETIME(6) NULL,
  KEY idx_sync_conflicts_unresolved (resolved_at, document_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sync_apply_journal (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  conflict_id BIGINT UNSIGNED NULL,
  target_path VARCHAR(700) NOT NULL,
  expected_before_hash CHAR(64) NOT NULL,
  replacement_hash CHAR(64) NOT NULL,
  status VARCHAR(32) NOT NULL,
  created_at DATETIME(6) NOT NULL,
  completed_at DATETIME(6) NULL,
  KEY idx_sync_apply_journal_open (status, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
