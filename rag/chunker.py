"""
TextChunker  v2.0
==================
原来 chunker.py 的内容是 build_index.py 的副本（粘贴错误），这里重新实现。

功能：将长文本文件切分为适合向量化的文本块（chunks）。
策略：按字符数滑动窗口切分，保留一定重叠避免语义断裂。
"""

from pathlib import Path
from typing import List


class TextChunker:
    """
    文本分块器

    参数：
        chunk_size:    每块最大字符数（默认 500）
        chunk_overlap: 相邻块之间的重叠字符数（默认 50），避免语义截断
    """

    def __init__(self, chunk_size: int = 500, chunk_overlap: int = 50):
        self.chunk_size    = chunk_size
        self.chunk_overlap = chunk_overlap

    def chunk_text(self, text: str) -> List[str]:
        """
        将字符串切分为多个 chunk。

        策略：
          1. 优先在段落边界（空行）切分
          2. 段落太长时按 chunk_size 强制切分
          3. 每个 chunk 保留前一个 chunk 末尾 chunk_overlap 字符作为重叠
        """
        if not text or not text.strip():
            return []

        # 先按段落（双换行）拆分
        paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]

        chunks   = []
        current  = ""

        for para in paragraphs:
            # 当前段落加进去不超限 → 直接追加
            if len(current) + len(para) + 2 <= self.chunk_size:
                current = (current + "\n\n" + para).strip()
            else:
                # 当前 buffer 先保存
                if current:
                    chunks.append(current)
                    # 保留末尾 overlap 作为下一块开头
                    overlap_text = current[-self.chunk_overlap:] if self.chunk_overlap else ""
                    current = (overlap_text + "\n\n" + para).strip()
                else:
                    # 单段落本身就超长 → 强制按 chunk_size 切
                    for i in range(0, len(para), self.chunk_size - self.chunk_overlap):
                        chunks.append(para[i: i + self.chunk_size])
                    current = ""

        if current:
            chunks.append(current)

        return [c for c in chunks if c.strip()]

    def chunk_file(self, file_path) -> List[str]:
        """
        读取文件并切分。

        Args:
            file_path: str 或 Path 对象

        Returns:
            chunk 字符串列表，文件读取失败时返回空列表
        """
        path = Path(file_path)
        try:
            text = path.read_text(encoding="utf-8")
            return self.chunk_text(text)
        except Exception as e:
            print(f"  [chunker] Failed to read {path}: {e}")
            return []