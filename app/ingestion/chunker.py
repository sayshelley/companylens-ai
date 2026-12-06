"""按解析后的页或章节切分，偏移以清洗后的该页或章节为基准。"""

import re
from bisect import bisect_right
from hashlib import sha256

from app.schemas import Chunk, ParsedSection

CHUNKER_VERSION = "1"


def chunk_id_for(document_id: str, index_version: str, chunk_index: int) -> str:
    return sha256(f"{document_id}:{index_version}:{chunk_index}".encode()).hexdigest()


def split_sections(
    sections: list[ParsedSection], document_id: str, size: int, overlap: int, index_version: str,
) -> list[Chunk]:
    """优先在段落结束处切分，长段落按字符滑窗，保证页和章节之间互不拼接。"""
    if not 0 <= overlap < size:
        raise ValueError("切分需要满足 0 <= overlap < size。")
    chunks = []
    for section in sections:
        text = section.text
        boundaries = [match.start() for match in re.finditer(r"\n\n+", text)]
        start = previous_end = 0
        while start < len(text):
            end = min(start + size, len(text))
            if end < len(text):
                candidate = bisect_right(boundaries, end) - 1
                if candidate >= 0 and boundaries[candidate] > max(start + overlap, previous_end):
                    end = boundaries[candidate]
            window = text[start:end]
            body = window.strip()
            if body:
                char_start = start + len(window) - len(window.lstrip())
                index = len(chunks)
                chunks.append(Chunk(
                    chunk_id_for(document_id, index_version, index), document_id, index,
                    body, char_start, char_start + len(body), section.page_number,
                    section.section_title, sha256(body.encode()).hexdigest(), index_version,
                ))
            if end == len(text):
                break
            previous_end = end
            start = end - overlap
    return chunks
