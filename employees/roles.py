ROLE_ADMIN = 'Администратор'
ROLE_MANAGER = 'Руководитель'
ROLE_SALES = 'Менеджер по продажам'
ROLE_CLIENT_MANAGER = 'Клиент-менеджер'
ROLE_SUPPORT = 'Специалист по сопровождению'

ALL_ROLES = [
    ROLE_ADMIN, ROLE_MANAGER, ROLE_SALES, ROLE_CLIENT_MANAGER, ROLE_SUPPORT,
]

# Права
VIEW_ALL = 'view_all_employees'          # видит в таблице всех сотрудников
DOWNLOAD = 'download_certificates'       # скачивает сертификаты
ADD_CERTIFICATE = 'add_certificate'      # добавляет сертификаты (файлы)
EDIT_TABLE = 'edit_table'                # заполняет колонки таблицы
MANAGE_EMPLOYEES = 'manage_employees'    # добавляет, обновляет, архивирует сотрудников

# Руководитель и специалист по сопровождению: видят всех, скачивают всё
_FULL_ACCESS = {VIEW_ALL, DOWNLOAD, ADD_CERTIFICATE, EDIT_TABLE}
# Менеджеры: добавляют данные, скачивают только свои файлы
_ADD_ONLY = {ADD_CERTIFICATE, EDIT_TABLE, DOWNLOAD}

ROLE_PERMISSIONS = {
    ROLE_ADMIN: _FULL_ACCESS | {MANAGE_EMPLOYEES},
    ROLE_MANAGER: set(_FULL_ACCESS),
    ROLE_SUPPORT: set(_FULL_ACCESS),
    ROLE_SALES: set(_ADD_ONLY),
    ROLE_CLIENT_MANAGER: set(_ADD_ONLY),
}