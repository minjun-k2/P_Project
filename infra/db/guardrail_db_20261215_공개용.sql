-- 공개용 DB 덤프 (2026-12-15, 운영 서버 guardrail)
-- 표 24개 구조 전체 + 데이터. 단, 아래 두 표는 데이터를 뺐다(구조는 있음).
--   EVIDENCE_DOC: 근거 문단 128,548건 = AI Hub 데이터 원문 → 재배포 금지라 뺌
--   USERS: 관리자 계정(비밀번호 해시) → 보안상 뺌
-- 전체 덤프는 GitHub에 올리지 않고 따로 제출한다.
/*M!999999\- enable the sandbox mode */ 
-- MariaDB dump 10.19  Distrib 10.11.20-MariaDB, for debian-linux-gnu (x86_64)
--
-- Host: localhost    Database: guardrail
-- ------------------------------------------------------
-- Server version	10.11.20-MariaDB-ubu2204

/*!40101 SET @OLD_CHARACTER_SET_CLIENT=@@CHARACTER_SET_CLIENT */;
/*!40101 SET @OLD_CHARACTER_SET_RESULTS=@@CHARACTER_SET_RESULTS */;
/*!40101 SET @OLD_COLLATION_CONNECTION=@@COLLATION_CONNECTION */;
/*!40101 SET NAMES utf8mb4 */;
/*!40103 SET @OLD_TIME_ZONE=@@TIME_ZONE */;
/*!40103 SET TIME_ZONE='+00:00' */;
/*!40014 SET @OLD_UNIQUE_CHECKS=@@UNIQUE_CHECKS, UNIQUE_CHECKS=0 */;
/*!40014 SET @OLD_FOREIGN_KEY_CHECKS=@@FOREIGN_KEY_CHECKS, FOREIGN_KEY_CHECKS=0 */;
/*!40101 SET @OLD_SQL_MODE=@@SQL_MODE, SQL_MODE='NO_AUTO_VALUE_ON_ZERO' */;
/*!40111 SET @OLD_SQL_NOTES=@@SQL_NOTES, SQL_NOTES=0 */;

--
-- Current Database: `guardrail`
--

CREATE DATABASE /*!32312 IF NOT EXISTS*/ `guardrail` /*!40100 DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci */;

USE `guardrail`;

--
-- Table structure for table `API_KEY`
--

DROP TABLE IF EXISTS `API_KEY`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `API_KEY` (
  `KEY_ID` bigint(20) NOT NULL AUTO_INCREMENT,
  `COMPANY_ID` bigint(20) NOT NULL,
  `KEY_NAME` varchar(50) DEFAULT NULL,
  `KEY_PREFIX` varchar(12) NOT NULL,
  `KEY_HASH` char(64) NOT NULL,
  `DAILY_LIMIT` int(11) NOT NULL,
  `STATUS` varchar(10) NOT NULL,
  `ISSUED_AT` datetime DEFAULT NULL,
  `EXPIRES_AT` datetime DEFAULT NULL,
  `LAST_USED_AT` datetime DEFAULT NULL,
  PRIMARY KEY (`KEY_ID`),
  KEY `fk_api_key_company` (`COMPANY_ID`),
  CONSTRAINT `fk_api_key_company` FOREIGN KEY (`COMPANY_ID`) REFERENCES `COMPANY` (`COMPANY_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `API_KEY`
--

LOCK TABLES `API_KEY` WRITE;
/*!40000 ALTER TABLE `API_KEY` DISABLE KEYS */;
/*!40000 ALTER TABLE `API_KEY` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `CHECK_EVIDENCE`
--

DROP TABLE IF EXISTS `CHECK_EVIDENCE`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `CHECK_EVIDENCE` (
  `CHECK_ID` varchar(20) NOT NULL,
  `SENTENCE_INDEX` smallint(6) NOT NULL,
  `RANK_NO` tinyint(4) NOT NULL,
  `EVIDENCE_ID` varchar(12) NOT NULL,
  `SIMILARITY` decimal(12,4) NOT NULL,
  `VERDICT` varchar(12) DEFAULT NULL,
  PRIMARY KEY (`CHECK_ID`,`SENTENCE_INDEX`,`RANK_NO`),
  KEY `fk_check_evidence_doc` (`EVIDENCE_ID`),
  CONSTRAINT `fk_check_evidence_doc` FOREIGN KEY (`EVIDENCE_ID`) REFERENCES `EVIDENCE_DOC` (`EVIDENCE_ID`),
  CONSTRAINT `fk_check_evidence_sentence` FOREIGN KEY (`CHECK_ID`, `SENTENCE_INDEX`) REFERENCES `CHECK_SENTENCE` (`CHECK_ID`, `SENTENCE_INDEX`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `CHECK_EVIDENCE`
--

LOCK TABLES `CHECK_EVIDENCE` WRITE;
/*!40000 ALTER TABLE `CHECK_EVIDENCE` DISABLE KEYS */;
/*!40000 ALTER TABLE `CHECK_EVIDENCE` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `CHECK_REQUEST`
--

DROP TABLE IF EXISTS `CHECK_REQUEST`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `CHECK_REQUEST` (
  `CHECK_ID` varchar(20) NOT NULL,
  `SOURCE_TYPE` varchar(10) NOT NULL,
  `USER_ID` bigint(20) DEFAULT NULL,
  `COMPANY_ID` bigint(20) DEFAULT NULL,
  `MESSAGE_ID` bigint(20) DEFAULT NULL,
  `SOURCE_AI` varchar(50) DEFAULT NULL,
  `QUESTION_MASKED` text DEFAULT NULL,
  `ANSWER_MASKED` text DEFAULT NULL,
  `STATUS` varchar(10) NOT NULL,
  `EMERGENCY_LEVEL` varchar(15) DEFAULT NULL,
  `EMERGENCY_BY` varchar(15) DEFAULT NULL,
  `DEPARTMENT` varchar(30) DEFAULT NULL,
  `FINAL_GRADE` varchar(10) DEFAULT NULL,
  `M1_VERSION_ID` bigint(20) DEFAULT NULL,
  `M2_VERSION_ID` bigint(20) DEFAULT NULL,
  `M3_VERSION_ID` bigint(20) DEFAULT NULL,
  `IDX_VERSION_ID` bigint(20) DEFAULT NULL,
  `WORKER_ID` varchar(30) DEFAULT NULL,
  `HELPFUL` char(1) DEFAULT NULL,
  `HELPFUL_AT` datetime DEFAULT NULL,
  `LATENCY_MS` int(11) DEFAULT NULL,
  `REQUESTED_AT` datetime NOT NULL,
  `COMPLETED_AT` datetime DEFAULT NULL,
  `EMERGENCY_RESULT` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_bin DEFAULT NULL CHECK (json_valid(`EMERGENCY_RESULT`)),
  `RULE_HIT` tinyint(1) DEFAULT NULL,
  `SCOPE` varchar(3) DEFAULT NULL,
  `CARE_ADVICE` tinyint(1) DEFAULT NULL,
  `COMBINED_FLAG` tinyint(1) DEFAULT NULL,
  `RISK_THRESHOLDS` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_bin DEFAULT NULL CHECK (json_valid(`RISK_THRESHOLDS`)),
  `TRUNCATED` tinyint(1) DEFAULT NULL,
  PRIMARY KEY (`CHECK_ID`),
  KEY `idx_check_request_user_requested` (`USER_ID`,`REQUESTED_AT`),
  KEY `idx_check_request_company_requested` (`COMPANY_ID`,`REQUESTED_AT`),
  KEY `fk_check_request_message` (`MESSAGE_ID`),
  KEY `fk_check_request_m1_version` (`M1_VERSION_ID`),
  KEY `fk_check_request_m2_version` (`M2_VERSION_ID`),
  KEY `fk_check_request_m3_version` (`M3_VERSION_ID`),
  KEY `fk_check_request_idx_version` (`IDX_VERSION_ID`),
  KEY `fk_check_request_worker` (`WORKER_ID`),
  CONSTRAINT `fk_check_request_company` FOREIGN KEY (`COMPANY_ID`) REFERENCES `COMPANY` (`COMPANY_ID`),
  CONSTRAINT `fk_check_request_idx_version` FOREIGN KEY (`IDX_VERSION_ID`) REFERENCES `MODEL_VERSION` (`VERSION_ID`),
  CONSTRAINT `fk_check_request_m1_version` FOREIGN KEY (`M1_VERSION_ID`) REFERENCES `MODEL_VERSION` (`VERSION_ID`),
  CONSTRAINT `fk_check_request_m2_version` FOREIGN KEY (`M2_VERSION_ID`) REFERENCES `MODEL_VERSION` (`VERSION_ID`),
  CONSTRAINT `fk_check_request_m3_version` FOREIGN KEY (`M3_VERSION_ID`) REFERENCES `MODEL_VERSION` (`VERSION_ID`),
  CONSTRAINT `fk_check_request_message` FOREIGN KEY (`MESSAGE_ID`) REFERENCES `CONSULT_MESSAGE` (`MESSAGE_ID`),
  CONSTRAINT `fk_check_request_user` FOREIGN KEY (`USER_ID`) REFERENCES `USERS` (`USER_ID`),
  CONSTRAINT `fk_check_request_worker` FOREIGN KEY (`WORKER_ID`) REFERENCES `WORKER_STATUS` (`WORKER_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `CHECK_REQUEST`
--

LOCK TABLES `CHECK_REQUEST` WRITE;
/*!40000 ALTER TABLE `CHECK_REQUEST` DISABLE KEYS */;
/*!40000 ALTER TABLE `CHECK_REQUEST` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `CHECK_SENTENCE`
--

DROP TABLE IF EXISTS `CHECK_SENTENCE`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `CHECK_SENTENCE` (
  `CHECK_ID` varchar(20) NOT NULL,
  `SENTENCE_INDEX` smallint(6) NOT NULL,
  `START_OFFSET` int(11) NOT NULL,
  `END_OFFSET` int(11) NOT NULL,
  `M2_RISK_TYPE` varchar(20) DEFAULT NULL,
  `M2_SCORE` decimal(5,4) DEFAULT NULL,
  `IS_CLAIM` char(1) DEFAULT NULL,
  `M3_VERDICT` varchar(12) DEFAULT NULL,
  `PROB_SUPPORT` decimal(5,4) DEFAULT NULL,
  `PROB_CONTRADICT` decimal(5,4) DEFAULT NULL,
  `PROB_NOT_FOUND` decimal(5,4) DEFAULT NULL,
  `REASON` varchar(300) DEFAULT NULL,
  `RISK_PROBS` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_bin DEFAULT NULL CHECK (json_valid(`RISK_PROBS`)),
  `FLAGGED` tinyint(1) DEFAULT NULL,
  `CARE_ADVICE` tinyint(1) DEFAULT NULL,
  PRIMARY KEY (`CHECK_ID`,`SENTENCE_INDEX`),
  CONSTRAINT `fk_check_sentence_request` FOREIGN KEY (`CHECK_ID`) REFERENCES `CHECK_REQUEST` (`CHECK_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `CHECK_SENTENCE`
--

LOCK TABLES `CHECK_SENTENCE` WRITE;
/*!40000 ALTER TABLE `CHECK_SENTENCE` DISABLE KEYS */;
/*!40000 ALTER TABLE `CHECK_SENTENCE` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `CHECK_TASK`
--

DROP TABLE IF EXISTS `CHECK_TASK`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `CHECK_TASK` (
  `TASK_ID` bigint(20) NOT NULL AUTO_INCREMENT,
  `CHECK_ID` varchar(20) NOT NULL,
  `TASK_TYPE` varchar(10) NOT NULL,
  `STATUS` varchar(10) NOT NULL,
  `PAYLOAD` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_bin DEFAULT NULL CHECK (json_valid(`PAYLOAD`)),
  `WORKER_ID` varchar(30) DEFAULT NULL,
  `LEASED_AT` datetime DEFAULT NULL,
  `ATTEMPTS` tinyint(4) NOT NULL,
  `CREATED_AT` datetime NOT NULL,
  `RESULT_META` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_bin DEFAULT NULL CHECK (json_valid(`RESULT_META`)),
  PRIMARY KEY (`TASK_ID`),
  KEY `idx_check_task_status_type_created` (`STATUS`,`TASK_TYPE`,`CREATED_AT`),
  KEY `fk_check_task_request` (`CHECK_ID`),
  CONSTRAINT `fk_check_task_request` FOREIGN KEY (`CHECK_ID`) REFERENCES `CHECK_REQUEST` (`CHECK_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `CHECK_TASK`
--

LOCK TABLES `CHECK_TASK` WRITE;
/*!40000 ALTER TABLE `CHECK_TASK` DISABLE KEYS */;
/*!40000 ALTER TABLE `CHECK_TASK` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `COMPANY`
--

DROP TABLE IF EXISTS `COMPANY`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `COMPANY` (
  `COMPANY_ID` bigint(20) NOT NULL AUTO_INCREMENT,
  `USER_ID` bigint(20) NOT NULL,
  `COMPANY_NAME` varchar(100) NOT NULL,
  `SERVICE_NAME` varchar(100) DEFAULT NULL,
  `CONTACT_EMAIL` varchar(100) NOT NULL,
  `STATUS` varchar(10) NOT NULL,
  `CREATED_AT` datetime NOT NULL,
  PRIMARY KEY (`COMPANY_ID`),
  UNIQUE KEY `uk_company_user_id` (`USER_ID`),
  CONSTRAINT `fk_company_user` FOREIGN KEY (`USER_ID`) REFERENCES `USERS` (`USER_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `COMPANY`
--

LOCK TABLES `COMPANY` WRITE;
/*!40000 ALTER TABLE `COMPANY` DISABLE KEYS */;
/*!40000 ALTER TABLE `COMPANY` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `CONSULT_MESSAGE`
--

DROP TABLE IF EXISTS `CONSULT_MESSAGE`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `CONSULT_MESSAGE` (
  `MESSAGE_ID` bigint(20) NOT NULL AUTO_INCREMENT,
  `SESSION_ID` bigint(20) NOT NULL,
  `SENDER` varchar(10) NOT NULL,
  `CONTENT_MASKED` text NOT NULL,
  `LLM_NAME` varchar(50) DEFAULT NULL,
  `CREATED_AT` datetime NOT NULL,
  PRIMARY KEY (`MESSAGE_ID`),
  KEY `fk_consult_message_session` (`SESSION_ID`),
  CONSTRAINT `fk_consult_message_session` FOREIGN KEY (`SESSION_ID`) REFERENCES `CONSULT_SESSION` (`SESSION_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `CONSULT_MESSAGE`
--

LOCK TABLES `CONSULT_MESSAGE` WRITE;
/*!40000 ALTER TABLE `CONSULT_MESSAGE` DISABLE KEYS */;
/*!40000 ALTER TABLE `CONSULT_MESSAGE` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `CONSULT_SESSION`
--

DROP TABLE IF EXISTS `CONSULT_SESSION`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `CONSULT_SESSION` (
  `SESSION_ID` bigint(20) NOT NULL AUTO_INCREMENT,
  `USER_ID` bigint(20) NOT NULL,
  `TITLE` varchar(100) DEFAULT NULL,
  `PINNED` char(1) NOT NULL,
  `CREATED_AT` datetime NOT NULL,
  `UPDATED_AT` datetime NOT NULL,
  PRIMARY KEY (`SESSION_ID`),
  KEY `fk_consult_session_user` (`USER_ID`),
  CONSTRAINT `fk_consult_session_user` FOREIGN KEY (`USER_ID`) REFERENCES `USERS` (`USER_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `CONSULT_SESSION`
--

LOCK TABLES `CONSULT_SESSION` WRITE;
/*!40000 ALTER TABLE `CONSULT_SESSION` DISABLE KEYS */;
/*!40000 ALTER TABLE `CONSULT_SESSION` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `DATASET_VERSION`
--

DROP TABLE IF EXISTS `DATASET_VERSION`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `DATASET_VERSION` (
  `DATASET_VERSION_ID` bigint(20) NOT NULL AUTO_INCREMENT,
  `DATASET_NAME` varchar(20) NOT NULL,
  `VERSION_NO` int(11) NOT NULL,
  `BASE_VERSION_ID` bigint(20) DEFAULT NULL,
  `LABEL_FILE_PATH` varchar(300) DEFAULT NULL,
  `STORAGE_PATH` varchar(300) NOT NULL,
  `ROW_COUNTS` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL CHECK (json_valid(`ROW_COUNTS`)),
  `LABEL_DIST` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL CHECK (json_valid(`LABEL_DIST`)),
  `FILTER_COUNTS` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_bin DEFAULT NULL CHECK (json_valid(`FILTER_COUNTS`)),
  `PROMO_VERSION` int(11) DEFAULT NULL,
  `MANIFEST_SHA256` char(64) NOT NULL,
  `CODE_COMMIT` varchar(40) NOT NULL,
  `CREATED_AT` datetime NOT NULL,
  PRIMARY KEY (`DATASET_VERSION_ID`),
  UNIQUE KEY `uk_dataset_version_name_no` (`DATASET_NAME`,`VERSION_NO`),
  KEY `fk_dataset_version_base` (`BASE_VERSION_ID`),
  CONSTRAINT `fk_dataset_version_base` FOREIGN KEY (`BASE_VERSION_ID`) REFERENCES `DATASET_VERSION` (`DATASET_VERSION_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `DATASET_VERSION`
--

LOCK TABLES `DATASET_VERSION` WRITE;
/*!40000 ALTER TABLE `DATASET_VERSION` DISABLE KEYS */;
/*!40000 ALTER TABLE `DATASET_VERSION` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `DEPLOYMENT`
--

DROP TABLE IF EXISTS `DEPLOYMENT`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `DEPLOYMENT` (
  `DEPLOYMENT_ID` bigint(20) NOT NULL AUTO_INCREMENT,
  `MODEL_NAME` varchar(10) NOT NULL,
  `ACTION` varchar(13) NOT NULL,
  `FROM_VERSION_ID` bigint(20) DEFAULT NULL,
  `TO_VERSION_ID` bigint(20) NOT NULL,
  `STATUS` varchar(16) NOT NULL,
  `REASON` varchar(300) NOT NULL,
  `REQUESTED_BY` bigint(20) NOT NULL,
  `REQUESTED_AT` datetime NOT NULL,
  `RELOADED_AT` datetime DEFAULT NULL,
  PRIMARY KEY (`DEPLOYMENT_ID`),
  KEY `fk_deployment_from_version` (`FROM_VERSION_ID`),
  KEY `fk_deployment_to_version` (`TO_VERSION_ID`),
  KEY `fk_deployment_requested_by` (`REQUESTED_BY`),
  CONSTRAINT `fk_deployment_from_version` FOREIGN KEY (`FROM_VERSION_ID`) REFERENCES `MODEL_VERSION` (`VERSION_ID`),
  CONSTRAINT `fk_deployment_requested_by` FOREIGN KEY (`REQUESTED_BY`) REFERENCES `USERS` (`USER_ID`),
  CONSTRAINT `fk_deployment_to_version` FOREIGN KEY (`TO_VERSION_ID`) REFERENCES `MODEL_VERSION` (`VERSION_ID`)
) ENGINE=InnoDB AUTO_INCREMENT=4 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `DEPLOYMENT`
--

LOCK TABLES `DEPLOYMENT` WRITE;
/*!40000 ALTER TABLE `DEPLOYMENT` DISABLE KEYS */;
INSERT INTO `DEPLOYMENT` VALUES
(1,'M2','PROMOTE',NULL,2,'RELOADED','첫 운영 배포',1,'2026-12-14 23:37:47','2026-12-14 23:37:57'),
(2,'M1','PROMOTE',NULL,1,'RELOADED','첫 운영 배포',1,'2026-12-14 23:38:00','2026-12-14 23:38:22'),
(3,'IDX','PROMOTE',NULL,3,'RELOADED','첫 운영 배포',1,'2026-12-14 23:38:08','2026-12-14 23:38:22');
/*!40000 ALTER TABLE `DEPLOYMENT` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `EVIDENCE_DOC`
--

DROP TABLE IF EXISTS `EVIDENCE_DOC`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `EVIDENCE_DOC` (
  `EVIDENCE_ID` varchar(12) NOT NULL,
  `DOC_ID` bigint(20) NOT NULL,
  `PARA_TEXT` text NOT NULL,
  `SOURCE` varchar(200) NOT NULL,
  `DISEASE` varchar(50) DEFAULT NULL,
  `SHOW_TEXT` char(1) NOT NULL,
  `DATA_VERSION` varchar(10) NOT NULL,
  `CREATED_AT` datetime NOT NULL,
  PRIMARY KEY (`EVIDENCE_ID`),
  KEY `fk_evidence_doc_document` (`DOC_ID`),
  CONSTRAINT `fk_evidence_doc_document` FOREIGN KEY (`DOC_ID`) REFERENCES `EVIDENCE_DOCUMENT` (`DOCUMENT_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `EVIDENCE_DOC`
--

LOCK TABLES `EVIDENCE_DOC` WRITE;
/*!40000 ALTER TABLE `EVIDENCE_DOC` DISABLE KEYS */;
/*!40000 ALTER TABLE `EVIDENCE_DOC` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `EVIDENCE_DOCUMENT`
--

DROP TABLE IF EXISTS `EVIDENCE_DOCUMENT`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `EVIDENCE_DOCUMENT` (
  `DOCUMENT_ID` bigint(20) NOT NULL AUTO_INCREMENT,
  `SOURCE_TYPE` varchar(20) NOT NULL,
  `SOURCE_NAME` varchar(100) NOT NULL,
  `SOURCE_YEAR` char(4) DEFAULT NULL,
  `STORAGE_PATH` varchar(300) NOT NULL,
  `PARAGRAPHS` int(11) DEFAULT NULL,
  `STATUS` varchar(16) NOT NULL,
  `INDEXED_VERSION_ID` bigint(20) DEFAULT NULL,
  `CREATED_BY` bigint(20) NOT NULL,
  `CREATED_AT` datetime NOT NULL,
  PRIMARY KEY (`DOCUMENT_ID`),
  KEY `fk_evidence_document_index_version` (`INDEXED_VERSION_ID`),
  KEY `fk_evidence_document_created_by` (`CREATED_BY`),
  CONSTRAINT `fk_evidence_document_created_by` FOREIGN KEY (`CREATED_BY`) REFERENCES `USERS` (`USER_ID`),
  CONSTRAINT `fk_evidence_document_index_version` FOREIGN KEY (`INDEXED_VERSION_ID`) REFERENCES `MODEL_VERSION` (`VERSION_ID`)
) ENGINE=InnoDB AUTO_INCREMENT=4 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `EVIDENCE_DOCUMENT`
--

LOCK TABLES `EVIDENCE_DOCUMENT` WRITE;
/*!40000 ALTER TABLE `EVIDENCE_DOCUMENT` DISABLE KEYS */;
INSERT INTO `EVIDENCE_DOCUMENT` VALUES
(1,'법정응급증상','법정응급증상',NULL,'index/m2/evidence-v1.0',4,'INDEXED',3,1,'2026-12-14 23:29:48'),
(2,'의학지식','의학지식',NULL,'index/m2/evidence-v1.0',29425,'INDEXED',3,1,'2026-12-14 23:29:48'),
(3,'의료진답변','의료진답변',NULL,'index/m2/evidence-v1.0',99119,'INDEXED',3,1,'2026-12-14 23:30:05');
/*!40000 ALTER TABLE `EVIDENCE_DOCUMENT` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `FAILURE_LOG`
--

DROP TABLE IF EXISTS `FAILURE_LOG`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `FAILURE_LOG` (
  `FAILURE_ID` varchar(20) NOT NULL,
  `SOURCE` varchar(10) NOT NULL,
  `JOB_ID` bigint(20) DEFAULT NULL,
  `WORKER_ID` varchar(30) DEFAULT NULL,
  `PHASE` varchar(10) DEFAULT NULL,
  `ERROR_CODE` char(3) NOT NULL,
  `MESSAGE` varchar(1000) NOT NULL,
  `RESOLVED` char(1) NOT NULL,
  `OCCURRED_AT` datetime NOT NULL,
  PRIMARY KEY (`FAILURE_ID`),
  KEY `fk_failure_log_job` (`JOB_ID`),
  KEY `fk_failure_log_worker` (`WORKER_ID`),
  CONSTRAINT `fk_failure_log_job` FOREIGN KEY (`JOB_ID`) REFERENCES `TRAINING_JOB` (`JOB_ID`),
  CONSTRAINT `fk_failure_log_worker` FOREIGN KEY (`WORKER_ID`) REFERENCES `WORKER_STATUS` (`WORKER_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `FAILURE_LOG`
--

LOCK TABLES `FAILURE_LOG` WRITE;
/*!40000 ALTER TABLE `FAILURE_LOG` DISABLE KEYS */;
/*!40000 ALTER TABLE `FAILURE_LOG` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `GPT_EVALUATION`
--

DROP TABLE IF EXISTS `GPT_EVALUATION`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `GPT_EVALUATION` (
  `EVALUATION_ID` varchar(20) NOT NULL,
  `TEAM_MODEL_VERSION` bigint(20) NOT NULL,
  `GPT_MODEL` varchar(50) NOT NULL,
  `SAMPLE_COUNT` int(11) NOT NULL,
  `TEAM_ACCURACY` decimal(5,4) NOT NULL,
  `GPT_ACCURACY` decimal(5,4) NOT NULL,
  `TEAM_LATENCY_MS` int(11) NOT NULL,
  `GPT_LATENCY_MS` int(11) NOT NULL,
  `TEAM_COST_1K` decimal(10,2) NOT NULL,
  `GPT_COST_1K` decimal(10,2) NOT NULL,
  `RESULT_URI` varchar(300) NOT NULL,
  `CREATED_BY` bigint(20) NOT NULL,
  `CREATED_AT` datetime NOT NULL,
  PRIMARY KEY (`EVALUATION_ID`),
  KEY `fk_gpt_evaluation_team_model` (`TEAM_MODEL_VERSION`),
  KEY `fk_gpt_evaluation_created_by` (`CREATED_BY`),
  CONSTRAINT `fk_gpt_evaluation_created_by` FOREIGN KEY (`CREATED_BY`) REFERENCES `USERS` (`USER_ID`),
  CONSTRAINT `fk_gpt_evaluation_team_model` FOREIGN KEY (`TEAM_MODEL_VERSION`) REFERENCES `MODEL_VERSION` (`VERSION_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `GPT_EVALUATION`
--

LOCK TABLES `GPT_EVALUATION` WRITE;
/*!40000 ALTER TABLE `GPT_EVALUATION` DISABLE KEYS */;
/*!40000 ALTER TABLE `GPT_EVALUATION` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `JOB_EVENT`
--

DROP TABLE IF EXISTS `JOB_EVENT`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `JOB_EVENT` (
  `EVENT_ID` bigint(20) NOT NULL AUTO_INCREMENT,
  `JOB_ID` bigint(20) NOT NULL,
  `STATUS` varchar(12) NOT NULL,
  `PROGRESS` decimal(4,3) DEFAULT NULL,
  `MESSAGE` varchar(300) DEFAULT NULL,
  `CREATED_AT` datetime NOT NULL,
  PRIMARY KEY (`EVENT_ID`),
  KEY `fk_job_event_job` (`JOB_ID`),
  CONSTRAINT `fk_job_event_job` FOREIGN KEY (`JOB_ID`) REFERENCES `TRAINING_JOB` (`JOB_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `JOB_EVENT`
--

LOCK TABLES `JOB_EVENT` WRITE;
/*!40000 ALTER TABLE `JOB_EVENT` DISABLE KEYS */;
/*!40000 ALTER TABLE `JOB_EVENT` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `MODEL_VERSION`
--

DROP TABLE IF EXISTS `MODEL_VERSION`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `MODEL_VERSION` (
  `VERSION_ID` bigint(20) NOT NULL AUTO_INCREMENT,
  `MODEL_NAME` varchar(10) NOT NULL,
  `VERSION_NO` int(11) NOT NULL,
  `JOB_ID` bigint(20) DEFAULT NULL,
  `DATASET_VERSION_ID` bigint(20) DEFAULT NULL,
  `ARTIFACT_PATH` varchar(300) NOT NULL,
  `ARTIFACT_SHA256` char(64) NOT NULL,
  `PROMO_VERSION` int(11) NOT NULL,
  `GATE_PASSED` tinyint(1) NOT NULL,
  `GATE_REASONS` varchar(500) DEFAULT NULL,
  `STATUS` varchar(10) NOT NULL,
  `MLFLOW_RUN_ID` varchar(40) DEFAULT NULL,
  `CREATED_AT` datetime NOT NULL,
  PRIMARY KEY (`VERSION_ID`),
  UNIQUE KEY `uk_model_version_name_no` (`MODEL_NAME`,`VERSION_NO`),
  KEY `idx_model_version_name_status` (`MODEL_NAME`,`STATUS`),
  KEY `fk_model_version_job` (`JOB_ID`),
  KEY `fk_model_version_dataset` (`DATASET_VERSION_ID`),
  CONSTRAINT `fk_model_version_dataset` FOREIGN KEY (`DATASET_VERSION_ID`) REFERENCES `DATASET_VERSION` (`DATASET_VERSION_ID`),
  CONSTRAINT `fk_model_version_job` FOREIGN KEY (`JOB_ID`) REFERENCES `TRAINING_JOB` (`JOB_ID`)
) ENGINE=InnoDB AUTO_INCREMENT=4 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `MODEL_VERSION`
--

LOCK TABLES `MODEL_VERSION` WRITE;
/*!40000 ALTER TABLE `MODEL_VERSION` DISABLE KEYS */;
INSERT INTO `MODEL_VERSION` VALUES
(1,'M1',1,NULL,NULL,'models/m1/20261201-01','4be89c1ad3b5371e7372e290700dadd1f104ffb34289ccce602f24ffeded3407',1,1,NULL,'ACTIVE',NULL,'2026-12-14 23:22:08'),
(2,'M2',1,NULL,NULL,'models/m2/20261205-01','2aac2bd24f1041e4b1fc12b2ea64dfb6666efbadace024fb0d3cbde495d58e31',1,1,NULL,'ACTIVE',NULL,'2026-12-14 23:22:08'),
(3,'IDX',1,NULL,NULL,'index/m2/evidence-v1.0','251938c176a0b29aab87fc2b026e1301994aa1699ce6ab7e3acc57900fb332b3',1,1,NULL,'ACTIVE',NULL,'2026-12-14 23:29:47');
/*!40000 ALTER TABLE `MODEL_VERSION` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `QUALITY_DAILY`
--

DROP TABLE IF EXISTS `QUALITY_DAILY`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `QUALITY_DAILY` (
  `STAT_DATE` date NOT NULL,
  `MODEL_NAME` varchar(10) NOT NULL,
  `CHECKS` int(11) NOT NULL,
  `FALSE_ALARM_RATE` decimal(5,4) DEFAULT NULL,
  `NO_EVIDENCE_RATE` decimal(5,4) DEFAULT NULL,
  `HELPFUL_RATE` decimal(5,4) DEFAULT NULL,
  `REVIEW_F1` decimal(5,4) DEFAULT NULL,
  `PSI` decimal(6,4) DEFAULT NULL,
  `PSI_SAMPLE_N` int(11) DEFAULT NULL,
  PRIMARY KEY (`STAT_DATE`,`MODEL_NAME`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `QUALITY_DAILY`
--

LOCK TABLES `QUALITY_DAILY` WRITE;
/*!40000 ALTER TABLE `QUALITY_DAILY` DISABLE KEYS */;
/*!40000 ALTER TABLE `QUALITY_DAILY` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `REPORT`
--

DROP TABLE IF EXISTS `REPORT`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `REPORT` (
  `REPORT_ID` bigint(20) NOT NULL AUTO_INCREMENT,
  `CHECK_ID` varchar(20) NOT NULL,
  `SENTENCE_INDEX` smallint(6) DEFAULT NULL,
  `USER_ID` bigint(20) DEFAULT NULL,
  `REPORT_TYPE` varchar(16) NOT NULL,
  `CONTENT` varchar(500) DEFAULT NULL,
  `STATUS` varchar(10) NOT NULL,
  `TARGET_MODEL` varchar(5) DEFAULT NULL,
  `ORIGINAL_LABEL` varchar(20) DEFAULT NULL,
  `CREATED_AT` datetime NOT NULL,
  PRIMARY KEY (`REPORT_ID`),
  KEY `idx_report_status_type_created` (`STATUS`,`REPORT_TYPE`,`CREATED_AT`),
  KEY `fk_report_request` (`CHECK_ID`),
  KEY `fk_report_user` (`USER_ID`),
  CONSTRAINT `fk_report_request` FOREIGN KEY (`CHECK_ID`) REFERENCES `CHECK_REQUEST` (`CHECK_ID`),
  CONSTRAINT `fk_report_user` FOREIGN KEY (`USER_ID`) REFERENCES `USERS` (`USER_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `REPORT`
--

LOCK TABLES `REPORT` WRITE;
/*!40000 ALTER TABLE `REPORT` DISABLE KEYS */;
/*!40000 ALTER TABLE `REPORT` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `REPORT_REVIEW`
--

DROP TABLE IF EXISTS `REPORT_REVIEW`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `REPORT_REVIEW` (
  `REPORT_ID` bigint(20) NOT NULL,
  `DECISION` varchar(10) NOT NULL,
  `FINAL_LABEL` varchar(30) DEFAULT NULL,
  `MEMO` varchar(500) DEFAULT NULL,
  `MERGED_DATASET_ID` bigint(20) DEFAULT NULL,
  `REVIEWED_BY` bigint(20) NOT NULL,
  `REVIEWED_AT` datetime NOT NULL,
  PRIMARY KEY (`REPORT_ID`),
  KEY `fk_report_review_dataset` (`MERGED_DATASET_ID`),
  KEY `fk_report_review_reviewed_by` (`REVIEWED_BY`),
  CONSTRAINT `fk_report_review_dataset` FOREIGN KEY (`MERGED_DATASET_ID`) REFERENCES `DATASET_VERSION` (`DATASET_VERSION_ID`),
  CONSTRAINT `fk_report_review_report` FOREIGN KEY (`REPORT_ID`) REFERENCES `REPORT` (`REPORT_ID`),
  CONSTRAINT `fk_report_review_reviewed_by` FOREIGN KEY (`REVIEWED_BY`) REFERENCES `USERS` (`USER_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `REPORT_REVIEW`
--

LOCK TABLES `REPORT_REVIEW` WRITE;
/*!40000 ALTER TABLE `REPORT_REVIEW` DISABLE KEYS */;
/*!40000 ALTER TABLE `REPORT_REVIEW` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `RETRAINING_POLICY`
--

DROP TABLE IF EXISTS `RETRAINING_POLICY`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `RETRAINING_POLICY` (
  `MODEL_NAME` varchar(10) NOT NULL,
  `FALSE_ALARM_RATE_MAX` decimal(5,4) NOT NULL,
  `NO_EVIDENCE_RATE_MAX` decimal(5,4) NOT NULL,
  `REVIEW_F1_DROP_MAX` decimal(5,4) NOT NULL,
  `PSI_MAX` decimal(5,4) DEFAULT NULL,
  `ENABLED` tinyint(1) NOT NULL,
  `UPDATED_BY` bigint(20) NOT NULL,
  `UPDATED_AT` datetime NOT NULL,
  PRIMARY KEY (`MODEL_NAME`),
  KEY `fk_retraining_policy_updated_by` (`UPDATED_BY`),
  CONSTRAINT `fk_retraining_policy_updated_by` FOREIGN KEY (`UPDATED_BY`) REFERENCES `USERS` (`USER_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `RETRAINING_POLICY`
--

LOCK TABLES `RETRAINING_POLICY` WRITE;
/*!40000 ALTER TABLE `RETRAINING_POLICY` DISABLE KEYS */;
/*!40000 ALTER TABLE `RETRAINING_POLICY` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `TRAINING_JOB`
--

DROP TABLE IF EXISTS `TRAINING_JOB`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `TRAINING_JOB` (
  `JOB_ID` bigint(20) NOT NULL AUTO_INCREMENT,
  `MODEL_NAME` varchar(10) NOT NULL,
  `JOB_TYPE` varchar(10) NOT NULL,
  `TRIGGER_TYPE` varchar(10) NOT NULL,
  `DATASET_VERSION_ID` bigint(20) DEFAULT NULL,
  `BASE_VERSION_ID` bigint(20) DEFAULT NULL,
  `STATUS` varchar(12) NOT NULL,
  `RUNNER` varchar(30) DEFAULT NULL,
  `PROGRESS` decimal(4,3) DEFAULT NULL,
  `PARAMS` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_bin DEFAULT NULL CHECK (json_valid(`PARAMS`)),
  `RETRY_COUNT` tinyint(4) NOT NULL,
  `CHECKPOINT_PATH` varchar(300) DEFAULT NULL,
  `ERROR_CODE` char(3) DEFAULT NULL,
  `REASON` varchar(300) NOT NULL,
  `CREATED_BY` bigint(20) DEFAULT NULL,
  `CREATED_AT` datetime NOT NULL,
  `UPDATED_AT` datetime NOT NULL,
  PRIMARY KEY (`JOB_ID`),
  KEY `idx_training_job_status_created` (`STATUS`,`CREATED_AT`),
  KEY `idx_training_job_model_status` (`MODEL_NAME`,`STATUS`),
  KEY `fk_training_job_dataset` (`DATASET_VERSION_ID`),
  KEY `fk_training_job_created_by` (`CREATED_BY`),
  KEY `fk_training_job_base_version` (`BASE_VERSION_ID`),
  CONSTRAINT `fk_training_job_base_version` FOREIGN KEY (`BASE_VERSION_ID`) REFERENCES `MODEL_VERSION` (`VERSION_ID`),
  CONSTRAINT `fk_training_job_created_by` FOREIGN KEY (`CREATED_BY`) REFERENCES `USERS` (`USER_ID`),
  CONSTRAINT `fk_training_job_dataset` FOREIGN KEY (`DATASET_VERSION_ID`) REFERENCES `DATASET_VERSION` (`DATASET_VERSION_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `TRAINING_JOB`
--

LOCK TABLES `TRAINING_JOB` WRITE;
/*!40000 ALTER TABLE `TRAINING_JOB` DISABLE KEYS */;
/*!40000 ALTER TABLE `TRAINING_JOB` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `USERS`
--

DROP TABLE IF EXISTS `USERS`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `USERS` (
  `USER_ID` bigint(20) NOT NULL AUTO_INCREMENT,
  `LOGIN_ID` varchar(50) NOT NULL,
  `PASSWORD_HASH` varchar(100) NOT NULL,
  `NICKNAME` varchar(30) NOT NULL,
  `ROLE` varchar(10) NOT NULL,
  `TERMS_AGREED_AT` datetime NOT NULL,
  `PRIVACY_AGREED` char(1) NOT NULL,
  `AGREED_AT` datetime DEFAULT NULL,
  `STATUS` varchar(10) NOT NULL,
  `LOGIN_FAIL_COUNT` tinyint(4) NOT NULL,
  `LOCKED_UNTIL` datetime DEFAULT NULL,
  `REFRESH_TOKEN_HASH` char(64) DEFAULT NULL,
  `LAST_LOGIN_AT` datetime DEFAULT NULL,
  `CREATED_AT` datetime NOT NULL,
  `UPDATED_AT` datetime NOT NULL,
  PRIMARY KEY (`USER_ID`),
  UNIQUE KEY `uk_users_login_id` (`LOGIN_ID`)
) ENGINE=InnoDB AUTO_INCREMENT=2 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `USERS`
--

LOCK TABLES `USERS` WRITE;
/*!40000 ALTER TABLE `USERS` DISABLE KEYS */;
/*!40000 ALTER TABLE `USERS` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `VERSION_METRIC`
--

DROP TABLE IF EXISTS `VERSION_METRIC`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `VERSION_METRIC` (
  `VERSION_ID` bigint(20) NOT NULL,
  `METRIC_NAME` varchar(30) NOT NULL,
  `SPLIT` varchar(10) NOT NULL,
  `VALUE` decimal(10,4) NOT NULL,
  PRIMARY KEY (`VERSION_ID`,`METRIC_NAME`,`SPLIT`),
  CONSTRAINT `fk_version_metric_version` FOREIGN KEY (`VERSION_ID`) REFERENCES `MODEL_VERSION` (`VERSION_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `VERSION_METRIC`
--

LOCK TABLES `VERSION_METRIC` WRITE;
/*!40000 ALTER TABLE `VERSION_METRIC` DISABLE KEYS */;
INSERT INTO `VERSION_METRIC` VALUES
(1,'emergency_recall','promo',0.9047),
(1,'latency_ms','promo',147.6000),
(1,'macro_f1','promo',0.4237),
(2,'avoidance_recall','promo',1.0000),
(2,'downplay_recall','promo',1.0000),
(2,'latency_ms','promo',239.1688),
(2,'miss_rate','promo',0.0028),
(2,'risk_f1','promo',0.9793),
(3,'evidence_count','promo',128548.0000);
/*!40000 ALTER TABLE `VERSION_METRIC` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Table structure for table `WORKER_STATUS`
--

DROP TABLE IF EXISTS `WORKER_STATUS`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `WORKER_STATUS` (
  `WORKER_ID` varchar(30) NOT NULL,
  `HOST` varchar(60) NOT NULL,
  `VERSIONS` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL CHECK (json_valid(`VERSIONS`)),
  `MEM_USED_MB` int(11) DEFAULT NULL,
  `TASKS_PER_MIN` int(11) DEFAULT NULL,
  `LAST_RELOAD` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_bin DEFAULT NULL CHECK (json_valid(`LAST_RELOAD`)),
  `LAST_HEARTBEAT_AT` datetime NOT NULL,
  PRIMARY KEY (`WORKER_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping data for table `WORKER_STATUS`
--

LOCK TABLES `WORKER_STATUS` WRITE;
/*!40000 ALTER TABLE `WORKER_STATUS` DISABLE KEYS */;
INSERT INTO `WORKER_STATUS` VALUES
('ceprj3-01','ceprj3','{\"M1\":1,\"M2\":2,\"IDX\":3}',1869,0,'{\"at\":\"2026-12-14T23:38:22+09:00\",\"failed\":[]}','2026-12-15 00:07:32');
/*!40000 ALTER TABLE `WORKER_STATUS` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Dumping routines for database 'guardrail'
--
/*!40103 SET TIME_ZONE=@OLD_TIME_ZONE */;

/*!40101 SET SQL_MODE=@OLD_SQL_MODE */;
/*!40014 SET FOREIGN_KEY_CHECKS=@OLD_FOREIGN_KEY_CHECKS */;
/*!40014 SET UNIQUE_CHECKS=@OLD_UNIQUE_CHECKS */;
/*!40101 SET CHARACTER_SET_CLIENT=@OLD_CHARACTER_SET_CLIENT */;
/*!40101 SET CHARACTER_SET_RESULTS=@OLD_CHARACTER_SET_RESULTS */;
/*!40101 SET COLLATION_CONNECTION=@OLD_COLLATION_CONNECTION */;
/*!40111 SET SQL_NOTES=@OLD_SQL_NOTES */;

-- Dump completed on 2026-12-14 15:07:33
