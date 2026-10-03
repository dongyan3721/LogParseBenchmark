"""
评测比对与评估报告运行器 (Evaluation Runner)
负责读取标准基准数据集 CSV，驱动 Drain 解析器进行流式解析，
与数据集权威 Oracle 金标进行对齐比对，输出详细的精度指标评估报告。
"""

import csv
import os
from typing import Dict, Any, List, Optional
from src.evaluator.drain_parser import DrainParser
from src.evaluator.metrics import LogParsingMetrics


from src.config import get_config


class EvaluationRunner:
    """
    负责执行解析器 Baseline 评测并生成报告
    """

    def __init__(
        self,
        depth: Optional[int] = None,
        similarity_threshold: Optional[float] = None,
        config_path: Optional[str] = None
    ):
        self.cfg = get_config(config_path)
        self.depth = depth if depth is not None else self.cfg.get("evaluator.drain.depth", 4)
        self.st = similarity_threshold if similarity_threshold is not None else self.cfg.get("evaluator.drain.similarity_threshold", 0.5)

    def evaluate_csv(self, csv_path: str) -> Dict[str, Any]:
        """
        加载 LogHub 格式的基准 CSV 文件，执行解析与真值评测。
        """
        if not os.path.exists(csv_path):
            raise FileNotFoundError(f"找不到基准文件: {csv_path}")

        contents = []
        oracles = []

        with open(csv_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                contents.append(row["Content"])
                oracles.append(row["EventTemplate"])

        print(f"[*] 已加载基准数据: {len(contents)} 行日志，来自 {csv_path}")
        print(f"[*] 启动 Drain 标杆解析器 (depth={self.depth}, st={self.st})...")

        parser = DrainParser(depth=self.depth, similarity_threshold=self.st)
        parsed_templates = parser.parse_dataset(contents)

        print("[+] Drain 解析完成，正在计算学术界标准指标 (GA, PA, FGA)...")
        metrics = LogParsingMetrics.evaluate(
            ground_truth_templates=oracles,
            parsed_templates=parsed_templates
        )

        self._print_report(csv_path, metrics)
        return metrics

    def _print_report(self, csv_path: str, metrics: Dict[str, Any]):
        """输出可视化评测报告"""
        print("\n=======================================================")
        print("           LogParseBenchmark 基准评测报告              ")
        print("=======================================================")
        print(f"测试数据集文件 : {csv_path}")
        print(f"评测日志总行数 : {metrics['total_lines']}")
        print(f"权威真值模板数 : {metrics['oracle_templates_count']}")
        print(f"解析器预测模板 : {metrics['parsed_templates_count']}")
        print("-------------------------------------------------------")
        print(f"• 分组准确率 (Group Accuracy, GA)   : {metrics['GA'] * 100:.2f}%")
        print(f"• 解析准确率 (Parsing Accuracy, PA) : {metrics['PA'] * 100:.2f}%")
        print(f"• 簇重叠精确率 (Cluster Precision) : {metrics['Cluster_Precision'] * 100:.2f}%")
        print(f"• 簇重叠召回率 (Cluster Recall)    : {metrics['Cluster_Recall'] * 100:.2f}%")
        print(f"• 分组 F1 分数 (FGA)               : {metrics['FGA'] * 100:.2f}%")
        print("=======================================================\n")
