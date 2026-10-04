"""
知识库检索模块
提供分层混合检索能力：包括基于 SQLite FTS5 的 BM25 关键词全文检索、
结构化条件组合过滤以及基于生产运维工作负载（Workload）分布特征的仿真抽样。
"""

import random
from typing import List, Dict, Any, Optional
from src.storage.db import KnowledgeBaseDB
from src.config import get_config
from src.models import LogEntry


class LogRetriever:
    """
    日志知识库检索与抽样分发器
    """

    def __init__(
        self,
        db: Optional[KnowledgeBaseDB] = None,
        db_path: Optional[str] = None,
        config_path: Optional[str] = None
    ):
        self.cfg = get_config(config_path)
        actual_db_path = db_path or self.cfg.get("storage.db_path", "data/knowledge_base.db")
        self.db = db or KnowledgeBaseDB(db_path=actual_db_path)

    def search_by_query(
        self,
        query: str,
        repo: Optional[str] = None,
        log_level: Optional[str] = None,
        limit: int = 30,
        repo_name: Optional[str] = None,
        unset_only: bool = False
    ) -> List[LogEntry]:
        """
        基于 FTS5 BM25 评分对模板、方法名、注释、参数进行关键词相关度检索。
        """
        return self.db.search_fts(query=query, repo=repo, log_level=log_level, limit=limit, repo_name=repo_name, unset_only=unset_only)

    def retrieve_for_intent(
        self,
        intent_query: str,
        repo: Optional[str] = None,
        target_count: int = 50,
        enable_workload_balance: bool = True,
        repo_name: Optional[str] = None,
        unset_only: bool = False
    ) -> List[LogEntry]:
        """
        面向高层用户意图（如“分布式一致性与会话处理”）的智能检索策略。
        结合 FTS 关键词召回与日志级别（INFO/WARN/ERROR）比例均衡采样。
        """
        # 1. 尝试全量关键词召回
        candidates = self.search_by_query(query=intent_query, repo=repo, limit=target_count * 3, repo_name=repo_name, unset_only=unset_only)

        # 2. 若意图未精准命中 FTS（例如查询词较抽象），降级抽取关键词再次检索，或按条件兜底
        if len(candidates) < target_count:
            # 提取意图中的核心词
            tokens = [t.strip() for t in intent_query.replace(",", " ").replace(";", " ").split() if len(t.strip()) > 2]
            for token in tokens:
                sub_results = self.search_by_query(query=token, repo=repo, limit=target_count, repo_name=repo_name, unset_only=unset_only)
                # 按 log_id 去重添加
                existing_ids = {c.log_id for c in candidates}
                for item in sub_results:
                    if item.log_id not in existing_ids:
                        candidates.append(item)
                        existing_ids.add(item.log_id)

        # 3. 若仍不足，结合仓库常规条目补充
        if len(candidates) < target_count:
            supplement = self.db.query_entries(repo=repo, limit=target_count - len(candidates), repo_name=repo_name, unset_only=unset_only)
            existing_ids = {c.log_id for c in candidates}
            for item in supplement:
                if item.log_id not in existing_ids:
                    candidates.append(item)

        # 4. 如果开启了工作负载分布均衡，按 70% INFO / 15% WARN / 15% ERROR 进行比例组合
        if enable_workload_balance and len(candidates) >= target_count:
            return self._balance_workload(candidates, target_count)

        return candidates[:target_count]

    def _balance_workload(self, entries: List[LogEntry], target_count: int) -> List[LogEntry]:
        """
        按照典型系统运维分布抽样：
        - 稳态正常日志 (INFO/DEBUG) ~ 70%
        - 预警日志 (WARN) ~ 15%
        - 异常故障日志 (ERROR) ~ 15%
        """
        info_pool = [e for e in entries if e.log_level in ("INFO", "DEBUG", "TRACE")]
        warn_pool = [e for e in entries if e.log_level == "WARN"]
        error_pool = [e for e in entries if e.log_level == "ERROR"]

        info_ratio = self.cfg.get("benchmark.workload_balance.info_ratio", 0.70)
        warn_ratio = self.cfg.get("benchmark.workload_balance.warn_ratio", 0.15)
        n_info = int(target_count * info_ratio)
        n_warn = int(target_count * warn_ratio)
        n_error = target_count - n_info - n_warn

        selected = []
        selected.extend(self._safe_sample(info_pool, n_info))
        selected.extend(self._safe_sample(warn_pool, n_warn))
        selected.extend(self._safe_sample(error_pool, n_error))

        # 若某些级别条目不足导致未填满，从剩余候选集中补齐
        if len(selected) < target_count:
            chosen_ids = {e.log_id for e in selected}
            remaining = [e for e in entries if e.log_id not in chosen_ids]
            selected.extend(remaining[:(target_count - len(selected))])

        return selected

    @staticmethod
    def _safe_sample(pool: List[LogEntry], count: int) -> List[LogEntry]:
        if not pool:
            return []
        if len(pool) <= count:
            return list(pool)
        return random.sample(pool, count)
