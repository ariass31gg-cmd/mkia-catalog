"""Общий ключ имени для проверки снимка без запуска Django и индексов PostgreSQL."""

from string import ascii_lowercase, ascii_uppercase


NAME_TRANSLATION = (ascii_uppercase, ascii_lowercase)
ASCII_LOWER = str.maketrans(*NAME_TRANSLATION)


def name_key(name: str) -> str:
    return name.translate(ASCII_LOWER)
