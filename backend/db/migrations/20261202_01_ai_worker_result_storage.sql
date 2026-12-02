-- 20261202_01: AI worker result storage (MariaDB 10.11).
-- Select the target database with the client --database option. No automatic execution.
-- Back up, stop writers and validate a restored database before running this file.
-- Do not use the client's --force option: preflight errors must stop execution.
-- Reentrant: ADD COLUMN IF NOT EXISTS and the same MODIFY definitions resume partial DDL.
-- ALTER TABLE implicitly commits; this is not a transactional migration.
-- Existing columns have no comments/custom defaults/UNSIGNED attributes in the baseline.
-- Fail before DDL if those attributes or an existing new column differ; never erase drift.

SET SESSION lock_wait_timeout = 15;
DELIMITER //
BEGIN NOT ATOMIC
    DECLARE finished BOOLEAN DEFAULT FALSE;
    DECLARE t VARCHAR(64);
    DECLARE c VARCHAR(64);
    DECLARE old_t VARCHAR(64);
    DECLARE target_t VARCHAR(64);
    DECLARE target_n VARCHAR(3);
    DECLARE target_co VARCHAR(64);
    DECLARE actual_t VARCHAR(64);
    DECLARE actual_n VARCHAR(3);
    DECLARE actual_co VARCHAR(64);
    DECLARE actual_d LONGTEXT;
    DECLARE actual_comment TEXT;
    DECLARE actual_extra VARCHAR(255);
    DECLARE present INT;
    DECLARE additions INT DEFAULT 0;
    DECLARE definitions CURSOR FOR
        SELECT 'CHECK_REQUEST' AS table_name, 'EMERGENCY_RESULT' AS column_name, NULL AS old_type, 'longtext' AS target_type, 'YES' AS target_nullable, 'utf8mb4_bin' AS target_collation
        UNION ALL SELECT 'CHECK_REQUEST', 'RULE_HIT', NULL, 'tinyint(1)', 'YES', NULL
        UNION ALL SELECT 'CHECK_REQUEST', 'SCOPE', NULL, 'varchar(3)', 'YES', 'utf8mb4_unicode_ci'
        UNION ALL SELECT 'CHECK_REQUEST', 'CARE_ADVICE', NULL, 'tinyint(1)', 'YES', NULL
        UNION ALL SELECT 'CHECK_REQUEST', 'COMBINED_FLAG', NULL, 'tinyint(1)', 'YES', NULL
        UNION ALL SELECT 'CHECK_REQUEST', 'RISK_THRESHOLDS', NULL, 'longtext', 'YES', 'utf8mb4_bin'
        UNION ALL SELECT 'CHECK_REQUEST', 'TRUNCATED', NULL, 'tinyint(1)', 'YES', NULL
        UNION ALL SELECT 'CHECK_TASK', 'RESULT_META', NULL, 'longtext', 'YES', 'utf8mb4_bin'
        UNION ALL SELECT 'CHECK_SENTENCE', 'RISK_PROBS', NULL, 'longtext', 'YES', 'utf8mb4_bin'
        UNION ALL SELECT 'CHECK_SENTENCE', 'FLAGGED', NULL, 'tinyint(1)', 'YES', NULL
        UNION ALL SELECT 'CHECK_SENTENCE', 'CARE_ADVICE', NULL, 'tinyint(1)', 'YES', NULL
        UNION ALL SELECT 'CHECK_SENTENCE', 'M2_RISK_TYPE', 'varchar(20)', 'varchar(20)', 'YES', 'utf8mb4_unicode_ci'
        UNION ALL SELECT 'CHECK_SENTENCE', 'M2_SCORE', 'decimal(5,4)', 'decimal(5,4)', 'YES', NULL
        UNION ALL SELECT 'CHECK_SENTENCE', 'IS_CLAIM', 'char(1)', 'char(1)', 'YES', 'utf8mb4_unicode_ci'
        UNION ALL SELECT 'CHECK_EVIDENCE', 'SIMILARITY', 'decimal(5,4)', 'decimal(12,4)', 'NO', NULL
        UNION ALL SELECT 'CHECK_EVIDENCE', 'VERDICT', 'varchar(12)', 'varchar(12)', 'YES', 'utf8mb4_unicode_ci';
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET finished = TRUE;

    IF DATABASE() IS NULL OR DATABASE() IN ('mysql', 'information_schema', 'performance_schema', 'sys')
       OR @@SESSION.foreign_key_checks <> 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Select an application database; foreign_key_checks must be ON';
    END IF;
    IF (SELECT COUNT(*) FROM information_schema.TABLES
        WHERE TABLE_SCHEMA=DATABASE() AND TABLE_TYPE='BASE TABLE') <> 24
       OR (SELECT COUNT(*) FROM information_schema.REFERENTIAL_CONSTRAINTS
           WHERE CONSTRAINT_SCHEMA=DATABASE()) <> 40 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Expected GuardRail baseline: 24 tables and 40 foreign keys';
    END IF;

    OPEN definitions;
    inspect_columns: LOOP
        FETCH definitions INTO t, c, old_t, target_t, target_n, target_co;
        IF finished THEN LEAVE inspect_columns; END IF;
        SELECT COUNT(*) INTO present FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=t AND COLUMN_NAME=c;
        IF present = 0 THEN
            IF old_t IS NOT NULL THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'A required legacy column is missing; inspect schema before retry';
            END IF;
        ELSE
            SELECT COLUMN_TYPE, IS_NULLABLE, COLLATION_NAME, COLUMN_DEFAULT, COLUMN_COMMENT, EXTRA
                INTO actual_t, actual_n, actual_co, actual_d, actual_comment, actual_extra
                FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=t AND COLUMN_NAME=c;
            IF (actual_t <> target_t AND (old_t IS NULL OR actual_t <> old_t))
               OR NOT (actual_co <=> target_co)
               OR (actual_d IS NOT NULL AND actual_d <> 'NULL')
               OR actual_comment <> '' OR actual_extra <> ''
               OR (old_t IS NULL AND actual_n <> target_n)
               OR (target_n = 'NO' AND actual_n <> 'NO') THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Unexpected column attributes; inspect SHOW CREATE TABLE before retry';
            END IF;
            IF old_t IS NULL THEN
                SET additions = additions + 1;
                IF target_t = 'longtext' AND NOT EXISTS (
                    SELECT 1 FROM information_schema.CHECK_CONSTRAINTS
                    WHERE CONSTRAINT_SCHEMA=DATABASE() AND TABLE_NAME=t
                      AND CHECK_CLAUSE=CONCAT('json_valid(`', c, '`)')
                ) THEN
                    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Existing JSON column lacks JSON_VALID constraint';
                END IF;
            END IF;
        END IF;
    END LOOP;
    CLOSE definitions;
    IF (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE()) - additions <> 238 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Unexpected columns outside this migration; inspect schema before retry';
    END IF;
END//
DELIMITER ;

ALTER TABLE `CHECK_REQUEST`
    ADD COLUMN IF NOT EXISTS `EMERGENCY_RESULT` JSON NULL,
    ADD COLUMN IF NOT EXISTS `RULE_HIT` TINYINT(1) NULL,
    ADD COLUMN IF NOT EXISTS `SCOPE` VARCHAR(3) NULL,
    ADD COLUMN IF NOT EXISTS `CARE_ADVICE` TINYINT(1) NULL,
    ADD COLUMN IF NOT EXISTS `COMBINED_FLAG` TINYINT(1) NULL,
    ADD COLUMN IF NOT EXISTS `RISK_THRESHOLDS` JSON NULL,
    ADD COLUMN IF NOT EXISTS `TRUNCATED` TINYINT(1) NULL;

ALTER TABLE `CHECK_TASK`
    ADD COLUMN IF NOT EXISTS `RESULT_META` JSON NULL;

ALTER TABLE `CHECK_SENTENCE`
    MODIFY COLUMN `M2_RISK_TYPE` VARCHAR(20) NULL,
    MODIFY COLUMN `M2_SCORE` DECIMAL(5,4) NULL,
    MODIFY COLUMN `IS_CLAIM` CHAR(1) NULL,
    ADD COLUMN IF NOT EXISTS `RISK_PROBS` JSON NULL,
    ADD COLUMN IF NOT EXISTS `FLAGGED` TINYINT(1) NULL,
    ADD COLUMN IF NOT EXISTS `CARE_ADVICE` TINYINT(1) NULL;

ALTER TABLE `CHECK_EVIDENCE`
    MODIFY COLUMN `SIMILARITY` DECIMAL(12,4) NOT NULL,
    MODIFY COLUMN `VERDICT` VARCHAR(12) NULL;

