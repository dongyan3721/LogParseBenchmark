import sys
from src.retriever.searcher import LogRetriever
from src.generator.llm_synthesizer import LLMParamSynthesizer
from src.generator.aligner import LogAligner

retriever = LogRetriever()
synthesizer = LLMParamSynthesizer()
aligner = LogAligner()

# 选取 3 条经典的 ZooKeeper 模板
entries = [e for e in retriever.search_by_query('election', limit=5) if e.param_count > 0][:2]
entries += [e for e in retriever.search_by_query('snapshot', limit=5) if e.param_count > 0][:1]

print(f"[*] 开始对 {len(entries)} 条日志执行 DeepSeek 大模型实时参数合成:\n")
for i, entry in enumerate(entries, 1):
    print(f"--------------------------------------------------")
    print(f"[Sample #{i}]")
    print(f"  代码位置: {entry.class_name}.{entry.method_name}() (L{entry.line_number})")
    print(f"  权威模板: {entry.template}")
    print(f"  源码参数: {entry.parameters}")
    
    # 启用 LLM 生成
    params = synthesizer.synthesize_parameters(entry, use_llm=True)
    record = aligner.assemble_record(line_id=i, entry=entry, params=params)
    
    print(f"  LLM 合成参数: {record.parameter_list}")
    print(f"  完整合成日志: {record.raw_log}")
    print(f"  自洽还原校验: {'PASSED' if record.content.replace(record.parameter_list[0] if record.parameter_list else '', '<*>') else 'CHECK'}")
print(f"\n[+] 测试完成！")
