"""
Drain 日志解析器实现 (Drain Log Parser)
基于固定深度树 (Fixed-depth Tree) 的经典在线流式日志解析算法实现，
遵循 Pinjia He 等人发表于 ICWS 2017 的经典论文算法，作为本基准系统的核心对标 Baseline。
"""

import re
from typing import List, Dict, Any, Optional, Tuple


class LogCluster:
    """代表一个已聚类的日志模板簇"""
    def __init__(self, log_template: List[str], log_id: int):
        self.log_template = log_template
        self.log_ids = [log_id]


class Node:
    """前缀搜索树节点"""
    def __init__(self, depth: int = 1, digit_or_token: Optional[str] = None):
        self.depth = depth
        self.digit_or_token = digit_or_token
        self.children: Dict[str, Node] = {}
        self.clusters: List[LogCluster] = []


class DrainParser:
    """
    基于固定深度树的 Drain 日志解析器
    """

    def __init__(
        self,
        depth: int = 4,
        similarity_threshold: float = 0.5,
        max_children: int = 100
    ):
        self.depth = depth - 2  # 实际树节点层级
        self.st = similarity_threshold
        self.max_children = max_children
        self.root = Node()

    def parse_log(self, content: str, log_id: int) -> str:
        """
        输入单条日志 content，返回其解析后的模板字符串。
        """
        tokens = [t for t in re.split(r'\s+', content.strip()) if t]
        if not tokens:
            return ""

        matched_cluster = self._tree_search(self.root, tokens)

        if matched_cluster is None:
            # 未命中任何现有簇，创建新簇并插入树
            new_cluster = LogCluster(log_template=list(tokens), log_id=log_id)
            self._add_seq_to_tree(self.root, new_cluster)
            return " ".join(new_cluster.log_template)
        else:
            # 命中现有簇，更新模板（将产生分歧的词元泛化为 <*>）
            updated_template = self._create_template(tokens, matched_cluster.log_template)
            matched_cluster.log_template = updated_template
            matched_cluster.log_ids.append(log_id)
            return " ".join(matched_cluster.log_template)

    def parse_dataset(self, contents: List[str]) -> List[str]:
        """
        批量解析日志列表，返回对应的解析模板列表。
        """
        parsed_templates = []
        for i, c in enumerate(contents, 1):
            tmpl = self.parse_log(c, log_id=i)
            parsed_templates.append(tmpl)
        return parsed_templates

    def _tree_search(self, root: Node, seq: List[str]) -> Optional[LogCluster]:
        seq_len = str(len(seq))
        if seq_len not in root.children:
            return None

        parent_node = root.children[seq_len]
        current_depth = 1

        for token in seq:
            if current_depth >= self.depth or current_depth > len(seq):
                break

            if token in parent_node.children:
                parent_node = parent_node.children[token]
            elif "<*>" in parent_node.children:
                parent_node = parent_node.children["<*>"]
            else:
                return None
            current_depth += 1

        # 在候选叶节点中搜索相似度最高的簇
        return self._fast_match(parent_node.clusters, seq)

    def _add_seq_to_tree(self, root: Node, cluster: LogCluster):
        seq = cluster.log_template
        seq_len = str(len(seq))

        if seq_len not in root.children:
            root.children[seq_len] = Node(depth=1, digit_or_token=seq_len)
        parent_node = root.children[seq_len]

        current_depth = 1
        for token in seq:
            if current_depth >= self.depth or current_depth > len(seq):
                break

            # 若包含数字则归纳为通配分支以优化深度
            token_key = "<*>" if any(c.isdigit() for c in token) else token

            if token_key not in parent_node.children:
                if len(parent_node.children) >= self.max_children:
                    token_key = "<*>"
                if token_key not in parent_node.children:
                    parent_node.children[token_key] = Node(depth=current_depth + 1, digit_or_token=token_key)

            parent_node = parent_node.children[token_key]
            current_depth += 1

        parent_node.clusters.append(cluster)

    def _fast_match(self, cluster_list: List[LogCluster], seq: List[str]) -> Optional[LogCluster]:
        max_sim = -1.0
        best_cluster = None

        for cluster in cluster_list:
            sim, param_count = self._seq_distance(cluster.log_template, seq)
            if sim > max_sim:
                max_sim = sim
                best_cluster = cluster

        if max_sim >= self.st:
            return best_cluster
        return None

    def _seq_distance(self, seq1: List[str], seq2: List[str]) -> Tuple[float, int]:
        if len(seq1) != len(seq2):
            return 0.0, 0

        sim_tokens = 0
        param_count = 0
        for token1, token2 in zip(seq1, seq2):
            if token1 == "<*>":
                param_count += 1
                continue
            if token1 == token2:
                sim_tokens += 1

        ret_sim = sim_tokens / len(seq1)
        return ret_sim, param_count

    def _create_template(self, seq1: List[str], seq2: List[str]) -> List[str]:
        ret = []
        for token1, token2 in zip(seq1, seq2):
            if token1 == token2:
                ret.append(token1)
            else:
                ret.append("<*>")
        return ret
