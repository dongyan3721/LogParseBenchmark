"""
知识库存储管理模块
基于 SQLite 与 FTS5 全文索引实现 LogEntry 的持久化存储、批量写入与检索支持。
"""

import sqlite3
import json
import os
from typing import List, Dict, Any, Optional
from src.models import LogEntry


class KnowledgeBaseDB:
    """
    日志知识库 SQLite 存储引擎，支持关系型过滤与 FTS5 关键词全文搜索。
    """

    def __init__(self, db_path: str = "data/knowledge_base.db"):
        self.db_path = db_path
        # 确保数据目录存在
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        """获取数据库连接并启用外键约束"""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        """初始化数据表结构与全文索引虚表"""
        with self._get_connection() as conn:
            cursor = conn.cursor()

            # 1. 主表：存储日志条目的完整结构化字段
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS log_entries (
                log_id TEXT PRIMARY KEY,
                repo TEXT NOT NULL,
                file_path TEXT NOT NULL,
                class_name TEXT NOT NULL,
                method_name TEXT NOT NULL,
                line_number INTEGER NOT NULL,
                log_level TEXT NOT NULL,
                logger_name TEXT NOT NULL,
                template TEXT NOT NULL,
                raw_pattern TEXT,
                param_count INTEGER NOT NULL,
                parameters TEXT,       -- JSON 序列化的参数列表
                code_context TEXT,     -- 所在代码上下文
                docstring TEXT,        -- 注释说明
                domain_tags TEXT       -- JSON 序列化的领域标签
            )
            """)

            # 2. 常用过滤字段索引，保障大规模检索效率
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_log_repo ON log_entries(repo)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_log_level ON log_entries(log_level)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_log_params ON log_entries(param_count)")

            # 3. SQLite FTS5 全文检索引擎虚表
            cursor.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS log_entries_fts USING fts5(
                log_id UNINDEXED,
                template,
                method_name,
                docstring,
                parameters,
                tokenize = 'porter unicode61'
            )
            """)

            conn.commit()

    def insert_batch(self, entries: List[LogEntry]) -> int:
        """
        批量写入 LogEntry，若 log_id 冲突则忽略或更新，同时同步全文索引。
        """
        if not entries:
            return 0

        with self._get_connection() as conn:
            cursor = conn.cursor()

            main_records = []
            fts_records = []

            for e in entries:
                params_json = json.dumps(e.parameters, ensure_ascii=False)
                tags_json = json.dumps(e.domain_tags, ensure_ascii=False)
                main_records.append((
                    e.log_id, e.repo, e.file_path, e.class_name, e.method_name,
                    e.line_number, e.log_level, e.logger_name, e.template,
                    e.raw_pattern, e.param_count, params_json, e.code_context,
                    e.docstring, tags_json
                ))
                fts_records.append((
                    e.log_id, e.template, e.method_name, e.docstring, params_json
                ))

            # 插入主表
            cursor.executemany("""
            INSERT OR REPLACE INTO log_entries (
                log_id, repo, file_path, class_name, method_name, line_number,
                log_level, logger_name, template, raw_pattern, param_count,
                parameters, code_context, docstring, domain_tags
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, main_records)

            # 插入全文索引虚表（先删后插确保同步）
            log_ids = [(e.log_id,) for e in entries]
            cursor.executemany("DELETE FROM log_entries_fts WHERE log_id = ?", log_ids)
            cursor.executemany("""
            INSERT INTO log_entries_fts (log_id, template, method_name, docstring, parameters)
            VALUES (?, ?, ?, ?, ?)
            """, fts_records)

            conn.commit()
            return len(entries)

    def search_fts(self, query: str, repo: Optional[str] = None, log_level: Optional[str] = None, limit: int = 50) -> List[LogEntry]:
        """
        利用 FTS5 进行 BM25 相关度排序的词法检索，并可组合仓库与日志级别过滤。
        """
        # 清理查询词中容易引起 FTS5 语法错误的特殊符号
        safe_query = " ".join([f'"{token}"' for token in query.replace('"', '').split() if token])
        if not safe_query:
            return []

        sql = """
        SELECT m.* FROM log_entries_fts f
        JOIN log_entries m ON f.log_id = m.log_id
        WHERE log_entries_fts MATCH ?
        """
        params: List[Any] = [safe_query]

        if repo:
            sql += " AND m.repo = ?"
            params.append(repo)
        if log_level:
            sql += " AND m.log_level = ?"
            params.append(log_level)

        sql += " ORDER BY rank LIMIT ?"
        params.append(limit)

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, params)
            rows = cursor.fetchall()
            return [self._row_to_entry(r) for r in rows]

    def query_entries(
        self,
        repo: Optional[str] = None,
        log_level: Optional[str] = None,
        min_params: Optional[int] = None,
        limit: int = 100
    ) -> List[LogEntry]:
        """
        常规多条件组合过滤检索
        """
        sql = "SELECT * FROM log_entries WHERE 1=1"
        params: List[Any] = []

        if repo:
            sql += " AND repo = ?"
            params.append(repo)
        if log_level:
            sql += " AND log_level = ?"
            params.append(log_level)
        if min_params is not None:
            sql += " AND param_count >= ?"
            params.append(min_params)

        sql += " LIMIT ?"
        params.append(limit)

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, params)
            rows = cursor.fetchall()
            return [self._row_to_entry(r) for r in rows]

    def get_stats(self) -> Dict[str, Any]:
        """获取知识库统计汇总数据"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) AS total FROM log_entries")
            total = cursor.fetchone()["total"]

            cursor.execute("SELECT repo, COUNT(*) as cnt FROM log_entries GROUP BY repo")
            by_repo = {row["repo"]: row["cnt"] for row in cursor.fetchall()}

            cursor.execute("SELECT log_level, COUNT(*) as cnt FROM log_entries GROUP BY log_level")
            by_level = {row["log_level"]: row["cnt"] for row in cursor.fetchall()}

            return {
                "total_entries": total,
                "by_repo": by_repo,
                "by_level": by_level
            }

    def export_to_jsonl(self, jsonl_path: str = "data/knowledge_base.jsonl") -> int:
        """全量导出为 JSONL 文件以便人工审查与备份"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM log_entries ORDER BY repo, file_path, line_number")
            count = 0
            with open(jsonl_path, "w", encoding="utf-8") as f:
                for row in cursor:
                    entry = self._row_to_entry(row)
                    f.write(entry.to_json() + "\n")
                    count += 1
            return count

    def _row_to_entry(self, row: sqlite3.Row) -> LogEntry:
        """将 SQLite 数据行反序列化为 LogEntry 实例"""
        return LogEntry(
            log_id=row["log_id"],
            repo=row["repo"],
            file_path=row["file_path"],
            class_name=row["class_name"],
            method_name=row["method_name"],
            line_number=row["line_number"],
            log_level=row["log_level"],
            logger_name=row["logger_name"],
            template=row["template"],
            raw_pattern=row["raw_pattern"] or "",
            param_count=row["param_count"],
            parameters=json.loads(row["parameters"] or "[]"),
            code_context=row["code_context"] or "",
            docstring=row["docstring"] or "",
            domain_tags=json.loads(row["domain_tags"] or "[]")
        )
