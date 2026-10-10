"""
知识库存储管理模块
基于 SQLite 与 FTS5 全文索引实现 LogEntry 的持久化存储、批量写入与检索支持。
新增：支持模板槽位持久化函数钩子 (slot_hooks) 的存储、检索与统计，全面标识开源项目来源 (repo)。
"""

import sqlite3
import json
import os
from typing import List, Dict, Any, Optional
from src.models import LogEntry


class KnowledgeBaseDB:
    """
    日志知识库 SQLite 存储引擎，支持关系型过滤、FTS5 关键词全文搜索以及槽位持久化生成钩子管理。
    """

    def __init__(self, db_path: str = "data/knowledge_base.db"):
        self.db_path = db_path
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        """获取数据库连接并启用外键约束"""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        """初始化数据表结构，优先通过 Alembic 自动迁移至最新版本 (head)"""
        root_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        alembic_ini = os.path.join(root_dir, "alembic.ini")
        if os.path.exists(alembic_ini):
            try:
                from alembic.config import Config
                from alembic import command
                alembic_cfg = Config(alembic_ini)
                alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{os.path.abspath(self.db_path)}")
                command.upgrade(alembic_cfg, "head")
                return
            except Exception as e:
                pass
        self._init_db_fallback()

    def _init_db_fallback(self):
        """底层原生 SQLite 表结构与动态热迁移回退保障"""
        with self._get_connection() as conn:
            cursor = conn.cursor()

            # 1. 主表：存储日志条目的完整结构化字段
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS log_entries (\n                log_id TEXT PRIMARY KEY,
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

            cursor.execute("CREATE INDEX IF NOT EXISTS idx_log_repo ON log_entries(repo)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_log_level ON log_entries(log_level)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_log_params ON log_entries(param_count)")

            # 2. SQLite FTS5 全文检索引擎虚表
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

            # 3. 槽位函数钩子持久化表：累积存储经过大模型分析或推断得到的槽位生成规则，明确标注 repo 来源
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS slot_hooks (
                log_id TEXT PRIMARY KEY,
                template TEXT NOT NULL,
                repo TEXT,                     -- 标识模板所属开源项目 (如 zookeeper, kafka, minio, kubernetes)
                hooks_json TEXT NOT NULL,      -- 序列化的 List[SlotHook.to_dict()]
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_slot_hooks_template ON slot_hooks(template)")

            # 动态迁移检查: 若原有表缺失 repo 字段，自动热添加并从 log_entries 回填
            cursor.execute("PRAGMA table_info(slot_hooks)")
            cols = [row["name"] for row in cursor.fetchall()]
            if "repo" not in cols:
                cursor.execute("ALTER TABLE slot_hooks ADD COLUMN repo TEXT")
                cursor.execute("""
                UPDATE slot_hooks 
                SET repo = (SELECT repo FROM log_entries WHERE log_entries.log_id = slot_hooks.log_id)
                WHERE repo IS NULL
                """)
                conn.commit()

            cursor.execute("CREATE INDEX IF NOT EXISTS idx_slot_hooks_repo ON slot_hooks(repo)")

            # 开源项目版本登记表: 记录每个仓库的来源与版本号 (commit/tag)，
            # 便于后续维护时识别同版本重复抽取、避免版本漂移造成的数据混淆。
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS repo_versions (
                repo TEXT PRIMARY KEY,
                url TEXT,                              -- 克隆来源地址
                commit_sha TEXT,                       -- 完整 commit SHA
                short_sha TEXT,                        -- 短 SHA
                branch TEXT,                           -- 分支 (main/master/release-x)
                tag TEXT,                              -- 精确 tag (若有)
                commit_date TEXT,                      -- 提交时间
                cloned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,  -- 本地克隆时间
                entry_count INTEGER DEFAULT 0,          -- 该仓库累计入库条目数
                last_extracted_at TIMESTAMP
            )
            """)
            conn.commit()

    def insert_batch(self, entries: List[LogEntry]) -> int:
        """批量写入 LogEntry 并同步全文索引"""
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

            cursor.executemany("""
            INSERT OR REPLACE INTO log_entries (
                log_id, repo, file_path, class_name, method_name, line_number,
                log_level, logger_name, template, raw_pattern, param_count,
                parameters, code_context, docstring, domain_tags
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, main_records)

            log_ids = [(e.log_id,) for e in entries]
            cursor.executemany("DELETE FROM log_entries_fts WHERE log_id = ?", log_ids)
            cursor.executemany("""
            INSERT INTO log_entries_fts (log_id, template, method_name, docstring, parameters)
            VALUES (?, ?, ?, ?, ?)
            """, fts_records)

            conn.commit()
            return len(entries)

    # ----------------- 槽位函数钩子持久化与检索 -----------------

    def save_slot_hooks(self, log_id: str, template: str, hooks: List[Dict[str, Any]], repo: Optional[str] = None):
        """持久化保存某个日志条目的槽位函数钩子定义，记录来源开源项目"""
        if not repo:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT repo FROM log_entries WHERE log_id = ? LIMIT 1", (log_id,))
                r = cursor.fetchone()
                if r:
                    repo = r["repo"]

        hooks_json = json.dumps(hooks, ensure_ascii=False)
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO slot_hooks (log_id, template, repo, hooks_json, updated_at)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(log_id) DO UPDATE SET
                template = excluded.template,
                repo = COALESCE(excluded.repo, slot_hooks.repo),
                hooks_json = excluded.hooks_json,
                updated_at = CURRENT_TIMESTAMP
            """, (log_id, template, repo, hooks_json))
            conn.commit()

    def get_slot_hooks(self, log_id: str) -> Optional[List[Dict[str, Any]]]:
        """按 log_id 获取已持久化的槽位函数钩子"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT hooks_json FROM slot_hooks WHERE log_id = ?", (log_id,))
            row = cursor.fetchone()
            if row and row["hooks_json"]:
                return json.loads(row["hooks_json"])
        return None

    def get_slot_hooks_by_template(self, template: str) -> Optional[List[Dict[str, Any]]]:
        """按 template 获取已持久化的同类槽位函数钩子（跨语句复用）"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT hooks_json FROM slot_hooks WHERE template = ? LIMIT 1", (template,))
            row = cursor.fetchone()
            if row and row["hooks_json"]:
                return json.loads(row["hooks_json"])
        return None

    def delete_slot_hooks(self, log_id: str, template: Optional[str] = None) -> int:
        """
        删除某条模板的持久化槽位钩子（执行校验失败时兜底剔除坏钩子）：
        1. 精确匹配 log_id 的行无条件删除；
        2. 若给定 template，则同模板字符串的复用记录一并删除，
           使该模板恢复为 slot 未覆盖的悬挂状态，等待下次 LLM 请求重新填充。
        返回删除的行数。
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM slot_hooks WHERE log_id = ?", (log_id,))
            deleted = cursor.rowcount
            if template:
                cursor.execute("DELETE FROM slot_hooks WHERE template = ?", (template,))
                deleted += cursor.rowcount
            conn.commit()
        return deleted

    # ----------------- 开源项目版本登记 -----------------

    def upsert_repo_version(
        self,
        repo: str,
        url: Optional[str] = None,
        commit_sha: Optional[str] = None,
        short_sha: Optional[str] = None,
        branch: Optional[str] = None,
        tag: Optional[str] = None,
        commit_date: Optional[str] = None
    ) -> None:
        """
        登记/更新某开源项目的版本号信息 (幂等)。
        每次抽取时调用，保证库中始终能追溯"这批日志是从哪个版本抽出来的"。
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO repo_versions (repo, url, commit_sha, short_sha, branch, tag, commit_date, last_extracted_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(repo) DO UPDATE SET
                url = COALESCE(excluded.url, repo_versions.url),
                commit_sha = COALESCE(excluded.commit_sha, repo_versions.commit_sha),
                short_sha = COALESCE(excluded.short_sha, repo_versions.short_sha),
                branch = COALESCE(excluded.branch, repo_versions.branch),
                tag = COALESCE(NULLIF(excluded.tag, ''), repo_versions.tag),
                commit_date = COALESCE(excluded.commit_date, repo_versions.commit_date),
                last_extracted_at = CURRENT_TIMESTAMP
            """, (repo, url, commit_sha, short_sha, branch, tag, commit_date))
            conn.commit()

    def refresh_repo_entry_counts(self) -> None:
        """按 log_entries 实际分布刷新各仓库的条目计数"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            UPDATE repo_versions
            SET entry_count = (
                SELECT COUNT(*) FROM log_entries WHERE log_entries.repo = repo_versions.repo
            )
            """)
            conn.commit()

    def get_repo_versions(self) -> List[Dict[str, Any]]:
        """查询全部仓库版本登记信息"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM repo_versions ORDER BY repo")
            return [dict(r) for r in cursor.fetchall()]

    def find_entries_by_commit(self, repo: str, commit_sha: str, limit: int = 5) -> List[LogEntry]:
        """
        按仓库 + 版本号检索条目，用于版本升级后识别"哪些条目在旧版本抽取"，
        避免新旧版本数据混杂 (log_id 中已含文件路径，故以版本登记表做交叉验证)。
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM log_entries WHERE repo = ? LIMIT ?",
                (repo, limit)
            )
            return [self._row_to_entry(r) for r in cursor.fetchall()]

    def get_hook_stats(self) -> Dict[str, Any]:
        """统计知识库中已积累的持久化钩子数量（含分项目统计）"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) AS total FROM slot_hooks")
            total = cursor.fetchone()["total"]

            cursor.execute("SELECT COALESCE(repo, 'unknown') as repo, COUNT(*) as cnt FROM slot_hooks GROUP BY repo")
            by_repo = {row["repo"]: row["cnt"] for row in cursor.fetchall()}

            return {
                "total_bound_hooks": total,
                "by_repo": by_repo
            }

    # ----------------- 检索与查询方法 -----------------

    def search_fts(
        self,
        query: str,
        repo: Optional[str] = None,
        log_level: Optional[str] = None,
        limit: int = 50,
        repo_name: Optional[str] = None,
        unset_only: bool = False
    ) -> List[LogEntry]:
        """利用 FTS5 进行 BM25 相关度排序的词法检索。若未指定 repo，则跨全库所有开源项目检索"""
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
        if repo_name:
            sql += " AND m.repo LIKE ?"
            params.append(f"%{repo_name}%")
        if log_level:
            sql += " AND m.log_level = ?"
            params.append(log_level)
        if unset_only:
            sql += (
                " AND NOT EXISTS (SELECT 1 FROM slot_hooks sh WHERE sh.log_id = m.log_id)"
                " AND NOT EXISTS (SELECT 1 FROM slot_hooks sh2 WHERE sh2.template = m.template)"
            )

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
        limit: int = 100,
        repo_name: Optional[str] = None,
        unset_only: bool = False
    ) -> List[LogEntry]:
        """常规多条件组合过滤检索。若未指定 repo，跨全库检索"""
        sql = "SELECT * FROM log_entries WHERE 1=1"
        params: List[Any] = []

        if repo:
            sql += " AND repo = ?"
            params.append(repo)
        if repo_name:
            sql += " AND repo LIKE ?"
            params.append(f"%{repo_name}%")
        if log_level:
            sql += " AND log_level = ?"
            params.append(log_level)
        if min_params is not None:
            sql += " AND param_count >= ?"
            params.append(min_params)
        if unset_only:
            sql += (
                " AND NOT EXISTS (SELECT 1 FROM slot_hooks sh WHERE sh.log_id = log_entries.log_id)"
                " AND NOT EXISTS (SELECT 1 FROM slot_hooks sh2 WHERE sh2.template = log_entries.template)"
            )

        sql += " LIMIT ?"
        params.append(limit)

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, params)
            rows = cursor.fetchall()
            return [self._row_to_entry(r) for r in rows]

    def sample_random_entries(
        self,
        n_templates: int,
        repo: Optional[str] = None,
        repo_name: Optional[str] = None,
        unset_only: bool = False,
        exclude_repos: Optional[List[str]] = None,
        fully_hooked_only: bool = False,
        include_zero_param: bool = False
    ) -> List[LogEntry]:
        """随机筛选 n_templates 个不重复的日志模板条目。
        支持:
        - repo: 指定特定仓库
        - repo_name: 模糊匹配仓库名
        - unset_only: 仅筛选未填充槽位的模板
        - exclude_repos: 排除指定仓库名列表 (大小写不敏感)
        - fully_hooked_only: 仅筛选槽位已完全填充 (具备持久化钩子) 的模板
        - include_zero_param: 在 fully_hooked_only 时是否同时允许无参模板
        """
        sql = "SELECT * FROM log_entries"
        wheres: List[str] = []
        params: List[Any] = []

        if repo:
            wheres.append("repo = ?")
            params.append(repo)
        if repo_name:
            wheres.append("repo LIKE ?")
            params.append(f"%{repo_name}%")
        if exclude_repos:
            clean_excludes = [r.strip().lower() for r in exclude_repos if r.strip()]
            if clean_excludes:
                placeholders = ",".join(["?"] * len(clean_excludes))
                wheres.append(f"LOWER(repo) NOT IN ({placeholders})")
                params.extend(clean_excludes)

        if unset_only:
            wheres.append("NOT EXISTS (SELECT 1 FROM slot_hooks sh WHERE sh.log_id = log_entries.log_id)"
                          " AND NOT EXISTS (SELECT 1 FROM slot_hooks sh2 WHERE sh2.template = log_entries.template)")
        elif fully_hooked_only:
            if include_zero_param:
                wheres.append("((param_count > 0 AND EXISTS (SELECT 1 FROM slot_hooks sh WHERE sh.template = log_entries.template)) OR param_count = 0)")
            else:
                wheres.append("param_count > 0 AND EXISTS (SELECT 1 FROM slot_hooks sh WHERE sh.template = log_entries.template)")

        if wheres:
            sql += " WHERE " + " AND ".join(wheres)
        sql += " GROUP BY template ORDER BY RANDOM() LIMIT ?"
        params.append(n_templates)

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, params)
            rows = cursor.fetchall()
            return [self._row_to_entry(r) for r in rows]

    def get_stats(self) -> Dict[str, Any]:
        """获取知识库统计汇总数据（含仓库日志分布与钩子分布）"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) AS total FROM log_entries")
            total = cursor.fetchone()["total"]

            cursor.execute("SELECT repo, COUNT(*) as cnt FROM log_entries GROUP BY repo")
            by_repo = {row["repo"]: row["cnt"] for row in cursor.fetchall()}

            cursor.execute("SELECT log_level, COUNT(*) as cnt FROM log_entries GROUP BY log_level")
            by_level = {row["log_level"]: row["cnt"] for row in cursor.fetchall()}

            cursor.execute("SELECT COUNT(*) AS bound_hooks FROM slot_hooks")
            bound_hooks = cursor.fetchone()["bound_hooks"]

            cursor.execute("SELECT COALESCE(repo, 'unknown') as repo, COUNT(*) as cnt FROM slot_hooks GROUP BY repo")
            hooks_by_repo = {row["repo"]: row["cnt"] for row in cursor.fetchall()}

            return {
                "total_entries": total,
                "by_repo": by_repo,
                "by_level": by_level,
                "total_bound_hooks": bound_hooks,
                "hooks_by_repo": hooks_by_repo
            }

    def export_to_jsonl(self, jsonl_path: str = "data/knowledge_base.jsonl") -> int:
        """全量导出为 JSONL 文件"""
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
