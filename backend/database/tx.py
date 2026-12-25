# -*- coding: utf-8 -*-
"""灵云文创 · 章节原子提交

为什么需要：一章的落库分散在十几个步骤里（正文、伏笔、感情线、世界观、
主角视角、人物、事件、状态变化、故事圣经），每步自己 commit。
中途任何一步抛异常，前面已经写进去的数据就留在库里，形成"半本书"。

做法：给连接加一个延迟提交层。begin_atomic() 开 SAVEPOINT，期间所有
commit() 变成计数（不真提交），代码一行不用改；end_atomic(ok) 时
成功 RELEASE、失败 ROLLBACK TO。这样整章要么全进，要么全退。
"""
import sqlite3


class TxConn(sqlite3.Connection):
    """支持延迟提交的 SQLite 连接。用法：

        conn.begin_atomic("chapter")
        ... 随便怎么写、随便怎么 commit ...
        conn.end_atomic(True)    # 真提交
        # 或者
        conn.end_atomic(False)   # 全回滚
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._atomic_name = None
        self._deferred_commits = 0

    @property
    def in_atomic(self) -> bool:
        return self._atomic_name is not None

    def begin_atomic(self, name: str = "chapter") -> bool:
        """开启原子段。已在段内则返回 False（不嵌套，避免语义歧义）。"""
        if self._atomic_name:
            return False
        self.execute(f"SAVEPOINT {name}")
        self._atomic_name = name
        self._deferred_commits = 0
        return True

    def commit(self):
        # 原子段内：只记账，不落盘
        if self._atomic_name:
            self._deferred_commits += 1
            return
        super().commit()

    def end_atomic(self, ok: bool = True) -> bool:
        """收尾。ok=True 提交，False 回滚。不在段内则返回 False。"""
        name = self._atomic_name
        if not name:
            return False
        try:
            if ok:
                self.execute(f"RELEASE {name}")
            else:
                self.execute(f"ROLLBACK TO {name}")
                self.execute(f"RELEASE {name}")
        finally:
            self._atomic_name = None
            self._deferred_commits = 0
        super().commit()
        return True


def connect(db_path, timeout: float = 30) -> TxConn:
    conn = sqlite3.connect(str(db_path), timeout=timeout, factory=TxConn)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_atomic_api(conn):
    """普通 sqlite3.Connection 不支持挂属性，这里只做能力检测。

    返回 True 表示该连接支持 begin_atomic/end_atomic（即由本模块创建）。
    不支持时调用方会走“降级为逐条提交”的分支。
    """
    return hasattr(conn, "begin_atomic") and hasattr(conn, "end_atomic")
