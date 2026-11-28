import logging
from datetime import date, timedelta
from functools import wraps
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Count, F, Prefetch, Q
from django.http import (
    FileResponse, Http404, HttpResponse, HttpResponseForbidden,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import (
    require_GET,
    require_POST,
    require_http_methods,
)
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

from .models import (
    Account, Certificate, CertificateArchive, CertificateStatus,
    CertificateType, Employee, EmployeeArchive, Position, Qualification, Role,
)
from .roles import (
    DOWNLOAD, ROLE_ADMIN, ROLE_MANAGER, ROLE_SUPPORT, VIEW_ALL,
)
from .validators import validate_certificate_file

logger = logging.getLogger(__name__)


# =====================================================================
#  Проверка ролей и декораторы доступа
# =====================================================================

def _is_admin(user):
    """Администратор: суперпользователь или пользователь с ролью администратора."""
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return user.role is not None and user.role.name == ROLE_ADMIN


def _is_employee(user):
    """Сотрудник: авторизован, не суперпользователь, есть роль, и она не администратор."""
    return (
        user.is_authenticated
        and not user.is_superuser
        and user.role is not None
        and user.role.name != ROLE_ADMIN
    )


def admin_required(view):
    """Пускает только администратора. Остальных — на вход администратора."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not _is_admin(request.user):
            return redirect('panel_login')
        return view(request, *args, **kwargs)
    return wrapper


def employee_required(view):
    """Пускает только сотрудника (не администратора).
    Остальных — на вход сотрудника."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not _is_employee(request.user):
            return redirect('employee_login')
        return view(request, *args, **kwargs)
    return wrapper


def authenticated_required(view):
    """Пускает администратора или сотрудника.
    Остальных (гостей, пользователей без роли) — на вход сотрудника."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not (_is_admin(request.user) or _is_employee(request.user)):
            return redirect('employee_login')
        return view(request, *args, **kwargs)
    return wrapper


# =====================================================================
#  Администратор: вход, регистрация, выход
#  Страницы входа и регистрации ВСЕГДА показывают форму, без редиректов.
#  Успешный login() заменяет текущего пользователя новым.
# =====================================================================

REGISTER_FIELDS = {
    'full_name': 'ФИО',
    'birth_date': 'Дата рождения',
    'email': 'Электронная почта',
    'position': 'Должность',
    'username': 'Логин',
    'password': 'Пароль',
}


@require_GET
def panel_entry(request):
    """/panel/enter/ — Регистрация / Войти."""
    return render(request, 'panel_entry.html')


@require_http_methods(['GET', 'POST'])
def panel_register(request):
    """/panel/register-admin/ — регистрация администратора."""
    data = {}
    errors = []

    if request.method == 'POST':
        for name in REGISTER_FIELDS:
            data[name] = request.POST.get(name, '').strip()
        password = request.POST.get('password', '')

        for name, label in REGISTER_FIELDS.items():
            if not data[name]:
                errors.append(f'{label}: обязательное поле.')

        if data['email']:
            try:
                validate_email(data['email'])
            except ValidationError:
                errors.append('Электронная почта: неверный адрес.')

        birth_date = None
        if data['birth_date']:
            try:
                birth_date = date.fromisoformat(data['birth_date'])
                if birth_date > date.today():
                    errors.append('Дата рождения: не может быть в будущем.')
            except ValueError:
                errors.append('Дата рождения: неверная дата.')

        if len(data['username']) > 50:
            errors.append('Логин: не более 50 символов.')
        if len(data['full_name']) > 150:
            errors.append('ФИО: не более 150 символов.')
        if len(data['email']) > 100:
            errors.append('Электронная почта: не более 100 символов.')
        if len(data['position']) > 100:
            errors.append('Должность: не более 100 символов.')
        if password and len(password) < 8:
            errors.append('Пароль: не менее 8 символов.')

        if data['username'] and Account.objects.filter(
                username__iexact=data['username']).exists():
            errors.append('Логин: уже занят.')
        if data['email'] and Account.objects.filter(
                email__iexact=data['email']).exists():
            errors.append('Электронная почта: уже используется.')

        if not errors:
            role, _ = Role.objects.get_or_create(name=ROLE_ADMIN)
            position, _ = Position.objects.get_or_create(name=data['position'])
            Account.objects.create_user(
                username=data['username'],
                password=password,
                full_name=data['full_name'],
                birth_date=birth_date,
                email=data['email'],
                role=role,
                position=position,
            )
            return redirect('panel_login')

    return render(request, 'panel_register.html', {'data': data, 'errors': errors})


@require_http_methods(['GET', 'POST'])
def panel_login(request):
    """/panel/login/ — вход администратора (в том числе суперпользователя)."""
    data = {}
    errors = []

    if request.method == 'POST':
        data['username'] = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')

        if not data['username']:
            errors.append('Логин: обязательное поле.')
        if not password:
            errors.append('Пароль: обязательное поле.')

        if not errors:
            user = authenticate(request, username=data['username'], password=password)
            if user is None:
                errors.append('Неверный логин или пароль.')
            elif not _is_admin(user):
                errors.append('Сотрудники входят через страницу для сотрудников.')
            else:
                login(request, user)  # заменяет текущего пользователя
                return redirect('panel_home')

    return render(request, 'panel_login.html', {'data': data, 'errors': errors})


@require_POST
def panel_logout(request):
    """/panel/logout/ — выход администратора → вход администратора."""
    logout(request)
    return redirect('panel_login')


# =====================================================================
#  Помощники
# =====================================================================

def _selected_pk(request):
    """id выбранной радиокнопки 'item' или None."""
    raw = request.POST.get('item', '')
    return int(raw) if raw.isdigit() and len(raw) < 10 else None


def _pick(queryset, raw):
    """Объект из queryset по id из формы (строка) или None."""
    if raw and raw.isdigit() and len(raw) < 10:
        return queryset.filter(pk=int(raw)).first()
    return None


def _active_employees(query=''):
    """Сотрудники, которых нет в архиве."""
    employees = (
        Employee.objects
        .filter(employeearchive__isnull=True)
        .select_related('position')
        .order_by('full_name')
    )
    if query:
        employees = employees.filter(full_name__icontains=query)
    return employees


def _active_certificates(query=''):
    """Сертификаты, которых нет в архиве, у сотрудников не из архива.
    Бессрочные (без срока действия) идут в конце."""
    certificates = (
        Certificate.objects
        .filter(certificatearchive__isnull=True,
                employee__employeearchive__isnull=True)
        .select_related('employee', 'type', 'qualification')
        .order_by('employee__full_name', F('expiry_date').asc(nulls_last=True))
    )
    if query:
        certificates = certificates.filter(employee__full_name__icontains=query)
    return certificates


def _send_credentials(request, full_name, email, username, password):
    """Отправляет сотруднику логин и пароль через SMTP mail.ru.

    Данные ящика-отправителя берутся из settings.py
    (EMAIL_HOST_USER и EMAIL_HOST_PASSWORD).
    Возвращает True при успехе и False при ошибке (причина пишется в лог).
    """
    if not settings.EMAIL_HOST_USER or not settings.EMAIL_HOST_PASSWORD:
        logger.error(
            'Письмо не отправлено: в settings.py не заполнены '
            'EMAIL_HOST_USER / EMAIL_HOST_PASSWORD.')
        return False

    login_url = request.build_absolute_uri(reverse('employee_login'))
    try:
        send_mail(
            subject='Доступ к системе StaffQualification',
            message=(
                f'Здравствуйте, {full_name}!\n\n'
                f'Для вас создана учётная запись в системе StaffQualification.\n\n'
                f'Логин: {username}\n'
                f'Пароль: {password}\n\n'
                f'Вход в систему: {login_url}\n\n'
                f'Рекомендуем сохранить эти данные в надёжном месте '
                f'и не передавать их третьим лицам.'
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[email],
            fail_silently=False,
        )
    except Exception:
        logger.exception('Не удалось отправить письмо на %s', email)
        return False
    return True


# =====================================================================
#  Панель администратора
# =====================================================================

@admin_required
@require_GET
def panel_home(request):
    """/panel/ — таблица сотрудников и сертификатов."""
    query = request.GET.get('q', '').strip()

    active_certificates = Prefetch(
        'certificate_set',
        queryset=(
            Certificate.objects
            .filter(certificatearchive__isnull=True)
            .select_related('type', 'qualification')
            .order_by(F('expiry_date').asc(nulls_last=True))
        ),
        to_attr='active_certificates',
    )
    employees = (
        _active_employees(query)
        .select_related('account__role')
        .prefetch_related('qualifications', active_certificates)
    )

    rows = []
    for e in employees:
        role = e.account.role.name if e.account and e.account.role else ''
        base = {'full_name': e.full_name, 'position': e.position.name, 'role': role}
        if e.active_certificates:
            for c in e.active_certificates:
                rows.append({
                    **base,
                    'certificate_id': c.pk,
                    'qualification': c.qualification.name,
                    'certificate_type': c.type.name,
                    'certificate_expires': c.expiry_date,
                    'certificate_file': c.file.name.rsplit('/', 1)[-1],
                })
        else:
            rows.append({
                **base,
                'certificate_id': 0,
                'qualification': ', '.join(q.name for q in e.qualifications.all()),
                'certificate_type': '',
                'certificate_expires': None,
                'certificate_file': '',
            })

    return render(request, 'panel_home.html', {'query': query, 'rows': rows})


# =====================================================================
#  Добавить сотрудника / Обновить данные сотрудника
# =====================================================================

EMPLOYEE_TEXT_FIELDS = (
    'full_name', 'birth_date', 'email', 'position', 'hire_date', 'role',
    'username', 'qualification',
)


def _parse_qualifications(raw):
    """Разбирает строку «А, Б, В» в список уникальных названий (без учёта регистра)."""
    names = []
    seen = set()
    for part in raw.split(','):
        name = part.strip()
        if name and name.lower() not in seen:
            seen.add(name.lower())
            names.append(name)
    return names


def _employee_form(request, employee=None):
    """Общая логика форм создания и редактирования сотрудника."""
    editing = employee is not None
    account = employee.account if editing else None
    roles = Role.objects.exclude(name=ROLE_ADMIN).order_by('name')
    errors = []
    data = {}

    if request.method == 'GET':
        if editing:
            data = {
                'full_name': employee.full_name,
                'position': employee.position.name,
                'email': employee.email,
                'hire_date': employee.hire_date.isoformat(),
                'birth_date': account.birth_date.isoformat() if account else '',
                'role': str(account.role_id) if account and account.role_id else '',
                'username': account.username if account else '',
                'qualification': ', '.join(
                    q.name for q in employee.qualifications.all()),
            }
    else:
        for name in EMPLOYEE_TEXT_FIELDS:
            data[name] = request.POST.get(name, '').strip()
        password = request.POST.get('password', '')
        if account:
            data['username'] = account.username  # логин не меняется

        need_account = account is not None or not editing or bool(data['username'])

        required = {
            'full_name': 'ФИО',
            'email': 'Электронная почта',
            'position': 'Должность',
            'hire_date': 'Дата приёма',
        }
        if need_account:
            required.update({
                'birth_date': 'Дата рождения',
                'role': 'Роль',
                'username': 'Логин',
            })
        for name, label in required.items():
            if not data[name]:
                errors.append(f'{label}: обязательное поле.')
        if need_account and account is None and not password:
            errors.append('Пароль: обязательное поле.')

        if data['email']:
            try:
                validate_email(data['email'])
            except ValidationError:
                errors.append('Электронная почта: неверный адрес.')

        hire_date = birth_date = None
        if data['hire_date']:
            try:
                hire_date = date.fromisoformat(data['hire_date'])
            except ValueError:
                errors.append('Дата приёма: неверная дата.')
        if data['birth_date']:
            try:
                birth_date = date.fromisoformat(data['birth_date'])
                if birth_date > date.today():
                    errors.append('Дата рождения: не может быть в будущем.')
            except ValueError:
                errors.append('Дата рождения: неверная дата.')

        role = None
        if data['role']:
            if data['role'].isdigit() and len(data['role']) < 10:
                role = roles.filter(pk=data['role']).first()
            if role is None:
                errors.append('Роль: выберите из списка.')

        if len(data['full_name']) > 150:
            errors.append('ФИО: не более 150 символов.')
        if len(data['position']) > 100:
            errors.append('Должность: не более 100 символов.')
        if len(data['email']) > 100:
            errors.append('Электронная почта: не более 100 символов.')
        if len(data['username']) > 50:
            errors.append('Логин: не более 50 символов.')
        if password and len(password) < 8:
            errors.append('Пароль: не менее 8 символов.')

        qualification_names = _parse_qualifications(data['qualification'])
        if any(len(n) > 100 for n in qualification_names):
            errors.append('Квалификация: каждое название не более 100 символов.')

        if need_account:
            if account is None and data['username'] and Account.objects.filter(
                    username__iexact=data['username']).exists():
                errors.append('Логин: уже занят.')
            taken = Account.objects.filter(email__iexact=data['email'])
            if account is not None:
                taken = taken.exclude(pk=account.pk)
            if data['email'] and taken.exists():
                errors.append('Электронная почта: уже используется.')

        if not errors:
            account_created = False  # учётная запись создана именно сейчас

            with transaction.atomic():
                position, _ = Position.objects.get_or_create(name=data['position'])

                if need_account:
                    if account is None:
                        account = Account.objects.create_user(
                            username=data['username'],
                            password=password,
                            full_name=data['full_name'],
                            birth_date=birth_date,
                            email=data['email'],
                            role=role,
                            position=position,
                        )
                        account_created = True
                    else:
                        account.full_name = data['full_name']
                        account.birth_date = birth_date
                        account.email = data['email']
                        account.role = role
                        account.position = position
                        if password:
                            account.set_password(password)
                        account.save()

                if employee is None:
                    employee = Employee()
                employee.full_name = data['full_name']
                employee.position = position
                employee.email = data['email']
                employee.hire_date = hire_date
                employee.account = account
                employee.save()

                # Квалификации: недостающие создаются, связь перезаписывается
                employee.qualifications.set([
                    Qualification.objects.get_or_create(name=n)[0]
                    for n in qualification_names
                ])

            if editing:
                messages.success(
                    request, f'Данные сотрудника «{employee.full_name}» обновлены.')
            else:
                messages.success(request, f'Сотрудник «{employee.full_name}» добавлен.')

            # Письмо отправляем после транзакции: если почта недоступна,
            # сотрудник всё равно сохранится.
            if account_created:
                if _send_credentials(request, employee.full_name, data['email'],
                                     data['username'], password):
                    messages.success(
                        request, f'Логин и пароль отправлены на {data["email"]}.')
                else:
                    messages.warning(
                        request,
                        'Сотрудник сохранён, но письмо отправить не удалось. '
                        'Проверьте настройки почты и передайте данные вручную.')
            return redirect('panel_home')

    return render(request, 'employee_form.html', {
        'data': data,
        'errors': errors,
        'roles': roles,
        'editing': editing,
        'has_account': account is not None,
    })


@admin_required
@require_http_methods(['GET', 'POST'])
def employee_add(request):
    """/panel/employees/add/ — «Добавить сотрудника»."""
    return _employee_form(request)


@admin_required
@require_http_methods(['GET', 'POST'])
def employee_edit(request, pk):
    """/panel/employees/<id>/edit/ — форма редактирования."""
    employee = get_object_or_404(
        Employee.objects.select_related('position', 'account'), pk=pk,
    )
    return _employee_form(request, employee)


@admin_required
@require_http_methods(['GET', 'POST'])
def employee_update(request):
    """/panel/employees/update/ — «Обновить данные сотрудника»: выбор сотрудника."""
    if request.method == 'POST':
        pk = _selected_pk(request)
        if pk is None or not _active_employees().filter(pk=pk).exists():
            messages.error(request, 'Выберите сотрудника в списке.')
            return redirect('employee_update')
        return redirect('employee_edit', pk=pk)

    query = request.GET.get('q', '').strip()
    return render(request, 'employee_update.html', {
        'query': query,
        'employees': _active_employees(query),
    })


# =====================================================================
#  Добавление в архив
# =====================================================================

@admin_required
@require_http_methods(['GET', 'POST'])
def employee_archive(request):
    """/panel/employees/archive/ — «Добавить в архив сотрудника»."""
    if request.method == 'POST':
        pk = _selected_pk(request)
        employee = _active_employees().filter(pk=pk).first() if pk else None
        if employee is None:
            messages.error(request, 'Выберите сотрудника в списке.')
            return redirect('employee_archive')
        EmployeeArchive.objects.get_or_create(employee=employee)
        messages.success(request, f'Сотрудник «{employee.full_name}» перенесён в архив.')
        return redirect('panel_home')

    query = request.GET.get('q', '').strip()
    return render(request, 'employee_archive.html', {
        'query': query,
        'employees': _active_employees(query),
    })


@admin_required
@require_http_methods(['GET', 'POST'])
def employee_certificates_archive(request):
    """/panel/employees/certificates-archive/ —
    «Добавить сертификат сотрудника в архив»: все сертификаты выбранного сотрудника."""
    if request.method == 'POST':
        pk = _selected_pk(request)
        employee = _active_employees().filter(pk=pk).first() if pk else None
        if employee is None:
            messages.error(request, 'Выберите сотрудника в списке.')
            return redirect('employee_certificates_archive')

        certificates = list(Certificate.objects.filter(
            employee=employee, certificatearchive__isnull=True,
        ))
        if not certificates:
            messages.error(
                request,
                f'У сотрудника «{employee.full_name}» нет сертификатов для архива.',
            )
            return redirect('employee_certificates_archive')

        CertificateArchive.objects.bulk_create(
            [CertificateArchive(certificate=c) for c in certificates]
        )
        messages.success(
            request,
            f'Сертификаты сотрудника «{employee.full_name}» перенесены в архив: {len(certificates)}.',
        )
        return redirect('panel_home')

    query = request.GET.get('q', '').strip()
    employees = (
        _active_employees(query)
        .annotate(n=Count(
            'certificate',
            filter=Q(certificate__certificatearchive__isnull=True),
            distinct=True,
        ))
        .filter(n__gt=0)
    )
    return render(request, 'employee_certificates_archive.html', {
        'query': query,
        'employees': employees,
    })


@admin_required
@require_http_methods(['GET', 'POST'])
def certificate_archive(request):
    """/panel/certificates/archive/ — «Добавить сертификат в архив»."""
    if request.method == 'POST':
        pk = _selected_pk(request)
        certificate = _active_certificates().filter(pk=pk).first() if pk else None
        if certificate is None:
            messages.error(request, 'Выберите сертификат в списке.')
            return redirect('certificate_archive')
        CertificateArchive.objects.get_or_create(certificate=certificate)
        messages.success(request, 'Сертификат перенесён в архив.')
        return redirect('panel_home')

    query = request.GET.get('q', '').strip()
    return render(request, 'certificate_archive.html', {
        'query': query,
        'certificates': _active_certificates(query),
    })


# =====================================================================
#  Архив
# =====================================================================

@admin_required
@require_GET
def archive_list(request):
    """/panel/archive/ — «Перейти в архив»."""
    return render(request, 'panel_archive.html', {
        'archived_employees': (
            EmployeeArchive.objects
            .select_related('employee__position')
            .order_by('employee__full_name')
        ),
        'archived_certificates': (
            CertificateArchive.objects
            .select_related('certificate__employee', 'certificate__type',
                            'certificate__qualification')
            .order_by('certificate__employee__full_name')
        ),
    })


@admin_required
@require_POST
def employee_restore(request):
    """Вернуть сотрудника из архива."""
    pk = request.POST.get('employee', '')
    if not pk.isdigit():
        messages.error(request, 'Выберите сотрудника в таблице.')
    else:
        EmployeeArchive.objects.filter(employee_id=pk).delete()
        messages.success(request, 'Сотрудник возвращён из архива.')
    return redirect('archive_list')


@admin_required
@require_POST
def certificate_restore(request):
    """Вернуть сертификат из архива."""
    pk = request.POST.get('certificate', '')
    if not pk.isdigit():
        messages.error(request, 'Выберите сертификат в таблице.')
    else:
        CertificateArchive.objects.filter(certificate_id=pk).delete()
        messages.success(request, 'Сертификат возвращён из архива.')
    return redirect('archive_list')


# =====================================================================
#  Скачивание сертификатов
# =====================================================================

@require_GET
@authenticated_required
def certificate_download(request, pk):
    """/certificates/<id>/download/ — скачивание файла.

    Администратор (в том числе суперпользователь) скачивает любые файлы.
    Остальные — при наличии права DOWNLOAD; без права VIEW_ALL только свои."""
    certificate = get_object_or_404(
        Certificate.objects.select_related('employee'), pk=pk,
    )
    user = request.user
    if not _is_admin(user):
        if not user.can(DOWNLOAD):
            return HttpResponseForbidden('Нет права на скачивание.')
        if not user.can(VIEW_ALL) and certificate.employee.account_id != user.pk:
            return HttpResponseForbidden('Можно скачивать только свои сертификаты.')
    try:
        return FileResponse(certificate.file.open('rb'), as_attachment=True)
    except FileNotFoundError:
        raise Http404('Файл не найден.')


# =====================================================================
#  Раздел для сотрудников
# =====================================================================

# Роли, для которых открываются страницы «руководителя»:
# все сотрудники и их сертификаты. Остальным — страницы «сотрудника».
FULL_VIEW_ROLES = {ROLE_MANAGER, ROLE_SUPPORT}

# За сколько дней до окончания срока сертификат считается «Истекает»
EXPIRING_DAYS = 30

# Названия статусов, которые вычисляются по сроку действия.
# Для каждого — допустимые названия в справочнике CertificateStatus.
STATUS_VALID = 'Действителен'
STATUS_EXPIRING = 'Истекает'
STATUS_EXPIRED = 'Истёк'
_STATUS_ALIASES = {
    STATUS_VALID: (STATUS_VALID,),
    STATUS_EXPIRING: (STATUS_EXPIRING,),
    STATUS_EXPIRED: (STATUS_EXPIRED, 'Просрочен'),
}

# Текст в колонке «Срок действия» для сертификата без срока
NO_EXPIRY_TEXT = 'Бессрочный'


def _certificate_status(expiry_date, today):
    """Статус сертификата по сроку действия.
    Нет срока действия — сертификат бессрочный и не истекает."""
    if expiry_date is None:
        return STATUS_VALID
    if expiry_date < today:
        return STATUS_EXPIRED
    if expiry_date <= today + timedelta(days=EXPIRING_DAYS):
        return STATUS_EXPIRING
    return STATUS_VALID


def _status_object(expiry_date):
    """Запись CertificateStatus для срока действия (создаётся при отсутствии)."""
    name = _certificate_status(expiry_date, date.today())
    status = CertificateStatus.objects.filter(
        name__in=_STATUS_ALIASES[name]).first()
    if status is None:
        status = CertificateStatus.objects.create(name=name)
    return status


def _file_name(certificate):
    return certificate.file.name.rsplit('/', 1)[-1] if certificate.file else ''


def _manager_rows(today):
    """Строки таблицы руководителя: ВСЕ активные сотрудники.

    Сотрудник с сертификатами — по строке на каждый сертификат,
    без сертификатов — одна строка с пустыми колонками сертификата."""
    active_certificates = Prefetch(
        'certificate_set',
        queryset=(
            Certificate.objects
            .filter(certificatearchive__isnull=True)
            .select_related('type', 'qualification')
            .order_by(F('expiry_date').asc(nulls_last=True))
        ),
        to_attr='active_certificates',
    )
    employees = _active_employees().prefetch_related(
        'qualifications', active_certificates,
    )

    rows = []
    for e in employees:
        base = {
            'employee_id': e.pk,
            'full_name': e.full_name,
            'position': e.position.name,
        }
        if e.active_certificates:
            for c in e.active_certificates:
                rows.append({
                    **base,
                    'certificate_id': c.pk,
                    'qualification': c.qualification.name,
                    'type': c.type.name,
                    'expiry_date': c.expiry_date,
                    'file_name': _file_name(c),
                    'status': _certificate_status(c.expiry_date, today),
                })
        else:
            rows.append({
                **base,
                'certificate_id': None,
                'qualification': ', '.join(q.name for q in e.qualifications.all()),
                'type': '',
                'expiry_date': None,
                'file_name': '',
                'status': '',
            })
    return rows


def _staff_rows(user):
    """Строки таблицы обычного сотрудника: только его сертификаты."""
    certificates = _active_certificates().filter(employee__account=user)
    return [{
        'certificate_id': c.pk,
        'issue_date': c.issue_date,
        'type': c.type.name,
        'expiry_date': c.expiry_date,
        'file_name': _file_name(c),
    } for c in certificates]


def _is_manager(user):
    """Руководитель / специалист по сопровождению."""
    return user.role.name in FULL_VIEW_ROLES


def _home_data(user):
    """Возвращает (is_manager, строки таблицы).

    is_manager=True  — руководитель / специалист по сопровождению;
    is_manager=False — остальные сотрудники."""
    if _is_manager(user):
        return True, _manager_rows(date.today())
    return False, _staff_rows(user)


@require_GET
def employee_entry(request):
    """/employee/enter/ — стартовая страница для сотрудников."""
    return render(request, 'employee_entry.html')


@require_http_methods(['GET', 'POST'])
def employee_login(request):
    """/employee/login/ — вход сотрудника."""
    data = {}
    errors = []

    if request.method == 'POST':
        data['username'] = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')

        if not data['username']:
            errors.append('Логин: обязательное поле.')
        if not password:
            errors.append('Пароль: обязательное поле.')

        if not errors:
            user = authenticate(request, username=data['username'], password=password)
            if user is None:
                errors.append('Неверный логин или пароль.')
            elif _is_admin(user):
                errors.append('Администраторы входят через панель управления.')
            elif not _is_employee(user):
                errors.append('Пользователю не назначена роль.')
            else:
                login(request, user)  # заменяет текущего пользователя
                return redirect('employee_home')

    return render(request, 'employee_login.html', {'data': data, 'errors': errors})


@require_POST
def employee_logout(request):
    """/employee/logout/ — выход сотрудника → вход сотрудника."""
    logout(request)
    return redirect('employee_login')


@employee_required
@require_GET
def employee_home(request):
    """/employee/ — главная страница сотрудника.

    Руководитель и специалист по сопровождению: employee_home_manager.html
    (все сотрудники). Остальные: employee_home_staff.html
    (только свои сертификаты)."""
    is_manager, rows = _home_data(request.user)
    template = (
        'employee_home_manager.html' if is_manager else 'employee_home_staff.html'
    )
    return render(request, template, {
        'user_name': request.user.full_name or request.user.username,
        'certificates': rows,
    })


# =====================================================================
#  Добавление сертификата (кнопка «Добавить сертификат»)
# =====================================================================

# Виды сертификатов: единственные значения, доступные в форме
TYPE_WITH_EXPIRY = 'Имеет срок'
TYPE_PERPETUAL = 'Бессрочный'
_CERTIFICATE_TYPES = (
    (TYPE_WITH_EXPIRY, 'Сертификат с ограниченным сроком действия'),
    (TYPE_PERPETUAL, 'Сертификат без срока действия'),
)

# Значение поля «Сотрудник» в форме руководителя: «добавить себе»
SELF_CHOICE = 'self'

CERTIFICATE_FIELDS = ('employee', 'type', 'qualification',
                      'issue_date', 'expiry_date')


def _certificate_types():
    """Список видов сертификата: «Имеет срок» и «Бессрочный».
    Недостающие записи создаются в справочнике. У каждого вида
    выставляется флаг is_perpetual (используется в шаблоне)."""
    types = []
    for name, description in _CERTIFICATE_TYPES:
        cert_type = CertificateType.objects.filter(name=name).first()
        if cert_type is None:
            cert_type = CertificateType.objects.create(
                name=name, description=description)
        cert_type.is_perpetual = (name == TYPE_PERPETUAL)
        types.append(cert_type)
    return types


@employee_required
@require_http_methods(['GET', 'POST'])
def employee_certificate_add(request):
    """/employee/certificates/add/ — добавление сертификата.

    Руководитель / специалист по сопровождению (certificate_form_manager.html):
    выбирает «Себе» или любого другого активного сотрудника.
    Остальные сотрудники (certificate_form_staff.html):
    сертификат добавляется только им самим.

    Вид сертификата: «Имеет срок» (срок действия обязателен)
    или «Бессрочный» (срока нет, сертификат не истекает)."""
    user = request.user
    is_manager = _is_manager(user)

    # Запись сотрудника, связанная с учётной записью текущего пользователя
    own_employee = _active_employees().filter(account=user).first()

    if is_manager:
        # Остальные сотрудники; сам руководитель выбирается пунктом «Себе»
        employees = _active_employees()
        if own_employee is not None:
            employees = employees.exclude(pk=own_employee.pk)
    else:
        employees = None
        if own_employee is None:
            messages.error(
                request,
                'Ваша учётная запись не связана с активным сотрудником. '
                'Обратитесь к администратору.')
            return redirect('employee_home')

    types = _certificate_types()
    qualifications = Qualification.objects.order_by('name')
    data = {}
    errors = []

    if request.method == 'GET':
        # По умолчанию руководитель добавляет сертификат себе
        if is_manager and own_employee is not None:
            data['employee'] = SELF_CHOICE

    else:
        for name in CERTIFICATE_FIELDS:
            data[name] = request.POST.get(name, '').strip()
        upload = request.FILES.get('file')

        # --- сотрудник ---
        if is_manager:
            employee = None
            if not data['employee']:
                errors.append('Сотрудник: обязательное поле.')
            elif data['employee'] == SELF_CHOICE:
                if own_employee is None:
                    errors.append(
                        'Сотрудник: ваша учётная запись не связана с '
                        'активным сотрудником. Обратитесь к администратору.')
                else:
                    employee = own_employee
            else:
                employee = _pick(employees, data['employee'])
                if employee is None:
                    errors.append('Сотрудник: выберите из списка.')
        else:
            employee = own_employee  # чужой id из формы игнорируется

        # --- вид сертификата ---
        cert_type = next(
            (t for t in types if str(t.pk) == data['type']), None)
        if not data['type']:
            errors.append('Вид сертификата: обязательное поле.')
        elif cert_type is None:
            errors.append('Вид сертификата: выберите из списка.')

        # --- квалификация ---
        qualification = _pick(qualifications, data['qualification'])
        if not data['qualification']:
            errors.append('Квалификация: обязательное поле.')
        elif qualification is None:
            errors.append('Квалификация: выберите из списка.')

        # --- даты ---
        issue_date = expiry_date = None
        if not data['issue_date']:
            errors.append('Дата получения: обязательное поле.')
        else:
            try:
                issue_date = date.fromisoformat(data['issue_date'])
                if issue_date > date.today():
                    errors.append('Дата получения: не может быть в будущем.')
            except ValueError:
                errors.append('Дата получения: неверная дата.')

        # Срок действия: только для вида «Имеет срок».
        # Для «Бессрочный» значение из формы игнорируется.
        if cert_type is not None and not cert_type.is_perpetual:
            if not data['expiry_date']:
                errors.append(
                    'Срок действия: обязательное поле для вида «Имеет срок».')
            else:
                try:
                    expiry_date = date.fromisoformat(data['expiry_date'])
                except ValueError:
                    errors.append('Срок действия: неверная дата.')

        if issue_date and expiry_date and expiry_date < issue_date:
            errors.append('Срок действия: не может быть раньше даты получения.')

        # --- файл (PDF или PNG, до 30 МБ — проверяет validate_certificate_file) ---
        if upload is None:
            errors.append('Файл: прикрепите файл сертификата.')
        else:
            try:
                validate_certificate_file(upload)
            except ValidationError as exc:
                errors.extend(f'Файл: {m}' for m in exc.messages)

        if not errors:
            certificate = Certificate.objects.create(
                employee=employee,
                type=cert_type,
                qualification=qualification,
                issue_date=issue_date,
                expiry_date=expiry_date,  # None — бессрочный
                file=upload,
                status=_status_object(expiry_date),
            )
            # Имя сотрудника в сообщении — только если сертификат добавлен
            # другому человеку (не самому себе)
            for_other = is_manager and employee.pk != getattr(
                own_employee, 'pk', None)
            messages.success(
                request,
                f'Сертификат «{certificate.type.name}» добавлен'
                + (f' сотруднику «{employee.full_name}».' if for_other else '.'))
            return redirect('employee_home')

    template = (
        'certificate_form_manager.html' if is_manager
        else 'certificate_form_staff.html'
    )
    return render(request, template, {
        'user_name': user.full_name or user.username,
        'data': data,
        'errors': errors,
        'employees': employees,
        'own_employee': own_employee,
        'self_choice': SELF_CHOICE,
        'types': types,
        'qualifications': qualifications,
    })


# =====================================================================
#  Отчёты: страница выбора формата, Excel, PDF
# =====================================================================

_PDF_FONT = 'ReportFont'
_FONT_CANDIDATES = [
    Path(settings.BASE_DIR) / 'static' / 'fonts' / 'DejaVuSans.ttf',
    Path('C:/Windows/Fonts/arial.ttf'),
    Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),
]


def _register_pdf_font():
    """Регистрирует шрифт с кириллицей (один раз)."""
    if _PDF_FONT in pdfmetrics.getRegisteredFontNames():
        return _PDF_FONT
    for path in _FONT_CANDIDATES:
        if path.exists():
            pdfmetrics.registerFont(TTFont(_PDF_FONT, str(path)))
            return _PDF_FONT
    raise RuntimeError(
        'Не найден шрифт с кириллицей. Положите DejaVuSans.ttf '
        'в static/fonts/.')


def _fmt_date(d):
    return d.strftime('%d.%m.%Y') if d else ''


def _expiry_text(row):
    """Срок действия для отчёта: дата, «Бессрочный» (есть сертификат,
    но нет срока) или пустая строка (у сотрудника нет сертификатов)."""
    if row['expiry_date']:
        return _fmt_date(row['expiry_date'])
    return NO_EXPIRY_TEXT if row.get('certificate_id') else ''


def _report_table(user):
    """Возвращает (заголовок, шапка, строки) — те же колонки, что на главной."""
    is_manager, rows = _home_data(user)

    if is_manager:
        title = 'Отчёт по сертификатам сотрудников'
        headers = ['ФИО сотрудника', 'Должность', 'Квалификация',
                   'Вид сертификата', 'Срок действия', 'Файл', 'Статус']
        data = [[r['full_name'], r['position'], r['qualification'], r['type'],
                 _expiry_text(r), r['file_name'], r['status']]
                for r in rows]
    else:
        title = 'Отчёт по моим сертификатам'
        headers = ['Дата получения', 'Вид сертификата', 'Срок действия',
                   'Прикреплённый файл']
        data = [[_fmt_date(r['issue_date']), r['type'],
                 _expiry_text(r), r['file_name']]
                for r in rows]
    return title, headers, data


@employee_required
@require_GET
def employee_report(request):
    """/employee/report/ — страница скачивания отчётов (Excel или PDF)."""
    is_manager, rows = _home_data(request.user)

    context = {
        'user_name': request.user.full_name or request.user.username,
        'certificates_count': sum(1 for r in rows if r.get('certificate_id')),
    }
    if is_manager:
        context['employees_count'] = len({r['employee_id'] for r in rows})
        template = 'employee_report_manager.html'
    else:
        template = 'employee_report_staff.html'
    return render(request, template, context)


@employee_required
@require_GET
def employee_report_excel(request):
    """/employee/report/excel/ — отчёт в формате .xlsx."""
    title, headers, data = _report_table(request.user)

    wb = Workbook()
    ws = wb.active
    ws.title = 'Отчёт'

    side = Side(style='thin')
    border = Border(left=side, right=side, top=side, bottom=side)
    center = Alignment(horizontal='center', vertical='center', wrap_text=True)

    ws.append(headers)
    for row in data:
        ws.append(row)

    for row in ws.iter_rows():
        for cell in row:
            cell.border = border
            cell.alignment = center
    for cell in ws[1]:
        cell.font = Font(bold=True)

    for idx, header in enumerate(headers, start=1):
        longest = max([len(str(header))] + [len(str(r[idx - 1])) for r in data])
        ws.column_dimensions[get_column_letter(idx)].width = min(max(longest + 4, 16), 45)
    ws.freeze_panes = 'A2'

    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = (
        f'attachment; filename="report_{date.today().isoformat()}.xlsx"')
    wb.save(response)
    return response


@employee_required
@require_GET
def employee_report_pdf(request):
    """/employee/report/pdf/ — отчёт в формате PDF."""
    title, headers, data = _report_table(request.user)
    try:
        font = _register_pdf_font()
    except RuntimeError as exc:
        logger.error(exc)
        return HttpResponse(str(exc), status=500,
                            content_type='text/plain; charset=utf-8')

    head_style = ParagraphStyle('head', fontName=font, fontSize=10, leading=12,
                                alignment=1, textColor=colors.black)
    cell_style = ParagraphStyle('cell', fontName=font, fontSize=9, leading=11,
                                alignment=1)
    title_style = ParagraphStyle('title', fontName=font, fontSize=16, leading=20)
    date_style = ParagraphStyle('date', fontName=font, fontSize=10, leading=12)

    table_rows = [[Paragraph(escape(h), head_style) for h in headers]]
    for row in data:
        table_rows.append([Paragraph(escape(str(v)), cell_style) for v in row])

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=landscape(A4), title=title,
        leftMargin=20, rightMargin=20, topMargin=25, bottomMargin=25)

    table = Table(table_rows, repeatRows=1)
    table.setStyle(TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e6e6e6')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))

    doc.build([
        Paragraph(escape(title), title_style),
        Paragraph(f'Дата формирования: {date.today().strftime("%d.%m.%Y")}', date_style),
        Spacer(1, 12),
        table,
    ])

    response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
    response['Content-Disposition'] = (
        f'attachment; filename="report_{date.today().isoformat()}.pdf"')
    return response