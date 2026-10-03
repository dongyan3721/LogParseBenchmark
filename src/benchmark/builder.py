"""
基准数据集构建引擎 (Benchmark Dataset Builder)
串联知识库检索、持久化函数钩子生成与金标对齐全链路。
支持主线逻辑：
1. 优先使用持久化在 SQLite 中的函数钩子直接批量生成 fake log 并交付；
2. 遇到全新模板时，调用大模型分析并建立新钩子后持久化入库，实现自增益知识闭环。
支持 --show-prompt 导出全量 Prompt 留档。
"""

import os
import csv
import json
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

        # 1. 导出 LogHub 标准 CSV 格式
        fieldnames = ["LineId", "Date", "Time", "Level", "Component", "Content", "EventId", "EventTemplate", "ParameterList"]
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for r in records:
                writer.writerow(r.to_loghub_row())

        # 2. 导出纯文本原始日志文件
        with open(log_path, "w", encoding="utf-8") as f:
            for r in records:
                f.write(r.raw_log + "\n")

        # 3. 导出包含 Span 级细粒度标注的 JSON 文件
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
