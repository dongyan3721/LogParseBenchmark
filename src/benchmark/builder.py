"""
基准数据集构建引擎 (Benchmark Dataset Builder)
串联知识库检索、持久化函数钩子生成与金标对齐全链路。
支持两大生成模式：
1. 意图驱动检索生成模式 (build)
2. 模板量 (n_templates) 与日志行数 (n_generated) 正态分布随机抽样生成模式 (build_normal_distributed)
"""

import os
import csv
import json
import numpy as np
from typing import List, Dict, Any, Optional
from src.retriever.searcher import LogRetriever
from src.generator.llm_synthesizer import LLMParamSynthesizer
from src.generator.aligner import LogAligner, SyntheticLogRecord
from src.storage.db import KnowledgeBaseDB


class BenchmarkBuilder:
    """
    负责端到端构建、校验与导出标准日志基准数据集。
    """

    def __init__(
        self,
        db_path: str = "data/knowledge_base.db",
        env_path: str = ".env"
    ):
        self.db = KnowledgeBaseDB(db_path=db_path)
        self.retriever = LogRetriever(db=self.db)
        self.synthesizer = LLMParamSynthesizer(db=self.db, env_path=env_path)
        self.aligner = LogAligner()

    def build(
        self,
        query: str,
        repo: str = "zookeeper",
        count: int = 100,
        use_llm: bool = False,
        enable_workload_balance: bool = True,
        show_prompt: bool = False,
        prompt_dir: Optional[str] = None
    ) -> List[SyntheticLogRecord]:
        """
        根据自然语言意图检索条目并全自动合成对齐金标数据集。
        """
        print(f"[*] 正在为查询意图检索日志原型: '{query}' (目标数量: {count}, 仓库: {repo})...")
        
        # 1. 分层工作负载检索候选条目
        entries = self.retriever.retrieve_for_intent(
            intent_query=query,
            repo=repo,
            target_count=count,
            enable_workload_balance=enable_workload_balance
        )
        print(f"[+] 检索完成，已获取 {len(entries)} 条候选日志模板，开始动态执行函数钩子对齐生成...")

        initial_hooks_count = self.db.get_hook_stats().get("total_bound_hooks", 0)

        # 2. 逐条生成具体参数并装配为完整金标记录
        records: List[SyntheticLogRecord] = []
        for i, entry in enumerate(entries, 1):
            params = self.synthesizer.synthesize_parameters(
                entry,
                use_llm=use_llm,
                record_prompt=show_prompt
            )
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
        repo: str = "zookeeper",
        use_llm: bool = True,
        show_prompt: bool = False,
        prompt_dir: Optional[str] = None,
        sigma_ratio: float = 0.3
    ) -> List[SyntheticLogRecord]:
        """
        基于正态分布的自增益基准生成模式：
        1. 必须入参：n_templates (随机从库中挑选的模板条数) 与 n_generated (拟生成的 log 总行数)；
        2. 各模板生成的日志行数满足均值为 n_generated / n_templates 的离散正态分布；
        3. 对每个模板检查持久化槽位钩子：钩子齐全则 0 开销直接批量生成；缺失则调用大模型分析入库后生成。
        """
        if n_templates <= 0:
            raise ValueError(f"n_templates 必须为正整数 (当前: {n_templates})")
        if n_generated < n_templates:
            raise ValueError(f"n_generated ({n_generated}) 必须大于等于 n_templates ({n_templates})，以保证每个模板至少分配到 1 条日志。")

        print(f"\n=======================================================")
        print(f"[*] 启动基于正态分布的基准日志生成引擎:")
        print(f"    • 随机抽取模板数 (n_templates) : {n_templates}")
        print(f"    • 目标生成总行数 (n_generated) : {n_generated}")
        print(f"    • 期望均值行数 (Mean per tmpl) : {n_generated / n_templates:.2f} 行")
        print(f"    • 大模型生成钩子 (use_llm)     : {'已启用 (按需学习)' if use_llm else '已禁用 (纯规则兜底)'}")
        print(f"=======================================================")

        # 1. 随机从数据库中抽取 n_templates 个不重复的模板
        sampled_entries = self.db.sample_random_entries(n_templates=n_templates, repo=repo)
        actual_templates = len(sampled_entries)
        if actual_templates < n_templates:
            print(f"[!] 警告: 库中满足条件的模板数 ({actual_templates}) 少于请求数 ({n_templates})，将以 {actual_templates} 为准。")
            n_templates = actual_templates

        # 2. 生成严格求和等于 n_generated 的正态分布离散行数序列
        mu = n_generated / n_templates
        sigma = max(1.0, mu * sigma_ratio)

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

        # 3. 逐个模板处理：判断钩子完整性 -> 缺失调 LLM 学习并持久化 -> 批量产出指定行数
        records: List[SyntheticLogRecord] = []
        global_line_id = 1

        print("\n[*] 开始执行模板钩子解析与日志生成流水线:")
        for idx, (entry, count_for_tmpl) in enumerate(zip(sampled_entries, counts), 1):
            # 获取或动态创建该模板各个槽位的函数钩子
            hooks = self.synthesizer.get_or_create_hooks(
                entry,
                use_llm=use_llm,
                record_prompt=show_prompt
            )

            # 打印当前模板分配情况
            tmpl_preview = (entry.template[:60] + "...") if len(entry.template) > 60 else entry.template
            print(f"  [{idx:02d}/{n_templates:02d}] 模板: {tmpl_preview} | 槽位数: {entry.param_count} | 计划生成: {count_for_tmpl} 行")

            # 循环生成该模板分配的 count_for_tmpl 条互不相同的具体真实日志
            for _ in range(count_for_tmpl):
                # 每次执行钩子函数均产出崭新的随机实体值
                params = [(h.generate(), h.hook_type) for h in hooks]
                record = self.aligner.assemble_record(
                    line_id=global_line_id,
                    entry=entry,
                    params=params
                )
                records.append(record)
                global_line_id += 1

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

    def export(
        self,
        records: List[SyntheticLogRecord],
        dataset_name: str,
        output_dir: str = "output"
    ) -> Dict[str, str]:
        """
        导出数据集为 LogHub 标准结构化 CSV 与纯原始日志文件。
        """
        os.makedirs(output_dir, exist_ok=True)
        csv_path = os.path.join(output_dir, f"{dataset_name}_structured.csv")
        log_path = os.path.join(output_dir, f"{dataset_name}.log")
        json_path = os.path.join(output_dir, f"{dataset_name}_detail.json")

        fieldnames = ["LineId", "Date", "Time", "Level", "Component", "Content", "EventId", "EventTemplate", "ParameterList"]
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for r in records:
                writer.writerow(r.to_loghub_row())

        with open(log_path, "w", encoding="utf-8") as f:
            for r in records:
                f.write(r.raw_log + "\n")

        with open(json_path, "w", encoding="utf-8") as f:
            json.dump([r.to_dict() for r in records], f, ensure_ascii=False, indent=2)

        print(f"[+] 数据集导出成功:")
        print(f"    - 标准结构化金标 CSV: {csv_path}")
        print(f"    - 原始输入日志文件  : {log_path}")
        print(f"    - 细粒度 Span 实体集 : {json_path}")

        return {
            "csv_path": csv_path,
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
