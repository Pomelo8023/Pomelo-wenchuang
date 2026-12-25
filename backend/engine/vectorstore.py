# -*- coding: utf-8 -*-
"""向量RAG：章节语义检索"""
import chromadb
import sys
from pathlib import Path
from chromadb.config import Settings

_client = None
_collections = {}

# 绝对路径：避免从不同目录启动后端时 chroma_db 写到不同地方；打包后跟 exe 同目录
if getattr(sys, "frozen", False):
    _CHROMA_DIR = str(Path(sys.executable).resolve().parent / "chroma_db")
else:
    _CHROMA_DIR = str(Path(__file__).resolve().parent.parent / "chroma_db")


def get_collection(project: str):
    """获取项目的向量集合"""
    global _client
    if _client is None:
        _client = chromadb.Client(Settings(anonymized_telemetry=False, is_persistent=True, persist_directory=_CHROMA_DIR))
    if project not in _collections:
        _collections[project] = _client.get_or_create_collection(name=f"novel_{project}")
    return _collections[project]


def add_chapter(project: str, chapter: int, title: str, content: str):
    """添加章节到向量库"""
    col = get_collection(project)
    col.upsert(
        ids=[f"ch_{chapter}"],
        documents=[f"第{chapter}章 {title}\n{content[:500]}"],
        metadatas=[{"chapter": chapter, "title": title}]
    )


def search(project: str, query: str, n_results: int = 3):
    """语义搜索相关章节"""
    col = get_collection(project)
    results = col.query(query_texts=[query], n_results=n_results)
    if results["documents"] and results["documents"][0]:
        return [{"chapter": results["metadatas"][0][i]["chapter"],
                 "title": results["metadatas"][0][i]["title"],
                 "content": results["documents"][0][i]}
                for i in range(len(results["documents"][0]))]
    return []


# ===== 向量去重 =====

def is_duplicate(project: str, text: str, collection_name: str = "dedup", threshold: float = 0.9) -> bool:
    """
    检查一段文字是否和已有内容重复（向量相似度 > threshold 就算重复）
    collection_name: 用来区分不同类型的去重集合，比如 foreshadow / timeline
    """
    global _client
    if _client is None:
        _client = chromadb.Client(Settings(anonymized_telemetry=False, is_persistent=True, persist_directory=_CHROMA_DIR))
    
    full_name = f"dedup_{project}_{collection_name}"
    if full_name not in _collections:
        _collections[full_name] = _client.get_or_create_collection(name=full_name)
    
    col = _collections[full_name]
    
    # 如果集合是空的，肯定不重复
    if col.count() == 0:
        return False
    
    # 搜一下最相似的
    results = col.query(query_texts=[text], n_results=1)
    
    # 如果有结果，看相似度
    if results["documents"] and results["documents"][0]:
        # chromadb 的距离越小越相似，我们转成相似度
        distance = results["distances"][0][0]
        # 简单转换：距离越小，相似度越高
        similarity = 1 / (1 + distance)
        return similarity >= threshold
    
    return False


def add_to_dedup(project: str, text: str, collection_name: str = "dedup", id: str = None):
    """把一段文字加入去重库"""
    global _client
    if _client is None:
        _client = chromadb.Client(Settings(anonymized_telemetry=False, is_persistent=True, persist_directory=_CHROMA_DIR))
    
    full_name = f"dedup_{project}_{collection_name}"
    if full_name not in _collections:
        _collections[full_name] = _client.get_or_create_collection(name=full_name)
    
    col = _collections[full_name]
    
    if id is None:
        id = f"dedup_{col.count()}"
    
    col.upsert(
        ids=[id],
        documents=[text],
    )
