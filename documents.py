import base64
import io
import zipfile
from pathlib import Path
from defusedxml import ElementTree
from PIL import Image, ImageOps
from pypdf import PdfReader

MAX_BYTES = 12 * 1024 * 1024
MAX_TEXT = 60000


def parse_file(name, data):
    ext = Path(name).suffix.lower()
    if ext in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
        with Image.open(io.BytesIO(data)) as img:
            if img.width * img.height > 16000000:
                raise ValueError("图片像素过多")
            img.thumbnail((1600, 1600))
            output = io.BytesIO()
            ImageOps.exif_transpose(img).convert("RGB").save(output, "JPEG", quality=82)
            url = (
                "data:image/jpeg;base64," + base64.b64encode(output.getvalue()).decode()
            )
            return "", url
    if ext == ".pdf":
        reader = PdfReader(io.BytesIO(data))
        if len(reader.pages) > 100:
            raise ValueError("请分成每份 100 页以内")
        text = "\n\f\n".join(p.extract_text() or "" for p in reader.pages)
        if not text.strip():
            raise ValueError("扫描版 PDF 请上传页面截图")
    elif ext in {".docx", ".xlsx"}:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(e.file_size for e in archive.infolist()) > MAX_BYTES * 4:
                raise ValueError("文档解压后过大")

            def xml(path):
                return ElementTree.fromstring(archive.read(path))

            if ext == ".docx":
                text = "\n".join(
                    "".join(p.itertext())
                    for p in xml("word/document.xml").findall(".//{*}p")
                )
            else:
                from openpyxl import load_workbook

                book = load_workbook(
                    io.BytesIO(data), read_only=True, data_only=True, keep_links=False
                )
                lines = []
                length = 0
                try:
                    for sheet in book:
                        lines.append(sheet.title)
                        if (sheet.max_column or 0) > 256 or (
                            sheet.max_row or 0
                        ) > 12000:
                            raise ValueError("表格过大，请选取需要整理的区域")
                        for number, row in enumerate(sheet.values, 1):
                            line = "\t".join(
                                "" if value is None else str(value) for value in row
                            ).rstrip()
                            if line:
                                line = f"[{sheet.title} · 第{number}行] {line}"
                                length += len(line) + 1
                                if length > MAX_TEXT:
                                    raise ValueError("表格超过 6 万字，请拆分上传")
                                lines.append(line)
                finally:
                    book.close()
                text = "\n".join(lines)
    elif ext in {".txt", ".md", ".csv"}:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("gb18030")
    else:
        raise ValueError("暂支持 PDF、DOCX、XLSX、TXT、MD、CSV 和常见图片")
    if not text.strip() or len(text) > MAX_TEXT:
        raise ValueError("文本为空或超过 6 万字，请拆分上传")
    return text, None
