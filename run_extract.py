"""
多语言日志提取与知识库入库入口脚本
支持自动根据仓库源文件类型路由到对应的语言提取器：
- Java/Scala 仓库 (ZooKeeper, Kafka 等) -> JavaLogExtractor
- Go 语言仓库 (Kubernetes, MinIO 等) -> GoLogExtractor

用法示例：
    # 提取单个指定仓库
    /opt/miniconda3/envs/torchdl/bin/python run_extract.py --repo kafka
    /opt/miniconda3/envs/torchdl/bin/python run_extract.py --repo minio
    /opt/miniconda3/envs/torchdl/bin/python run_extract.py --repo kubernetes

    # 提取 repos 目录下的所有开源仓库
    /opt/miniconda3/envs/torchdl/bin/python run_extract.py --all
"""

import os
import sys
import argparse
import time

# 将当前根目录添加到模块搜索路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.extractor.java_extractor import JavaLogExtractor
from src.extractor.go_extractor import GoLogExtractor
from src.storage.db import KnowledgeBaseDB


def run_extraction(target_repo: str, db: KnowledgeBaseDB):
    repo_path = os.path.join("repos", target_repo)
    if not os.path.exists(repo_path):
        print(f"[-] 目标仓库目录不存在: {repo_path}")
        return

    print(f"\n==================================================")
    print(f"[*] 开始扫描仓库: {target_repo} ({repo_path})")
    print(f"==================================================")

    # 自动探测仓库内的主要源文件类型
    has_java = False
    has_go = False
    for root, dirs, files in os.walk(repo_path):
        if "vendor" in dirs:
            dirs.remove("vendor")
        if "third_party" in dirs:
            dirs.remove("third_party")
        for f in files:
            if f.endswith(".java"):
                has_java = True
            elif f.endswith(".go") and not f.endswith("_test.go"):
                has_go = True
            if has_java and has_go:
                break
        if has_java and has_go:
            break

    entries = []
    t0 = time.time()

    if has_java:
        print(f"[*] 检测到 Java 代码，启动 JavaLogExtractor 扫描...")
        java_ext = JavaLogExtractor(repo_name=target_repo, repo_path=repo_path)
        j_entries = java_ext.extract_repo()
        entries.extend(j_entries)

    if has_go:
        print(f"[*] 检测到 Go 代码，启动 GoLogExtractor 扫描...")
        go_ext = GoLogExtractor(repo_name=target_repo, repo_path=repo_path)
        g_entries = go_ext.extract_repo()
        entries.extend(g_entries)

    extract_time = time.time() - t0
    print(f"[+] 仓库 [{target_repo}] 提取完成！总耗时: {extract_time:.2f} 秒，共提取到 {len(entries)} 条日志")

    if entries:
        t1 = time.time()
        inserted = db.insert_batch(entries)
        save_time = time.time() - t1
        print(f"[+] 成功写入 SQLite 数据库 ({db.db_path})！写入/更新: {inserted} 条，耗时: {save_time:.2f} 秒")


def main():
    parser = argparse.ArgumentParser(description="LogParseBenchmark 多语言日志知识库提取工具")
    parser.add_argument("--repo", type=str, default="zookeeper", help="指定要提取的仓库名称 (例如 zookeeper, kafka, minio, kubernetes)")
    parser.add_argument("--all", action="store_true", help="自动提取 repos 目录下的所有仓库")
    parser.add_argument("--db", type=str, default="data/knowledge_base.db", help="SQLite 数据库输出路径")
    parser.add_argument("--jsonl", type=str, default="data/knowledge_base.jsonl", help="JSONL 导出路径")
    args = parser.parse_args()

    db = KnowledgeBaseDB(db_path=args.db)

    if args.all:
        repos_dir = "repos"
        for item in sorted(os.listdir(repos_dir)):
            full_path = os.path.join(repos_dir, item)
            if os.path.isdir(full_path) and not item.startswith("."):
                run_extraction(item, db)
    else:
        run_extraction(args.repo, db)

    # 导出全量 JSONL
    exported = db.export_to_jsonl(args.jsonl)
    print(f"\n[+] 全量数据已同步导出至 JSONL 文件: {args.jsonl} (共 {exported} 条记录)")

    # 打印数据库总体统计
    stats = db.get_stats()
    print("\n---------------- 知识库统计汇总 ----------------")
    print(f"总日志条目数: {stats['total_entries']}")
    print(f"按仓库分布  : {stats['by_repo']}")
    print(f"按级别分布  : {stats['by_level']}")
    print(f"持久化钩子总数: {stats['total_bound_hooks']}")
    print(f"钩子按仓库分布: {stats['hooks_by_repo']}")
    print("------------------------------------------------\n")


if __name__ == "__main__":
    main()
