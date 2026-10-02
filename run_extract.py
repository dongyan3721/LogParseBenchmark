"""
日志提取与知识库入库入口脚本
用法示例：
    /opt/miniconda3/envs/torchdl/bin/python run_extract.py --repo zookeeper
    /opt/miniconda3/envs/torchdl/bin/python run_extract.py --all
"""

import os
import sys
import argparse
import time

# 将当前根目录添加到模块搜索路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.extractor.java_extractor import JavaLogExtractor
from src.storage.db import KnowledgeBaseDB


def run_extraction(target_repo: str, db: KnowledgeBaseDB):
    repo_path = os.path.join("repos", target_repo)
    if not os.path.exists(repo_path):
        print(f"[-] 目标仓库目录不存在: {repo_path}")
        return

    print(f"\n==================================================")
    print(f"[*] 开始扫描仓库: {target_repo} ({repo_path})")
    print(f"==================================================")

    t0 = time.time()
    extractor = JavaLogExtractor(repo_name=target_repo, repo_path=repo_path)
    entries = extractor.extract_repo()
    extract_time = time.time() - t0

    print(f"[+] 提取完成！耗时: {extract_time:.2f} 秒，提取到 {len(entries)} 条日志")

    if entries:
        t1 = time.time()
        inserted = db.insert_batch(entries)
        save_time = time.time() - t1
        print(f"[+] 成功写入 SQLite 数据库 ({db.db_path})！写入: {inserted} 条，耗时: {save_time:.2f} 秒")


def main():
    parser = argparse.ArgumentParser(description="LogParseBenchmark 日志知识库提取工具")
    parser.add_argument("--repo", type=str, default="zookeeper", help="指定要提取的仓库名称 (例如 zookeeper, kafka)")
    parser.add_argument("--all", action="store_true", help="提取 repos 目录下的所有仓库")
    parser.add_argument("--db", type=str, default="data/knowledge_base.db", help="SQLite 数据库输出路径")
    parser.add_argument("--jsonl", type=str, default="data/knowledge_base.jsonl", help="JSONL 导出路径")
    args = parser.parse_args()

    db = KnowledgeBaseDB(db_path=args.db)

    if args.all:
        repos_dir = "repos"
        for item in sorted(os.listdir(repos_dir)):
            full_path = os.path.join(repos_dir, item)
            if os.path.isdir(full_path):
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
    print("------------------------------------------------\n")


if __name__ == "__main__":
    main()
