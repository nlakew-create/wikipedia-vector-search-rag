-- Minimal reproduction: on a table with a VECTOR INDEX, replacing a
-- foreign key in a single ALTER TABLE (DROP FOREIGN KEY + ADD CONSTRAINT)
-- fails with errno 152, and the table is left with no foreign key at all.
-- The same ALTER works on the same table without a vector index.
--
-- Pure SQL; run as root with --force (step 1 is expected to fail):
--   docker compose exec -T mariadb sh -c \
--     'mariadb -uroot -p"$MARIADB_ROOT_PASSWORD" -t --force' \
--     < sql/repro_alter_fk_vector_index.sql

SELECT VERSION();

CREATE DATABASE IF NOT EXISTS mdev_repro_fk;
USE mdev_repro_fk;

CREATE TABLE parent (id INT PRIMARY KEY) ENGINE=InnoDB;
INSERT INTO parent VALUES (1);

-- 1. With a vector index.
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

-- Expected: fk_new / RESTRICT (or, if the ALTER fails, fk_old unchanged).
SELECT '1. with vector index' AS test,
       IFNULL(GROUP_CONCAT(CONCAT(CONSTRAINT_NAME, ' ', DELETE_RULE)),
              '(no foreign key)') AS foreign_keys_after_alter
FROM information_schema.REFERENTIAL_CONSTRAINTS
WHERE CONSTRAINT_SCHEMA = 'mdev_repro_fk' AND TABLE_NAME = 'with_vector';

-- 2. Control: same table, no vector index.
CREATE TABLE without_vector (
    id INT PRIMARY KEY,
    parent_id INT NOT NULL,
    v VECTOR(2) NOT NULL,
    CONSTRAINT fk_old2 FOREIGN KEY (parent_id) REFERENCES parent(id)
        ON DELETE CASCADE
) ENGINE=InnoDB;
INSERT INTO without_vector VALUES (1, 1, VEC_FromText('[1,1]'));

ALTER TABLE without_vector
    DROP FOREIGN KEY fk_old2,
    ADD CONSTRAINT fk_new2 FOREIGN KEY (parent_id) REFERENCES parent(id)
        ON DELETE RESTRICT;

SELECT '2. control, no vector index' AS test,
       IFNULL(GROUP_CONCAT(CONCAT(CONSTRAINT_NAME, ' ', DELETE_RULE)),
              '(no foreign key)') AS foreign_keys_after_alter
FROM information_schema.REFERENTIAL_CONSTRAINTS
WHERE CONSTRAINT_SCHEMA = 'mdev_repro_fk' AND TABLE_NAME = 'without_vector';

DROP DATABASE mdev_repro_fk;
