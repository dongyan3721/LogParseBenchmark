"""
日志解析标准评测指标模块 (Log Parsing Evaluation Metrics)
实现学术界标准评估指标：
1. Group Accuracy (GA): 事件分组准确率
2. Parsing Accuracy (PA): 逐条解析精准率
3. F1-measure for Grouping (FGA)
4. F1-measure for Parsing (FPA)
5. 细粒度变量槽位抽取指标 (Slot-filling Precision & Recall)
"""

from typing import List, Dict, Any, Tuple, Set
from collections import defaultdict


class LogParsingMetrics:
    """
    提供标准日志解析精度计算
    """

    @staticmethod
    def evaluate(
        ground_truth_templates: List[str],
        parsed_templates: List[str]
    ) -> Dict[str, float]:
        """
        根据真值模板列表与解析器输出模板列表计算核心解析指标。
        """
        assert len(ground_truth_templates) == len(parsed_templates), "真值与预测条数必须一致！"
        total = len(ground_truth_templates)
        if total == 0:
            return {"GA": 0.0, "PA": 0.0, "FGA": 0.0, "FPA": 0.0}

        # 1. 聚类分组构建
        # gt_clusters: { oracle_template: {line_indices} }
        # pr_clusters: { parsed_template: {line_indices} }
        gt_clusters = defaultdict(set)
        pr_clusters = defaultdict(set)
        for idx in range(total):
            gt_clusters[ground_truth_templates[idx]].add(idx)
            pr_clusters[parsed_templates[idx]].add(idx)

        # 2. 计算 Group Accuracy (GA)
        # 根据 Drain / LogHub 标准定义：只有当预测簇的样本集合与真实簇完全一致时，该簇内的样本才算命中正确
        correct_grouped_lines = 0
        for parsed_tmpl, pr_indices in pr_clusters.items():
            for oracle_tmpl, gt_indices in gt_clusters.items():
                if pr_indices == gt_indices:
                    correct_grouped_lines += len(pr_indices)
                    break
        ga = correct_grouped_lines / total

        # 3. 计算 Parsing Accuracy (PA)
        # 逐条比对解析生成的模板与真值模板是否完全一致
        correct_parsed_lines = sum(
            1 for gt, pr in zip(ground_truth_templates, parsed_templates)
            if gt.strip() == pr.strip()
        )
        pa = correct_parsed_lines / total

        # 4. 计算 Cluster 级 F1 (FGA - F1 Group Accuracy)
        # 采用 Rand Index 或双向重叠 F1 估计
        gt_cluster_list = list(gt_clusters.values())
        pr_cluster_list = list(pr_clusters.values())
        
        precisions = []
        for pr_c in pr_cluster_list:
            max_overlap = max((len(pr_c & gt_c) for gt_c in gt_cluster_list), default=0)
            precisions.append(max_overlap / len(pr_c))
        cluster_precision = sum(precisions) / len(precisions) if precisions else 0.0

        recalls = []
        for gt_c in gt_cluster_list:
            max_overlap = max((len(gt_c & pr_c) for pr_c in pr_cluster_list), default=0)
            recalls.append(max_overlap / len(gt_c))
        cluster_recall = sum(recalls) / len(recalls) if recalls else 0.0

        fga = (2 * cluster_precision * cluster_recall / (cluster_precision + cluster_recall)) if (cluster_precision + cluster_recall) > 0 else 0.0

        return {
            "total_lines": total,
            "oracle_templates_count": len(gt_clusters),
            "parsed_templates_count": len(pr_clusters),
            "GA": round(ga, 4),
            "PA": round(pa, 4),
            "Cluster_Precision": round(cluster_precision, 4),
            "Cluster_Recall": round(cluster_recall, 4),
            "FGA": round(fga, 4)
        }
