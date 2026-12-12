CREATE DATABASE IF NOT EXISTS p5;
CREATE TABLE IF NOT EXISTS p5.accounts (
  id BIGINT PRIMARY KEY,
  balance BIGINT NOT NULL,
  version BIGINT NOT NULL DEFAULT 0
) ENGINE=InnoDB;
-- Durable rollback tombstones prevent late PREPARE from resurrecting an aborted XID.
CREATE TABLE IF NOT EXISTS p5.aborts (
  xid VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY
) ENGINE=InnoDB;
-- Transactional outcome evidence: one metadata INSERT per XA branch.
-- It is explicitly excluded from the eight *data* statements.
CREATE TABLE IF NOT EXISTS p5.receipts (
  xid VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
  data_sql INT NOT NULL
) ENGINE=InnoDB;
