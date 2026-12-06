import pymupdf
import pytest

from app.ingestion.chunker import split_sections
from app.ingestion.parsers import parse_document
from app.schemas import DocumentMetadata, ParsedSection


def test_pdf_retains_actual_page_number_and_warns_about_blank_page(tmp_path):
    path = tmp_path / "synthetic.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.new_page().insert_text((70, 90), "SYNTHETIC FIXTURE - optical equipment")
        pdf.save(path)
    result = parse_document(path)
    assert [page.page_number for page in result.sections] == [2]
    assert "optical equipment" in result.sections[0].text
    assert "第 1 页" in result.warnings[0]


def test_image_only_pdf_requires_ocr(tmp_path):
    path = tmp_path / "synthetic-scan.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        image = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 3, 3), 0)
        image.clear_with(255)
        page.insert_image(pymupdf.Rect(50, 50, 75, 75), pixmap=image)
        pdf.save(path)
    with pytest.raises(ValueError, match="OCR"):
        parse_document(path)


@pytest.mark.parametrize(
    ("filename", "data", "message"),
    [
        ("empty.txt", b"", "正文"),
        ("broken.pdf", b"not a PDF", "格式损坏"),
        ("invalid.txt", b"\xff\xff", "UTF-8"),
    ],
)
def test_unusable_files(tmp_path, filename, data, message):
    path = tmp_path / filename
    path.write_bytes(data)
    with pytest.raises(ValueError, match=message):
        parse_document(path)


def test_markdown_and_html_preserve_headings_and_table_cells(tmp_path):
    markdown = tmp_path / "synthetic.md"
    markdown.write_text("# 合成资料\n\n| 项目 | 单位 |\n\n## 附录\n\n试验记录", encoding="utf-8")
    md_sections = parse_document(markdown).sections
    assert [section.section_title for section in md_sections] == ["合成资料", "附录"]
    assert "| 项目 | 单位 |" in md_sections[0].text

    html = tmp_path / "synthetic.html"
    html.write_text(
        "<nav>导航</nav><main><h1>合成公告</h1><script>脚本</script>"
        "<p>样本内容</p><table><tr><td>合计</td><td>千元</td></tr></table></main>", encoding="utf-8",
    )
    section = parse_document(html).sections[0]
    assert section.section_title == "合成公告"
    assert "合计 | 千元" in section.text
    assert "脚本" not in section.text and "导航" not in section.text


def test_chunk_offsets_overlap_and_page_boundaries():
    sections = [ParsedSection("abcdefghijklmn", page_number=1), ParsedSection("第二页", page_number=2)]
    chunks = split_sections(sections, "fixture", 6, 2, "v1")
    assert [chunk.text for chunk in chunks] == ["abcdef", "efghij", "ijklmn", "第二页"]
    assert [chunk.page_number for chunk in chunks] == [1, 1, 1, 2]
    for chunk in chunks:
        section = sections[chunk.page_number - 1]
        assert chunk.text == section.text[chunk.char_start:chunk.char_end]
    assert chunks == split_sections(sections, "fixture", 6, 2, "v1")


def test_chunk_prefers_paragraph_end():
    chunks = split_sections([ParsedSection("第一段正文\n\n第二段正文很长")], "fixture", 9, 2, "v1")
    assert chunks[0].text == "第一段正文"
    assert chunks[1].text.startswith("正文")


def test_invalid_company_path_is_rejected():
    with pytest.raises(ValueError):
        DocumentMetadata(company_id="../outside", title="合成资料", source_type="unknown")
