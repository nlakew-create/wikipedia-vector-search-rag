-- Minimal reproduction: rows removed by ON DELETE CASCADE stay in the
-- VECTOR INDEX. Afterwards ORDER BY VEC_DISTANCE_... LIMIT k returns too
-- few rows, and the deleted primary key cannot be inserted again.
--
-- Pure SQL. Needs CREATE DATABASE, so run it as root. Use --force: step 2
-- is expected to fail on affected versions, and the script must go on.
--   docker compose exec -T mariadb sh -c \
--     'mariadb -uroot -p"$MARIADB_ROOT_PASSWORD" -t --force' \
--     < sql/repro_cascade_vector_index.sql
-- It works in its own database (mdev_repro) and drops it at the end.

SELECT VERSION();

CREATE DATABASE IF NOT EXISTS mdev_repro;
USE mdev_repro;

-- ---------------------------------------------------------------------
-- 1. Cascade delete: 4 child rows, 2 per parent; delete parent 1.
-- ---------------------------------------------------------------------
DROP TABLE IF EXISTS child, parent;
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

-- Expected: rows_left = index_search = exact_search = 2.
SELECT '1. after cascade delete' AS step,
       (SELECT COUNT(*) FROM child) AS rows_left,
       (SELECT COUNT(*) FROM (SELECT id FROM child
            ORDER BY VEC_DISTANCE_EUCLIDEAN(v, VEC_FromText('[0,0]'))
            LIMIT 10) t) AS index_search,
       (SELECT COUNT(*) FROM (SELECT id FROM child IGNORE INDEX (v)
            ORDER BY VEC_DISTANCE_EUCLIDEAN(v, VEC_FromText('[0,0]'))
            LIMIT 10) t) AS exact_search;

-- ---------------------------------------------------------------------
-- 2. Re-insert a deleted primary key. Expected: success.
-- ---------------------------------------------------------------------
INSERT INTO parent VALUES (1);
INSERT INTO child VALUES (1, 1, VEC_FromText('[1,1]'));
SELECT '2. re-insert id 1' AS step,
       (SELECT COUNT(*) FROM child WHERE id = 1) AS id_1_present;
DELETE FROM child WHERE id = 1;          -- direct delete (if it went in)
DELETE FROM parent WHERE id = 1;

-- ---------------------------------------------------------------------
-- 3. Do table rebuilds repair the index?
-- ---------------------------------------------------------------------
OPTIMIZE TABLE child;
SELECT '3a. after OPTIMIZE TABLE' AS step,
       (SELECT COUNT(*) FROM (SELECT id FROM child
            ORDER BY VEC_DISTANCE_EUCLIDEAN(v, VEC_FromText('[0,0]'))
            LIMIT 10) t) AS index_search;

ALTER TABLE child FORCE;
SELECT '3b. after ALTER TABLE ... FORCE' AS step,
       (SELECT COUNT(*) FROM (SELECT id FROM child
            ORDER BY VEC_DISTANCE_EUCLIDEAN(v, VEC_FromText('[0,0]'))
            LIMIT 10) t) AS index_search;

ALTER TABLE child DROP INDEX v;
ALTER TABLE child ADD VECTOR INDEX (v);
INSERT INTO parent VALUES (1);
INSERT INTO child VALUES (1, 1, VEC_FromText('[1,1]'));
SELECT '3c. after DROP + ADD VECTOR INDEX, re-insert id 1' AS step,
       (SELECT COUNT(*) FROM child) AS rows_now,
       (SELECT COUNT(*) FROM (SELECT id FROM child
            ORDER BY VEC_DISTANCE_EUCLIDEAN(v, VEC_FromText('[0,0]'))
            LIMIT 10) t) AS index_search;

-- ---------------------------------------------------------------------
-- 4. Control: the same rows deleted directly from the child table.
-- ---------------------------------------------------------------------
DROP TABLE child, parent;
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

DELETE FROM child WHERE parent_id = 1;  -- direct delete, same rows
INSERT INTO child VALUES (1, 1, VEC_FromText('[1,1]'));  -- re-insert id 1

-- Expected: rows_left 3, index_search 3, exact_search 3.
SELECT '4. control: direct delete, re-insert id 1' AS step,
       (SELECT COUNT(*) FROM child) AS rows_left,
       (SELECT COUNT(*) FROM (SELECT id FROM child
            ORDER BY VEC_DISTANCE_EUCLIDEAN(v, VEC_FromText('[0,0]'))
            LIMIT 10) t) AS index_search,
       (SELECT COUNT(*) FROM (SELECT id FROM child IGNORE INDEX (v)
            ORDER BY VEC_DISTANCE_EUCLIDEAN(v, VEC_FromText('[0,0]'))
            LIMIT 10) t) AS exact_search;

DROP DATABASE mdev_repro;
