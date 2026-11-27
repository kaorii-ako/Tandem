-- Tandem schema v1. Timestamps: UTC ISO-8601 text. IDs: time-sortable hex text.

CREATE TABLE tasks (
  id            TEXT PRIMARY KEY,
  title         TEXT NOT NULL,
  spec          TEXT NOT NULL,                 -- trusted instruction (user / config / accepted proposal)
  inputs        TEXT NOT NULL DEFAULT '[]',    -- JSON list of untrusted data (webhook payloads, changed paths)
  source        TEXT NOT NULL,                 -- cli | ui | cron | file_event | webhook | proposal | team
  scope_dir     TEXT,
  tags          TEXT NOT NULL DEFAULT '[]',
  verify        TEXT,                          -- shell command that must exit 0 for success
  output_schema TEXT,                          -- JSON schema the final answer must satisfy
  pin_local     INTEGER NOT NULL DEFAULT 0,
  max_level     TEXT NOT NULL DEFAULT 'L2' CHECK (max_level IN ('L0','L1','L2')),
  status        TEXT NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued','running','waiting_approval','held_for_claude',
                                  'done','failed','cancelled')),
  result        TEXT,
  parent_id     TEXT REFERENCES tasks(id),
  budget_usd    REAL,
  max_steps     INTEGER,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);
CREATE INDEX tasks_status ON tasks(status, created_at);
CREATE TRIGGER tasks_pin_sticky BEFORE UPDATE OF pin_local ON tasks
  WHEN OLD.pin_local = 1 AND NEW.pin_local = 0
  BEGIN SELECT RAISE(ABORT, 'pin_local is sticky'); END;

CREATE TABLE runs (
  id            TEXT PRIMARY KEY,
  task_id       TEXT NOT NULL REFERENCES tasks(id),
  attempt       INTEGER NOT NULL,              -- ladder rung: 1 local, 2 local-strict, 3 claude
  provider      TEXT NOT NULL,                 -- local | claude
  model         TEXT NOT NULL,
  role          TEXT NOT NULL DEFAULT 'worker' CHECK (role IN ('worker','planner','reviewer')),
  route_reason  TEXT NOT NULL,
  status        TEXT NOT NULL DEFAULT 'running'
                CHECK (status IN ('running','succeeded','failed','killed','stuck')),
  fail_signal   TEXT,
  fail_detail   TEXT,
  tainted       INTEGER NOT NULL DEFAULT 0,    -- read untrusted content during this run
  steps         INTEGER NOT NULL DEFAULT 0,
  cost_usd      REAL NOT NULL DEFAULT 0,
  sandbox_ref   TEXT,
  diff          TEXT,
  started_at    TEXT NOT NULL,
  ended_at      TEXT
);
CREATE INDEX runs_task ON runs(task_id);

CREATE TABLE messages (
  id            INTEGER PRIMARY KEY,
  run_id        TEXT NOT NULL REFERENCES runs(id),
  seq           INTEGER NOT NULL,
  role          TEXT NOT NULL CHECK (role IN ('system','user','assistant','tool')),
  content       TEXT NOT NULL,
  trusted       INTEGER NOT NULL,
  tokens_in     INTEGER,
  tokens_out    INTEGER,
  cost_usd      REAL NOT NULL DEFAULT 0,
  created_at    TEXT NOT NULL,
  UNIQUE (run_id, seq)
);
CREATE INDEX messages_day ON messages(created_at);

CREATE TABLE memories (
  id            TEXT PRIMARY KEY,
  kind          TEXT NOT NULL CHECK (kind IN ('episodic','semantic','procedural')),
  content       TEXT NOT NULL,
  source_type   TEXT NOT NULL,
  source_ref    TEXT NOT NULL CHECK (source_ref <> ''),   -- provenance is mandatory
  derived_from  TEXT NOT NULL DEFAULT '[]',
  untrusted     INTEGER NOT NULL,
  private       INTEGER NOT NULL DEFAULT 0,
  strength      REAL NOT NULL DEFAULT 1.0,
  superseded_by TEXT REFERENCES memories(id),
  created_at    TEXT NOT NULL,
  last_used_at  TEXT
);
CREATE VIRTUAL TABLE memories_fts USING fts5(content, content='memories', content_rowid='rowid');
CREATE TRIGGER memories_ai AFTER INSERT ON memories BEGIN
  INSERT INTO memories_fts(rowid, content) VALUES (new.rowid, new.content);
END;
CREATE TRIGGER memories_ad AFTER DELETE ON memories BEGIN
  INSERT INTO memories_fts(memories_fts, rowid, content) VALUES ('delete', old.rowid, old.content);
END;
CREATE TRIGGER memories_au AFTER UPDATE OF content ON memories BEGIN
  INSERT INTO memories_fts(memories_fts, rowid, content) VALUES ('delete', old.rowid, old.content);
  INSERT INTO memories_fts(rowid, content) VALUES (new.rowid, new.content);
END;
CREATE TRIGGER memories_no_untrusted_procedural BEFORE INSERT ON memories
  WHEN NEW.kind = 'procedural' AND NEW.untrusted = 1
  BEGIN SELECT RAISE(ABORT, 'untrusted content cannot become procedural memory'); END;
CREATE TRIGGER memories_flags_sticky BEFORE UPDATE OF untrusted, private, kind ON memories
  WHEN (OLD.untrusted = 1 AND NEW.untrusted = 0) OR (OLD.private = 1 AND NEW.private = 0)
       OR (NEW.kind = 'procedural' AND NEW.untrusted = 1)
  BEGIN SELECT RAISE(ABORT, 'memory trust flags are sticky'); END;

CREATE TABLE approvals (
  id            TEXT PRIMARY KEY,
  run_id        TEXT NOT NULL REFERENCES runs(id),
  tool          TEXT NOT NULL,
  args          TEXT NOT NULL,
  risk_tier     TEXT NOT NULL,
  rationale     TEXT,
  tainted       INTEGER NOT NULL DEFAULT 0,    -- requested after the run read untrusted content
  status        TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','approved','rejected','expired')),
  decided_by    TEXT CHECK (decided_by IS NULL OR decided_by LIKE 'human:%' OR decided_by = 'system:timeout'),
  note          TEXT,
  created_at    TEXT NOT NULL,
  decided_at    TEXT
);

CREATE TABLE proposals (
  id            TEXT PRIMARY KEY,
  title         TEXT NOT NULL,
  spec          TEXT NOT NULL,
  why           TEXT NOT NULL,
  scope_dir     TEXT,
  trigger       TEXT NOT NULL,
  max_level     TEXT NOT NULL CHECK (max_level IN ('L0','L1')),
  status        TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','accepted','rejected','expired')),
  feedback      TEXT,
  task_id       TEXT REFERENCES tasks(id),
  created_at    TEXT NOT NULL,
  decided_at    TEXT
);

CREATE TABLE audit_log (
  id            INTEGER PRIMARY KEY,
  ts            TEXT NOT NULL,
  actor         TEXT NOT NULL,
  event         TEXT NOT NULL,
  task_id       TEXT,
  run_id        TEXT,
  data          TEXT NOT NULL,
  prev_hash     TEXT NOT NULL,
  hash          TEXT NOT NULL
);
CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_log
  BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit_log
  BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;

CREATE TABLE system_profile (
  id            INTEGER PRIMARY KEY CHECK (id = 1),
  detected      TEXT NOT NULL DEFAULT '{}',
  probes        TEXT NOT NULL DEFAULT '{}',
  updated_at    TEXT NOT NULL
);
