"""嘉立创 EDA 专业版文档文件（.epcb2 / .esch2 等）的逐行记录解析，只读。

文件每行一条记录，格式为 ``<头部 JSON>||<主体 JSON>|``：

- 头部含 ``type``（LINE / VIA / PAD / COMPONENT …）与 ``id``；
- 主体为该图元的属性；主体为空表示该图元已被删除；
- 同一 ``id`` 出现多次时，**以最后一条为准**（编辑历史按追加方式写入）。

一个文件里可以有多份文档，每份以 ``DOCHEAD`` 记录开头（PCB、封装、器件……）。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

_LINE_RE = re.compile(r"^(\{.*?\})\|\|(.*)\|\s*$")


@dataclass
class Document:
    """文件中的一份文档：``head`` 为 DOCHEAD 主体，``records`` 为其后的 (头部, 主体) 列表。"""

    head: dict
    records: list = field(default_factory=list)

    @property
    def doc_type(self) -> str | None:
        return self.head.get("docType")

    @property
    def uuid(self) -> str | None:
        return self.head.get("uuid")

    def latest(self, rtype: str) -> dict:
        """某类记录按 id 取最后一条；已删除（主体为空）的图元不返回。"""
        last: dict = {}
        for h, body in self.records:
            if h.get("type") == rtype:
                last[h.get("id")] = body
        return {k: v for k, v in last.items() if v}


def parse_line(line: str):
    """解析单行；不是记录格式时返回 None。主体无法解析时视为空主体。"""
    m = _LINE_RE.match(line)
    if not m:
        return None
    try:
        head = json.loads(m.group(1))
    except ValueError:
        return None
    raw = m.group(2)
    try:
        body = json.loads(raw) if raw else None
    except ValueError:
        body = None
    return head, body


def iter_records(path) -> Iterator[tuple]:
    with Path(path).open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            rec = parse_line(line.rstrip("\n"))
            if rec:
                yield rec


def parse_documents(path) -> list[Document]:
    docs: list[Document] = []
    cur: Document | None = None
    for head, body in iter_records(path):
        if head.get("type") == "DOCHEAD":
            cur = Document(head=body or {})
            docs.append(cur)
        elif cur is not None:
            cur.records.append((head, body))
    return docs


def pcb_document(path) -> Document:
    for d in parse_documents(path):
        if d.doc_type == "PCB":
            return d
    raise ValueError(f"文件中没有 PCB 文档：{Path(path).name}")
