import os

from django.core.exceptions import ValidationError

MAX_FILE_SIZE = 30 * 1024 * 1024  # 30 МБ

# Расширение -> начало файла (сигнатура формата)
SIGNATURES = {
    'pdf': b'%PDF',
    'png': b'\x89PNG\r\n\x1a\n',
}


def validate_certificate_file(file):
    """Разрешает только PDF и PNG, проверяет расширение, содержимое и размер."""
    ext = os.path.splitext(file.name)[1].lstrip('.').lower()

    if ext not in SIGNATURES:
        raise ValidationError('Допустимы только файлы в формате PDF или PNG.')

    if file.size > MAX_FILE_SIZE:
        raise ValidationError('Размер файла не должен превышать 30 МБ.')

    file.seek(0)
    head = file.read(8)
    file.seek(0)
    if not head.startswith(SIGNATURES[ext]):
        raise ValidationError('Содержимое файла не соответствует формату PDF или PNG.')