"""
基准数据集构建引擎 (Benchmark Dataset Builder)
串联知识库检索、持久化函数钩子生成与金标对齐全链路。
支持两大生成模式：
1. 意图驱动检索生成模式 (build)
2. 模板量 (n_templates) 与日志行数 (n_generated) 正态分布随机抽样生成模式 (build_normal_distributed)
支持大模型调用的两大驱动模式：
- single: 单个模板逐条处理 (默认)
- batch: 批量合并请求 (Token 上限 64k，自动分块打包)
"""

import os
import csv
import json
import numpy as np
from typing import List, Dict, Any, Optional
from src.retriever.searcher import LogRetriever
from src.generator.llm_synthesizer import LLMParamSynthesizer, LLMSynthesisError
from src.generator.aligner import LogAligner, SyntheticLogRecord
from src.storage.db import KnowledgeBaseDB
from src.config import get_config
from src.models import LogEntry


class BenchmarkBuilder:
    """
    负责端到端构建、校验与导出标准日志基准数据集。
    """

    def __init__(
        self,
        db_path: Optional[str] = None,
        env_path: str = ".env",
        config_path: Optional[str] = None
    ):
        self.cfg = get_config(config_path)
        actual_db_path = db_path or self.cfg.get("storage.db_path", "data/knowledge_base.db")
        self.db = KnowledgeBaseDB(db_path=actual_db_path)
        self.retriever = LogRetriever(db=self.db)
        self.synthesizer = LLMParamSynthesizer(db=self.db, env_path=env_path, config_path=config_path)
        self.aligner = LogAligner()

    def _drop_broken_slot_hooks(self, entry: LogEntry) -> None:
        """槽位代码执行失败后剔除坏钩子，使其回归 slot 未覆盖状态等待下轮 LLM 重学习"""
        try:
            removed = self.db.delete_slot_hooks(entry.log_id, template=entry.template)
            print(f"  [♻️ 已剔除坏钩子] 数据库中删除 {removed} 条该模板槽位钩子记录，等待下轮 LLM 重学习")
        except Exception as db_err:
            print(f"  [!] 剔除坏钩子异常: {db_err}")

    def build(
        self,
        query: str,
        repo: Optional[str] = None,
        count: int = 100,
        use_llm: bool = False,
        enable_workload_balance: bool = True,
        show_prompt: bool = False,
        prompt_dir: Optional[str] = None,
        mode: str = "single",
        max_tokens_limit: Optional[int] = None,
        repo_name: Optional[str] = None,
        unset_only: bool = False
    ) -> List[SyntheticLogRecord]:
        """
        根据自然语言意图检索条目并全自动合成对齐金标数据集。
        支持 mode='single' (默认) 与 mode='batch' (批量合并请求)。
        """
        print(f"[*] 正在为查询意图检索日志原型: '{query}' (目标数量: {count}, 仓库: {repo})...\")")
        
        # 1. 分层工作负载检索候选条目
        entries = self.retriever.retrieve_for_intent(
            intent_query=query,
            repo=repo,
            target_count=count,
            enable_workload_balance=enable_workload_balance,
            repo_name=repo_name,
            unset_only=unset_only
        )
        print(f"[+] 检索完成，已获取 {len(entries)} 条候选日志模板，开始动态执行函数钩子对齐生成...")

        initial_hooks_count = self.db.get_hook_stats().get("total_bound_hooks", 0)

        # 2. 生成具体参数并装配为完整金标记录
        records: List[SyntheticLogRecord] = []

        if mode == "batch":
            token_limit = max_tokens_limit if max_tokens_limit is not None else self.cfg.get("llm.batch_prompt_token_limit", 64000)
            print(f"[*] 大模型调用模式: 批量合并模式 (Batch Mode, Token 上限: {token_limit:,})")
            hooks_map = self.synthesizer.get_or_create_hooks_batch(
                entries=entries,
                use_llm=use_llm,
                record_prompt=show_prompt,
                max_tokens_limit=token_limit
            )
            for i, entry in enumerate(entries, 1):
                hooks = hooks_map.get(entry.log_id, [])
                if entry.template.count("<*>") > 0 and not hooks:
                    print(f"  [⏭️ 跳过未能备好槽位的模板] {entry.template[:60]} -> 上一步 LLM 未产出有效槽位钩子")
                    continue
                try:
                    params = [(h.generate(), h.hook_type) for h in hooks]
                except Exception as hook_err:
                    print(f"  [❌ 槽位代码执行异常，已跳过] {entry.template[:60]} -> {hook_err}")
                    self._drop_broken_slot_hooks(entry)
                    continue
                record = self.aligner.assemble_record(line_id=i, entry=entry, params=params)
                records.append(record)
        else:
            print(f"[*] 大模型调用模式: 单个模板逐条处理模式 (Single Mode, 默认)")
            for i, entry in enumerate(entries, 1):
                try:
                    params = self.synthesizer.synthesize_parameters(
                        entry,
                        use_llm=use_llm,
                        record_prompt=show_prompt
                    )
                except LLMSynthesisError as llm_err:
                    print(f"  [❌ LLM 生成失败，跳过该模板] {entry.template[:60]} -> {llm_err}")
                    continue
                except Exception as hook_err:
                    print(f"  [❌ 槽位代码执行异常，已跳过] {entry.template[:60]} -> {hook_err}")
                    self._drop_broken_slot_hooks(entry)
                    continue
                record = self.aligner.assemble_record(line_id=i, entry=entry, params=params)
                records.append(record)

        final_hooks_count = self.db.get_hook_stats().get("total_bound_hooks", 0)
        newly_learned = final_hooks_count - initial_hooks_count
        print(f"[+] 参数生成完毕: 知识库当前累计持有 {final_hooks_count} 个持久化槽位函数钩子 (本次新学习持久化: {newly_learned} 个)")

        # 3. 若开启 show_prompt，保存 prompt 留档
        if show_prompt and prompt_dir:
            saved_prompts = self.synthesizer.save_recorded_prompts(prompt_dir)
            print(f"[+] 提示词留档完成: 共保存 {len(saved_prompts)-1} 份 Prompt 至 {prompt_dir} (含 index.md)")

        # 4. 进行数据完整性自洽校验
        self._validate_records(records)
        return records

    def build_normal_distributed(
        self,
        n_templates: int,
        n_generated: int,
        repo: Optional[str] = None,
        use_llm: bool = True,
        show_prompt: bool = False,
        prompt_dir: Optional[str] = None,
        sigma_ratio: Optional[float] = None,
        mode: str = "single",
        max_tokens_limit: Optional[int] = None,
        repo_name: Optional[str] = None,
        unset_only: bool = False
    ) -> List[SyntheticLogRecord]:
        """
        基于正态分布的自增益基准生成模式：
        1. 必须入参：n_templates (随机从库中挑选的模板条数) 与 n_generated (拟生成的 log 总行数)；
        2. 各模板生成的日志行数满足均值为 n_generated / n_templates 的离散正态分布；
        3. 对每个模板检查持久化槽位钩子：钩子齐全则 0 开销直接批量生成；缺失则调用大模型分析入库后生成；
        4. 支持 mode='single' (单个逐条处理，默认) 与 mode='batch' (批量合并请求，上限 64k tokens)。
        """
        actual_sigma_ratio = sigma_ratio if sigma_ratio is not None else self.cfg.get("benchmark.normal_distribution.sigma_ratio", 0.3)
        actual_tokens_limit = max_tokens_limit if max_tokens_limit is not None else self.cfg.get("llm.batch_prompt_token_limit", 64000)
        if n_templates <= 0:
            raise ValueError(f"n_templates 必须为正整数 (当前: {n_templates})")
        if n_generated < n_templates:
            raise ValueError(f"n_generated ({n_generated}) 必须大于等于 n_templates ({n_templates})，以保证每个模板至少分配到 1 条日志。")

        print(f"\n=======================================================")
        print(f"[*] 启动基于正态分布的基准日志生成引擎:")
        repo_display = repo if repo else "全库多源混合 (All Repos)"
        print(f"    • 目标开源仓库范围             : {repo_display}")
        print(f"    • 仓库名称模糊匹配 (repo-name)  : {repo_name if repo_name else '(关闭)'}")
        print(f"    • 仅抽未填槽位模板 (unset)      : {'是' if unset_only else '否'}")
        print(f"    • 随机抽取模板数 (n_templates) : {n_templates}")
        print(f"    • 目标生成总行数 (n_generated) : {n_generated}")
        print(f"    • 期望均值行数 (Mean per tmpl) : {n_generated / n_templates:.2f} 行")
        print(f"    • 大模型生成钩子 (use_llm)     : {'已启用 (按需学习)' if use_llm else '已禁用 (纯规则兜底)'}")
        print(f"    • 请求驱动模式 (Mode)           : {'批量合并请求 (Batch, 64k Token上限)' if mode == 'batch' else '单个模板逐条处理 (Single, 默认)'}")
        print(f"=======================================================")

        # 1. 随机从数据库中抽取 n_templates 个不重复的模板
        sampled_entries = self.db.sample_random_entries(n_templates=n_templates, repo=repo, repo_name=repo_name, unset_only=unset_only)
        actual_templates = len(sampled_entries)
        if actual_templates < n_templates:
            print(f"[!] 警告: 库中满足条件的模板数 ({actual_templates}) 少于请求数 ({n_templates})，将以 {actual_templates} 为准。")
            n_templates = actual_templates

        # 2. 生成严格求和等于 n_generated 的正态分布离散行数序列
        mu = n_generated / n_templates
        sigma = max(1.0, mu * actual_sigma_ratio)

        raw = np.random.normal(loc=mu, scale=sigma, size=n_templates)
        raw = np.maximum(raw, 1.0)
        counts = np.round(raw / np.sum(raw) * n_generated).astype(int)
        counts = np.maximum(counts, 1)

        diff = n_generated - int(np.sum(counts))
        while diff != 0:
            if diff > 0:
                idx = int(np.random.randint(0, n_templates))
                counts[idx] += 1
                diff -= 1
            else:
                candidates = np.where(counts > 1)[0]
                if len(candidates) == 0:
                    break
                idx = int(np.random.choice(candidates))
                counts[idx] -= 1
                diff += 1

        print(f"[+] 正态分布分配完成: Sum={np.sum(counts)}, Mean={np.mean(counts):.2f}, Std={np.std(counts):.2f}, Min={min(counts)}, Max={max(counts)}")

        initial_hooks_count = self.db.get_hook_stats().get("total_bound_hooks", 0)

        records: List[SyntheticLogRecord] = []
        global_line_id = 1

        # 3. 区分单条模式 vs 批量模式进行槽位钩子获取与装配
        if mode == "batch":
            print(f"[*] 执行批量模式: 集中预检与批量生成持久化钩子 (Token上限: {actual_tokens_limit:,})...")
            hooks_map = self.synthesizer.get_or_create_hooks_batch(
                entries=sampled_entries,
                use_llm=use_llm,
                record_prompt=show_prompt,
                max_tokens_limit=actual_tokens_limit
            )

            print("\n[*] 开始装配并生成各模板日志行:")
            for idx, (entry, count_for_tmpl) in enumerate(zip(sampled_entries, counts), 1):
                hooks = hooks_map.get(entry.log_id, [])
                tmpl_preview = (entry.template[:60] + "...") if len(entry.template) > 60 else entry.template
                slot_c = entry.template.count("<*>")
                print(f"  [{idx:02d}/{n_templates:02d}] 模板: {tmpl_preview} | 槽位数: {slot_c} | 计划生成: {count_for_tmpl} 行")

                if slot_c > 0 and not hooks:
                    print(f"  [⏭️ 跳过未能备好槽位的模板] {tmpl_preview} -> 上一步 LLM 未产出有效槽位钩子 (计划 {count_for_tmpl} 行被跳过)")
                    continue

                try:
                    saved_records_len = len(records)
                    saved_global_line_id = global_line_id
                    for _ in range(count_for_tmpl):
                        params = [(h.generate(), h.hook_type) for h in hooks]
                        record = self.aligner.assemble_record(
                            line_id=global_line_id,
                            entry=entry,
                            params=params
                        )
                        records.append(record)
                        global_line_id += 1
                except Exception as hook_err:
                    # 回滚该模板已生成的部分日志行，确保坏钩子对应模板整体干净跳过
                    del records[saved_records_len:]
                    global_line_id = saved_global_line_id
                    print(f"  [❌ 槽位代码执行异常，后续生成已跳过] {tmpl_preview} -> {hook_err}")
                    self._drop_broken_slot_hooks(entry)
                    continue

        else:
            print("[*] 执行单条模式: 逐个模板处理并生成日志行 (Single Mode, 默认)...")
            print("\n[*] 开始执行模板钩子解析与日志生成流水线:")
            for idx, (entry, count_for_tmpl) in enumerate(zip(sampled_entries, counts), 1):
                try:
                    hooks = self.synthesizer.get_or_create_hooks(
                        entry,
                        use_llm=use_llm,
                        record_prompt=show_prompt
                    )
                except LLMSynthesisError as llm_err:
                    print(f"  [❌ LLM 生成失败，跳过该模板] {entry.template[:60]} -> {llm_err}")
                    continue

                tmpl_preview = (entry.template[:60] + "...") if len(entry.template) > 60 else entry.template
                slot_c = entry.template.count("<*>")
                print(f"  [{idx:02d}/{n_templates:02d}] 模板: {tmpl_preview} | 槽位数: {slot_c} | 计划生成: {count_for_tmpl} 行")

                try:
                    saved_records_len = len(records)
                    saved_global_line_id = global_line_id
                    for _ in range(count_for_tmpl):
                        params = [(h.generate(), h.hook_type) for h in hooks]
                        record = self.aligner.assemble_record(
                            line_id=global_line_id,
                            entry=entry,
                            params=params
                        )
                        records.append(record)
                        global_line_id += 1
                except Exception as hook_err:
                    # 回滚该模板已生成的部分日志行，并从库中剔除坏钩子
                    del records[saved_records_len:]
                    global_line_id = saved_global_line_id
                    print(f"  [❌ 槽位代码执行异常，后续生成已跳过] {tmpl_preview} -> {hook_err}")
                    self._drop_broken_slot_hooks(entry)
                    continue

        final_hooks_count = self.db.get_hook_stats().get("total_bound_hooks", 0)
        newly_learned = final_hooks_count - initial_hooks_count
        print(f"\n[+] 全量生成完毕: 实际生成总行数 {len(records)}/{n_generated}")
        print(f"    • 库中当前持有持久化钩子总数: {final_hooks_count} (本次新增: {newly_learned} 个)")

        # 4. 若开启 show_prompt，保存 prompt 留档
        if show_prompt and prompt_dir:
            saved_prompts = self.synthesizer.save_recorded_prompts(prompt_dir)
            print(f"[+] 提示词留档完成: 共保存 {len(saved_prompts)-1} 份 Prompt 至 {prompt_dir} (含 index.md)")

        # 5. 自洽性校验
        self._validate_records(records)
        return records

    def build_benchmark(
        self,
        n_templates: int,
        n_generated: int,
        distribution: str = "normal",
        exclude_repos: Optional[List[str]] = None,
        repo: Optional[str] = None,
        repo_name: Optional[str] = None,
        fully_hooked_only: bool = True,
        include_zero_param: bool = False,
        sigma_ratio: Optional[float] = None,
        use_llm: bool = False,
        mode: str = "batch",
        max_tokens_limit: Optional[int] = None,
        show_prompt: bool = False,
        prompt_dir: Optional[str] = None,
    ) -> List[SyntheticLogRecord]:
        """
        LogHub 标准评测基准构建方法：
        1. 筛选模板：从数据库随机抽取指定数量的模板，可限定必须完全填充（fully_hooked_only=True），
           并支持按仓库黑名单排除（exclude_repos）；
        2. 分布模型：支持离散正态分布 (distribution='normal') 与均匀分布 (distribution='uniform')；
        3. 日志生成：根据每个模板已入库的槽位钩子离线高效生成，并执行 100% 自洽性验证；
        4. 记录元数据：为每条日志记录保留其来源仓库 Repo 等 Meta 信息。
        """
        actual_sigma_ratio = sigma_ratio if sigma_ratio is not None else self.cfg.get("benchmark.normal_distribution.sigma_ratio", 0.3)

        if n_templates <= 0:
            raise ValueError(f"n_templates 必须为正整数 (当前: {n_templates})")
        if n_generated < n_templates:
            raise ValueError(f"n_generated ({n_generated}) 必须大于等于 n_templates ({n_templates})，以保证每个模板至少分配到 1 条日志。")

        dist_name = "均匀分布 (Uniform)" if distribution.lower() == "uniform" else "正态分布 (Normal)"

        print(f"\n=======================================================")
        print(f"[*] 启动 LogHub 标准评测基准生成引擎:")
        repo_display = repo if repo else "全库多源混合 (All Repos)"
        print(f"    • 目标开源仓库范围             : {repo_display}")
        print(f"    • 排除仓库列表 (Exclude Repos) : {', '.join(exclude_repos) if exclude_repos else '(无)'}")
        print(f"    • 仅限槽位填充完全模板         : {'是' if fully_hooked_only else '否'}")
        print(f"    • 是否允许包含无参模板         : {'是' if include_zero_param else '否'}")
        print(f"    • 采样分布类型 (Distribution)  : {dist_name}")
        print(f"    • 随机抽取模板数 (n_templates) : {n_templates}")
        print(f"    • 目标生成总行数 (n_generated) : {n_generated}")
        print(f"    • 期望均值行数 (Mean per tmpl) : {n_generated / n_templates:.2f} 行")
        print(f"=======================================================")

        # 1. 随机从数据库中抽取 n_templates 个不重复的完全填充模板 (支持排除仓库)
        sampled_entries = self.db.sample_random_entries(
            n_templates=n_templates,
            repo=repo,
            repo_name=repo_name,
            exclude_repos=exclude_repos,
            fully_hooked_only=fully_hooked_only,
            include_zero_param=include_zero_param
        )
        actual_templates = len(sampled_entries)
        if actual_templates == 0:
            raise ValueError("未能从数据库中抽取出符合条件的模板（请检查 --exclude 参数或仓库是否含有已覆盖模板）。")
        if actual_templates < n_templates:
            print(f"[!] 警告: 库中满足条件的模板数 ({actual_templates}) 少于请求数 ({n_templates})，将以 {actual_templates} 为准。")
            n_templates = actual_templates

        # 2. 根据选定分布模型计算各模板行数分配
        if distribution.lower() == "uniform":
            base = n_generated // n_templates
            rem = n_generated % n_templates
            counts = np.full(n_templates, base, dtype=int)
            if rem > 0:
                extra_indices = np.random.choice(n_templates, size=rem, replace=False)
                counts[extra_indices] += 1
            print(f"[+] 均匀分布分配完成: Sum={np.sum(counts)}, 每模板基准={base} 行, 余数={rem} 行已随机分配, 范围=[{min(counts)}, {max(counts)}]")
        else:
            mu = n_generated / n_templates
            sigma = max(1.0, mu * actual_sigma_ratio)

            raw = np.random.normal(loc=mu, scale=sigma, size=n_templates)
            raw = np.maximum(raw, 1.0)
            counts = np.round(raw / np.sum(raw) * n_generated).astype(int)
            counts = np.maximum(counts, 1)

            diff = n_generated - int(np.sum(counts))
            while diff != 0:
                if diff > 0:
                    idx = int(np.random.randint(0, n_templates))
                    counts[idx] += 1
                    diff -= 1
                else:
                    candidates = np.where(counts > 1)[0]
                    if len(candidates) == 0:
                        break
                    idx = int(np.random.choice(candidates))
                    counts[idx] -= 1
                    diff += 1
            print(f"[+] 正态分布分配完成: Sum={np.sum(counts)}, Mean={np.mean(counts):.2f}, Std={np.std(counts):.2f}, Min={min(counts)}, Max={max(counts)}")

        records: List[SyntheticLogRecord] = []
        global_line_id = 1

        print("\n[*] 开始装配并生成各模板日志行:")
        for idx, (entry, count_for_tmpl) in enumerate(zip(sampled_entries, counts), 1):
            tmpl_preview = (entry.template[:60] + "...") if len(entry.template) > 60 else entry.template
            slot_c = entry.template.count("<*>")
            print(f"  [{idx:02d}/{n_templates:02d}] 来源: {entry.repo:<12s} | 模板: {tmpl_preview} | 槽位数: {slot_c} | 计划生成: {count_for_tmpl} 行")

            hooks = []
            if slot_c > 0:
                try:
                    hooks = self.synthesizer.get_or_create_hooks(
                        entry,
                        use_llm=use_llm,
                        record_prompt=show_prompt
                    )
                except Exception as e:
                    print(f"  [❌ 获取槽位钩子异常，跳过] {tmpl_preview} -> {e}")
                    continue

                if not hooks or len(hooks) < slot_c:
                    print(f"  [⏭️ 跳过未完全填充的模板] {tmpl_preview} -> 实际钩子数 ({len(hooks)}) 小于槽位数 ({slot_c})")
                    continue

            try:
                saved_records_len = len(records)
                saved_global_line_id = global_line_id
                for _ in range(count_for_tmpl):
                    params = [(h.generate(), h.hook_type) for h in hooks]
                    record = self.aligner.assemble_record(
                        line_id=global_line_id,
                        entry=entry,
                        params=params
                    )
                    records.append(record)
                    global_line_id += 1
            except Exception as hook_err:
                del records[saved_records_len:]
                global_line_id = saved_global_line_id
                print(f"  [❌ 槽位代码执行异常，后续生成已跳过] {tmpl_preview} -> {hook_err}")
                self._drop_broken_slot_hooks(entry)
                continue

        print(f"\n[+] 全量生成完毕: 实际生成总行数 {len(records)}/{n_generated}")
        print(f"    • 涉及开源仓库数: {len(set(r.repo for r in records))}")

        # 自洽性校验
        self._validate_records(records)
        return records

    def export(
        self,
        records: List[SyntheticLogRecord],
        dataset_name: str,
        output_dir: Optional[str] = None,
        include_repo_in_structured: bool = True
    ) -> Dict[str, str]:
        """
        导出数据集为 LogHub 标准结构化 CSV、细粒度 Detail CSV、细粒度 Detail JSON 与纯原始日志文件。
        两类 CSV 均包含 Repo Meta 信息列，标明产生该模板的来源仓库。
        """
        target_output_dir = output_dir or self.cfg.get("storage.output_dir", "output")
        os.makedirs(target_output_dir, exist_ok=True)
        output_dir = target_output_dir
        csv_path = os.path.join(output_dir, f"{dataset_name}_structured.csv")
        detail_csv_path = os.path.join(output_dir, f"{dataset_name}_detail.csv")
        log_path = os.path.join(output_dir, f"{dataset_name}.log")
        json_path = os.path.join(output_dir, f"{dataset_name}_detail.json")

        fieldnames = ["LineId", "Date", "Time", "Level", "Component", "Content", "EventId", "EventTemplate", "ParameterList"]
        if include_repo_in_structured:
            fieldnames.append("Repo")

        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for r in records:
                writer.writerow(r.to_loghub_row(include_repo=include_repo_in_structured))

        detail_fieldnames = [
            "LineId", "Repo", "Date", "Time", "Level", "Component", "Content",
            "EventId", "EventTemplate", "ParameterList", "ParameterSpans", "SourceLogId", "RawLog"
        ]
        with open(detail_csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=detail_fieldnames)
            writer.writeheader()
            for r in records:
                writer.writerow(r.to_detail_row())

        with open(log_path, "w", encoding="utf-8") as f:
            for r in records:
                f.write(r.raw_log + "\n")

        with open(json_path, "w", encoding="utf-8") as f:
            json.dump([r.to_dict() for r in records], f, ensure_ascii=False, indent=2)

        print(f"[+] 数据集导出成功:")
        print(f"    - 标准结构化金标 CSV (含 Repo Meta 列): {csv_path}")
        print(f"    - 细粒度 Detail CSV (含 Repo Meta 列) : {detail_csv_path}")
        print(f"    - 原始输入日志文件 (Raw Log)           : {log_path}")
        print(f"    - 细粒度 Span 实体集 (JSON)            : {json_path}")

        return {
            "csv_path": csv_path,
            "detail_csv_path": detail_csv_path,
            "log_path": log_path,
            "json_path": json_path
        }

    def _validate_records(self, records: List[SyntheticLogRecord]):
        """
        自洽性验证：确保每一个生成的 Content 在将变量替换为 <*> 后能 100% 还原为 EventTemplate。
        """
        mismatches = 0
        for r in records:
            restored = r.content
            for span in reversed(r.parameter_spans):
                restored = restored[:span["start"]] + "<*>" + restored[span["end"]:]
            if restored != r.event_template:
                mismatches += 1

        if mismatches > 0:
            print(f"[!] 警告: 存在 {mismatches} 条记录未能完全自洽对齐。")
        else:
            print(f"[+] 数据集自洽性校验通过: {len(records)}/{len(records)} (100% Exact Oracle Match)")
