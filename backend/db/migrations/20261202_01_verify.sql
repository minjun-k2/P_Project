-- Read-only progress check for 20261202_01. Run with the target --database.
-- All 16 rows must be APPLIED and the counts must be 24 / 249 / 40.
-- PENDING can be resumed with the version SQL. UNEXPECTED must be investigated.
SELECT DATABASE() AS target_database,
       (SELECT COUNT(*) FROM information_schema.TABLES
        WHERE TABLE_SCHEMA=DATABASE() AND TABLE_TYPE='BASE TABLE') AS tables_count,
       (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE()) AS columns_count,
       (SELECT COUNT(*) FROM information_schema.REFERENTIAL_CONSTRAINTS
        WHERE CONSTRAINT_SCHEMA=DATABASE()) AS foreign_keys_count,
       @@SESSION.foreign_key_checks AS foreign_key_checks;

SELECT e.table_name, e.column_name, e.target_type, c.COLUMN_TYPE AS actual_type,
       c.IS_NULLABLE AS nullable,
       CASE
           WHEN c.COLUMN_NAME IS NULL THEN IF(e.old_type IS NULL, 'PENDING', 'UNEXPECTED')
           WHEN NOT (c.COLLATION_NAME <=> e.target_collation)
                OR (c.COLUMN_DEFAULT IS NOT NULL AND c.COLUMN_DEFAULT <> 'NULL')
                OR c.COLUMN_COMMENT <> '' OR c.EXTRA <> '' THEN 'UNEXPECTED'
           WHEN c.COLUMN_TYPE=e.target_type AND c.IS_NULLABLE=e.target_nullable
                AND (e.target_type <> 'longtext' OR EXISTS (
                    SELECT 1 FROM information_schema.CHECK_CONSTRAINTS k
                    WHERE k.CONSTRAINT_SCHEMA=DATABASE() AND k.TABLE_NAME=e.table_name
                      AND k.CHECK_CLAUSE=CONCAT('json_valid(`', e.column_name, '`)')
                )) THEN 'APPLIED'
           WHEN e.old_type IS NOT NULL AND c.COLUMN_TYPE=e.old_type
                AND c.IS_NULLABLE='NO' THEN 'PENDING'
           ELSE 'UNEXPECTED'
       END AS migration_state
FROM (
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
        UNION ALL SELECT 'CHECK_EVIDENCE', 'VERDICT', 'varchar(12)', 'varchar(12)', 'YES', 'utf8mb4_unicode_ci'
) e
LEFT JOIN information_schema.COLUMNS c
    ON c.TABLE_SCHEMA=DATABASE() AND c.TABLE_NAME=e.table_name AND c.COLUMN_NAME=e.column_name
ORDER BY e.table_name, e.column_name;

