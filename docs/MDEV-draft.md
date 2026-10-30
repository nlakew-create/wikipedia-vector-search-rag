# MariaDB Jira drafts (not submitted)

We wrote these two drafts for jira.mariadb.org from what we found while building
this project. We have not submitted anything yet.

Before drafting, we searched Jira (2026-10-30) for existing reports:

- The cascade problem is already reported and Confirmed:
  [MDEV-41227](https://jira.mariadb.org/browse/MDEV-41227) "MHNSW: rows become
  unreachable through a cosine vector index after ON DELETE CASCADE" (affects 11.8,
  12.3, 13.1; fix versions set; not fixed yet). Related:
  [MDEV-41342](https://jira.mariadb.org/browse/MDEV-41342) (fewer rows after repeated
  DELETE/INSERT cycles, no foreign keys). So part A is a comment for MDEV-41227, not
  a new ticket. Our reproduction adds information the ticket does not have.
- We found no report for the foreign key `ALTER` problem. The closest is
  [MDEV-35241](https://jira.mariadb.org/browse/MDEV-35241) "DROP TABLE on table with
  vector key not atomic", which is about a different statement. So part B is a new
  ticket.

---

## Part A: comment for MDEV-41227

**Additional findings: reproduces deterministically with 4 rows, Euclidean distance
and default M; a deleted primary key cannot be inserted again; also on 13.0.2.**

We hit this in a RAG project (chunks table with `VECTOR INDEX ... DISTANCE=cosine M=8`,
`FOREIGN KEY ... ON DELETE CASCADE` to an articles table). After removing 4 articles,
6 of 102 unfiltered `ORDER BY VEC_DISTANCE_COSINE(...) LIMIT 10` queries returned 0 to 5
rows. In a copy of the data, a cascade delete of 20 parents made 77 of 102 queries come
back short; deleting the same child rows directly made 0 of 102 come back short.

What this adds to the ticket:

1. It is not specific to cosine. The script below uses the default index (Euclidean,
   default M = 6) and `VEC_DISTANCE_EUCLIDEAN`. The table in the description has
   Euclidean / default index with CASCADE at 10 of 10; with this data it fails.
2. It is deterministic and tiny: 4 child rows, 2 per parent, delete 1 parent:
   10 of 10 runs on 11.8.9 returned 0 of 2 rows through the index (and one run each
   on 12.3.3 and 13.0.2 gave the same result).
3. A deleted primary key cannot be inserted again. After the cascade,
   `INSERT INTO child VALUES (1, ...)` fails with
   `ERROR 1062 (23000): Duplicate entry '1' for key 'PRIMARY'`, although row 1 is gone
   from the table (`COUNT(*) WHERE id = 1` = 0). The stale entry seems to stay in the
   index's hidden table. So this also breaks writes, not only search results.
4. `ALTER TABLE ... FORCE` does not repair it either, just like `OPTIMIZE TABLE`.
   `DROP INDEX` + `ADD VECTOR INDEX` does.
5. We reproduced it on 11.8.9, 12.3.3 and 13.0.2 (official Docker images).

### Environment

- `11.8.9-MariaDB-ubu2404` (`mariadb:11.8.9@sha256:6a4b3c20cffe…`),
  `12.3.3-MariaDB-ubu2404` (`mariadb:12.3.3`), `13.0.2-MariaDB-ubu2604`
  (`mariadb:13.0.2`); official Docker images, default configuration.
- `mhnsw_default_m = 6`, `mhnsw_ef_search = 20`, `mhnsw_max_cache_size = 16777216`,
  `mhnsw_default_distance = euclidean`.
- Host: Apple M4 (arm64), macOS, Docker Desktop (Docker 29.7.2). InnoDB, autocommit,
  single session.

### How to repeat

```sql
CREATE DATABASE IF NOT EXISTS mdev_repro;
USE mdev_repro;
CREATE TABLE parent (id INT PRIMARY KEY) ENGINE=InnoDB;
CREATE TABLE child (
    id INT PRIMARY KEY,
    parent_id INT NOT NULL,
    v VECTOR(2) NOT NULL,
    VECTOR INDEX (v),
    FOREIGN KEY (parent_id) REFERENCES parent(id) ON DELETE CASCADE
) ENGINE=InnoDB;
INSERT INTO parent VALUES (1), (2);
INSERT INTO child VALUES
    (1, 1, VEC_FromText('[1,1]')),
    (2, 2, VEC_FromText('[2,1]')),
    (3, 1, VEC_FromText('[3,1]')),
    (4, 2, VEC_FromText('[4,1]'));

DELETE FROM parent WHERE id = 1;        -- cascades to child rows 1 and 3

SELECT (SELECT COUNT(*) FROM child) AS rows_left,
       (SELECT COUNT(*) FROM (SELECT id FROM child
            ORDER BY VEC_DISTANCE_EUCLIDEAN(v, VEC_FromText('[0,0]'))
            LIMIT 10) t) AS index_search,
       (SELECT COUNT(*) FROM (SELECT id FROM child IGNORE INDEX (v)
            ORDER BY VEC_DISTANCE_EUCLIDEAN(v, VEC_FromText('[0,0]'))
            LIMIT 10) t) AS exact_search;

INSERT INTO parent VALUES (1);
INSERT INTO child VALUES (1, 1, VEC_FromText('[1,1]'));  -- re-insert deleted id

OPTIMIZE TABLE child;    -- then re-run the SELECT above
ALTER TABLE child FORCE; -- then re-run the SELECT above
```

The full script, with the repair steps and a control that deletes the same rows
directly from `child`, is
[`sql/repro_cascade_vector_index.sql`](../sql/repro_cascade_vector_index.sql); run it
with `mariadb --force` (the re-insert is expected to fail). Outputs per version are in
[`results/repro/`](../results/repro/).

### Expected

`rows_left = index_search = exact_search = 2`; the re-insert of id 1 succeeds.

### Actual (same on 11.8.9, 12.3.3, 13.0.2)

```
rows_left  index_search  exact_search
        2             0             2
ERROR 1062 (23000): Duplicate entry '1' for key 'PRIMARY'
after OPTIMIZE TABLE:          index_search = 0
after ALTER TABLE ... FORCE:   index_search = 0
after DROP INDEX + ADD VECTOR INDEX: correct (and the re-insert works)
control, direct DELETE FROM child WHERE parent_id = 1: correct
```

### Workaround we use

`ON DELETE RESTRICT` on the child table's foreign key, and delete child rows directly
before deleting the parent. To repair an affected index: `DROP INDEX` and
`ADD VECTOR INDEX` again, repeating the original `M` and `DISTANCE` options.

---

## Part B: new ticket

**Title:** ALTER TABLE ... DROP FOREIGN KEY, ADD CONSTRAINT ... FOREIGN KEY fails with
errno 152 on a table with a VECTOR INDEX and leaves the table without a foreign key

**Component:** Vector search / Storage Engine - InnoDB / Data Definition - Alter Table

**Affects versions:** 11.8.9, 12.3.3, 13.0.2 (all tested; same result)

**Relates to:** MDEV-35241 (another DDL on a table with a vector key that is not atomic)

### Description

Replacing a foreign key in one `ALTER TABLE` statement (drop the old constraint, add a
new one, for example to change `ON DELETE CASCADE` to `ON DELETE RESTRICT`) fails when
the table has a `VECTOR INDEX`:

```
ERROR 1025 (HY000): Error on rename of './db/with_vector' to './db/#sql-backup-1-6'
(errno: 152 "Cannot delete a parent row")
```

The statement is not atomic. After the error, the table has no foreign key at all:
the old constraint is gone and the new one was not added. Nothing tells the user that
referential integrity on the table is now off. The same `ALTER` on the same table without a
vector index works.

We ran into it while migrating a table away from `ON DELETE CASCADE` because of
MDEV-41227. While the foreign key was missing, a parent delete no longer touched the
child table, which left orphan child rows.

### Environment

Same as part A: official Docker images `mariadb:11.8.9`
(`@sha256:6a4b3c20cffe…`), `mariadb:12.3.3`, `mariadb:13.0.2`, default configuration,
arm64 (Apple M4) under Docker Desktop.

### How to repeat

```sql
CREATE DATABASE IF NOT EXISTS mdev_repro_fk;
USE mdev_repro_fk;
CREATE TABLE parent (id INT PRIMARY KEY) ENGINE=InnoDB;
INSERT INTO parent VALUES (1);

CREATE TABLE with_vector (
    id INT PRIMARY KEY,
    parent_id INT NOT NULL,
    v VECTOR(2) NOT NULL,
    VECTOR INDEX (v),
    CONSTRAINT fk_old FOREIGN KEY (parent_id) REFERENCES parent(id)
        ON DELETE CASCADE
) ENGINE=InnoDB;
INSERT INTO with_vector VALUES (1, 1, VEC_FromText('[1,1]'));

ALTER TABLE with_vector
    DROP FOREIGN KEY fk_old,
    ADD CONSTRAINT fk_new FOREIGN KEY (parent_id) REFERENCES parent(id)
        ON DELETE RESTRICT;

SELECT CONSTRAINT_NAME, DELETE_RULE
FROM information_schema.REFERENTIAL_CONSTRAINTS
WHERE CONSTRAINT_SCHEMA = 'mdev_repro_fk' AND TABLE_NAME = 'with_vector';
```

The full script, with a control table without the vector index, is
[`sql/repro_alter_fk_vector_index.sql`](../sql/repro_alter_fk_vector_index.sql).

### Expected

The `ALTER` succeeds and `fk_new RESTRICT` is listed. If it cannot succeed, it fails
atomically and `fk_old CASCADE` is still listed.

### Actual (same on 11.8.9, 12.3.3, 13.0.2)

```
ERROR 1025 (HY000): Error on rename of './mdev_repro_fk/with_vector' to
'./mdev_repro_fk/#sql-backup-1-6' (errno: 152 "Cannot delete a parent row")
-- REFERENTIAL_CONSTRAINTS: no rows (the table has no foreign key)
```

Control table without `VECTOR INDEX`, same `ALTER`: succeeds, `fk_new2 RESTRICT`.

### Workaround

Two statements: `ALTER TABLE t DROP FOREIGN KEY fk_old;` then
`ALTER TABLE t ADD CONSTRAINT fk_new FOREIGN KEY ...;`. Both succeed on a table with a
vector index (adding a foreign key on its own also works).
