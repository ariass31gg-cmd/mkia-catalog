"""Воспроизводимые данные для проверок локального прототипа."""

import csv
import math
import struct
from pathlib import Path


CATEGORY_PATH = ("98", "987", "9876", "98765", "987654")
PRIMARY_CATEGORY = CATEGORY_PATH[-1]
SECONDARY_CATEGORY = "987655"
CATEGORY_CODES = (*CATEGORY_PATH, SECONDARY_CATEGORY)
CATEGORY_COUNT = len(CATEGORY_CODES)

_CATEGORY_HEADER = ("code", "parent", "level", "name", "alternatives", "status", "source_lines")
_CATEGORY_ROWS = (
    ("98", "", 1, "Класс пробников", "Учебные образцы", "synthetic", "1"),
    ("987", "98", 2, "Группа макетов", "Пробные модули", "synthetic", "2"),
    ("9876", "987", 3, "Подгруппа фигур", "Условные формы", "synthetic", "3"),
    ("98765", "9876", 4, "Семейство пластинок", "Демонстрационные заготовки", "synthetic", "4"),
    (PRIMARY_CATEGORY, "98765", 5, "Лазурные пластинки", "Небесный пробник", "synthetic", "5"),
    (SECONDARY_CATEGORY, "98765", 5, "Янтарные пластинки", "Солнечный пробник", "synthetic", "6"),
)


def write_eskd_csv(path: str | Path) -> Path:
    """Записать шесть вымышленных категорий в CSV по переданному пути."""
    path = Path(path)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(_CATEGORY_HEADER)
        writer.writerows(_CATEGORY_ROWS)
    return path


def pdf_bytes(variant: int = 1) -> bytes:
    """Одностраничный PDF с видимым номером варианта и таблицей смещений."""
    stream = f"BT /F1 12 Tf 20 100 Td (Synthetic sample {variant}) Tj ET\n".encode("ascii")
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"endstream",
    )
    document = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(document))
        document.extend(f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n")

    xref_offset = len(document)
    count = len(objects) + 1
    document.extend(f"xref\n0 {count}\n0000000000 65535 f \n".encode("ascii"))
    for offset in offsets:
        document.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    document.extend(
        f"trailer\n<< /Size {count} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode("ascii")
    )
    return bytes(document)


def stl_bytes(variant: int = 1) -> bytes:
    """Двоичный STL замкнутого тетраэдра с ребром вдоль оси длиной variant (> 0)."""
    if variant < 1:
        raise ValueError("Номер варианта STL должен быть положительным")
    size = float(variant)
    origin = (0, 0, 0)
    x = (size, 0, 0)
    y = (0, size, 0)
    z = (0, 0, size)
    diagonal = 1 / math.sqrt(3)
    facets = (
        ((0, 0, -1), origin, y, x),
        ((0, -1, 0), origin, x, z),
        ((-1, 0, 0), origin, z, y),
        ((diagonal, diagonal, diagonal), x, y, z),
    )
    header = b"Synthetic tetrahedron".ljust(80, b"\0")
    triangles = b"".join(
        struct.pack("<12fH", *normal, *a, *b, *c, 0) for normal, a, b, c in facets
    )
    return header + struct.pack("<I", len(facets)) + triangles


def attachment_bytes(variant: int = 1) -> bytes:
    """Небольшое текстовое вложение с различимым содержимым."""
    return f"Synthetic attachment {variant}\n".encode("utf-8")


def project_group_payload(name: str = "Пробная группа", *, parent_id: int | None = None) -> dict:
    return {"name": name, "parent_id": parent_id}


def project_payload(
    name: str = "Пробный проект А",
    *,
    group_id: int | None = None,
    description: str = "Синтетический проект",
) -> dict:
    """JSON для создания проекта. Передать другое имя для второго проекта."""
    return {"name": name, "description": description, "group_id": group_id}


def folder_payload(
    project_id: int, name: str = "Пробная папка", *, folder_id: int | None = None
) -> dict:
    """JSON для папки. folder_id — ID родительской папки при создании."""
    return {"project_id": project_id, "folder_id": folder_id, "name": name}


def item_payload(
    project_id: int,
    name: str = "Пробная деталь",
    *,
    folder_id: int | None = None,
    category: str = PRIMARY_CATEGORY,
    serial: int | str | None = None,
    kind: str = "detail",
    execution: str = "",
    material: str = "Пробный материал",
    mark: str = "",
    description: str = "Синтетическое изделие",
) -> dict:
    """JSON для изделия. serial=None включает автоматическую нумерацию."""
    return {
        "project_id": project_id,
        "folder_id": folder_id,
        "name": name,
        "category": category,
        "serial": serial,
        "kind": kind,
        "execution": execution,
        "material": material,
        "mark": mark,
        "description": description,
    }


def attachment_payload(
    project_id: int,
    name: str = "Пробное вложение",
    *,
    folder_id: int | None = None,
    author: str = "Пробный автор",
    description: str = "Синтетическое вложение",
) -> dict[str, str]:
    """Текстовые поля multipart-вложения; имя и байты файла передаются отдельно."""
    fields = {"project_id": str(project_id), "name": name, "author": author, "description": description}
    if folder_id is not None:
        fields["folder_id"] = str(folder_id)
    return fields


def version_payload(
    version: int = 1,
    *,
    doc_kind: str = "drawing",
    document_date: str = "2024-01-15",
    author: str = "Пробный автор",
    changes: str | None = None,
) -> dict[str, str]:
    """Поля multipart для версии; ID изделия в URL, файл задаётся отдельно.

    version задаёт текст изменений по умолчанию. Номер присваивает сервер.
    """
    if changes is None:
        changes = "" if version == 1 else f"Пробное изменение V{version}"
    return {"doc_kind": doc_kind, "document_date": document_date, "author": author, "changes": changes}
