"""将本地 PDF、TXT、Markdown、HTML 解析为带页码或标题的段落文本。"""

import re
from dataclasses import dataclass
from pathlib import Path

import pymupdf
from bs4 import BeautifulSoup

from app.schemas import ParsedSection

PARSER_VERSION = "1"
FORMATS = {".pdf", ".txt", ".md", ".markdown", ".html", ".htm"}
ATX_HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.+)$")
HTML_BLOCKS = ("h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "pre", "blockquote", "tr")


@dataclass(frozen=True)
class ParseResult:
    sections: list[ParsedSection]
    warnings: tuple[str, ...] = ()


def clean_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", text)
    # 保留行内空格和制表符，避免 PDF 表格的列与数字黏在一起。
    text = re.sub(r"[ \t]+(?=\n)", "", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _sections(blocks: list[tuple[str, bool]], initial_title: str | None = None) -> list[ParsedSection]:
    sections = []
    title = initial_title
    paragraphs = []
    for text, is_heading in blocks:
        if is_heading and paragraphs:
            sections.append(ParsedSection(clean_text("\n\n".join(paragraphs)), section_title=title))
            paragraphs = []
        if is_heading:
            title = text
        paragraphs.append(text)
    if paragraphs:
        sections.append(ParsedSection(clean_text("\n\n".join(paragraphs)), section_title=title))
    return [section for section in sections if section.text]


def _parse_markdown(text: str) -> list[ParsedSection]:
    blocks: list[tuple[str, bool]] = []
    lines = []
    fence = None
    for line in text.splitlines():
        marker = re.match(r"^ {0,3}(~{3,}|\x60{3,})", line)
        heading = ATX_HEADING.match(line) if fence is None else None
        if heading:
            if lines:
                blocks.append(("\n".join(lines), False))
                lines = []
            blocks.append((heading.group(1).rstrip("# ").strip(), True))
        else:
            lines.append(line)
        if marker:
            token = marker.group(1)
            if fence is None:
                fence = token
            elif token.startswith(fence):
                fence = None
    if lines:
        blocks.append(("\n".join(lines), False))
    return _sections(blocks)


def _parse_html(text: str) -> list[ParsedSection]:
    soup = BeautifulSoup(text, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else None
    for tag in soup.select("script, style, nav, footer, aside, noscript, template"):
        tag.decompose()
    body = soup.find("main") or soup.find("article") or soup.body or soup
    blocks = []
    for node in body.find_all(HTML_BLOCKS):
        if node.find_parent(HTML_BLOCKS):
            continue
        if node.name == "tr":
            value = " | ".join(cell.get_text(" ", strip=True) for cell in node.find_all(["td", "th"]))
        else:
            value = node.get_text("" if node.name == "pre" else " ", strip=node.name != "pre")
        if value.strip():
            blocks.append((value, node.name in HTML_BLOCKS[:6]))
    return _sections(blocks or [(body.get_text("\n", strip=True), False)], title)


def _parse_pdf(path: Path) -> ParseResult:
    sections = []
    warnings = []
    try:
        with pymupdf.open(path) as pdf:
            if pdf.needs_pass:
                raise ValueError("PDF 已加密，请提供可读取的副本。")
            for page in pdf:
                number = page.number + 1
                text = clean_text(page.get_text(sort=True))
                if text:
                    sections.append(ParsedSection(text, page_number=number))
                else:
                    warnings.append(f"第 {number} 页没有可抽取文本，可能需要 OCR。")
    except (pymupdf.EmptyFileError, pymupdf.FileDataError):
        raise ValueError("PDF 为空或格式损坏。") from None
    if not sections:
        raise ValueError("PDF 没有可抽取文本。请使用带文本层的 PDF，或先进行 OCR。")
    return ParseResult(sections, tuple(warnings))


def parse_document(path: Path) -> ParseResult:
    suffix = path.suffix.lower()
    if suffix not in FORMATS:
        raise ValueError("仅支持 PDF、TXT、Markdown 和 HTML。")
    if suffix == ".pdf":
        return _parse_pdf(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("文本必须为 UTF-8，可转换编码后重新导入。") from None
    if suffix in {".md", ".markdown"}:
        sections = _parse_markdown(text)
    elif suffix in {".html", ".htm"}:
        sections = _parse_html(text)
    else:
        sections = [ParsedSection(clean_text(text))]
    if not any(section.text for section in sections):
        raise ValueError("文件中没有可索引的正文。")
    return ParseResult(sections)
