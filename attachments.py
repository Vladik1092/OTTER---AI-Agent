import base64
import mimetypes
from pathlib import Path
import docx

TEXT_EXTENSIONS = {
    ".txt", ".md", ".csv", ".json", ".xml", ".yaml", ".yml", ".log", ".ini", ".env",
    ".py", ".js", ".ts", ".html", ".css", ".java", ".cpp", ".c", ".h", ".cs",
    ".go", ".rs", ".php", ".rb", ".sql", ".sh", ".bat"
}

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def process_attachments(file_paths: list[str]) -> tuple[str, list[str]]:
    """
    Обрабатывает список файлов.
    Возвращает кортеж: (объединённый_текст_документов, список_data_url_картинок).
    """
    text_blocks = []
    image_urls = []

    for file_path in file_paths:
        path = Path(file_path)
        ext = path.suffix.lower()
        name = path.name

        try:
            # 1. Текстовые файлы и исходный код
            if ext in TEXT_EXTENSIONS:
                content = path.read_text(encoding="utf-8", errors="replace")
                text_blocks.append(f"\n--- Содержимое файла {name} ---\n{content}\n--- Конец файла ---\n")

            # 2. Документы Word (.docx)
            elif ext == ".docx":
                doc = docx.Document(path)
                paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
                for table in doc.tables:
                    for row in table.rows:
                        row_text = " | ".join(cell.text.strip() for cell in row.cells)
                        if row_text.strip():
                            paragraphs.append(row_text)
                content = "\n".join(paragraphs)
                text_blocks.append(f"\n--- Документ Word {name} ---\n{content}\n--- Конец документа ---\n")

            # 3. Изображения -> Base64 Data URL
            elif ext in IMAGE_EXTENSIONS:
                mime_type, _ = mimetypes.guess_type(path)
                if not mime_type:
                    mime_type = "image/jpeg"
                b64_data = base64.b64encode(path.read_bytes()).decode("utf-8")
                image_urls.append(f"data:{mime_type};base64,{b64_data}")

            else:
                text_blocks.append(f"\n[Формат файла {name} не поддерживается]\n")

        except Exception as e:
            text_blocks.append(f"\n[Ошибка при чтении файла {name}: {e}]\n")

    return "\n".join(text_blocks), image_urls
