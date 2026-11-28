from django.contrib.auth.models import (
    AbstractBaseUser,
    BaseUserManager,
    PermissionsMixin,
)
from django.db import models

from .roles import ROLE_PERMISSIONS
from .validators import validate_certificate_file


# ---------- Справочники ----------

class Role(models.Model):
    """Роль пользователя сайта."""
    name = models.CharField('Название роли', max_length=50)

    class Meta:
        verbose_name = 'Роль'
        verbose_name_plural = 'Роли'

    def __str__(self):
        return self.name


class Position(models.Model):
    """Должность."""
    name = models.CharField('Название должности', max_length=100)

    class Meta:
        verbose_name = 'Должность'
        verbose_name_plural = 'Должности'

    def __str__(self):
        return self.name


# ---------- Учётная запись (пользователь сайта) ----------

class AccountManager(BaseUserManager):
    use_in_migrations = True

    def _create(self, username, password, **extra):
        if not username:
            raise ValueError('Логин обязателен')
        extra['email'] = self.normalize_email(extra.get('email', ''))
        user = self.model(username=username, **extra)
        user.set_password(password)  # в базу попадает только хэш
        user.save(using=self._db)
        return user

    def create_user(self, username, password=None, **extra):
        extra.setdefault('is_staff', False)
        extra.setdefault('is_superuser', False)
        return self._create(username, password, **extra)

    def create_superuser(self, username, password=None, **extra):
        extra.setdefault('is_staff', True)
        extra.setdefault('is_superuser', True)
        return self._create(username, password, **extra)


class Account(AbstractBaseUser, PermissionsMixin):
    """Учётная запись: вход и регистрация."""
    username = models.CharField('Логин', max_length=50, unique=True)
    password = models.CharField('Хэш пароля', max_length=255)
    role = models.ForeignKey(
        Role, verbose_name='Роль', on_delete=models.PROTECT,
        null=True, blank=True,
    )
    full_name = models.CharField('ФИО', max_length=150)
    birth_date = models.DateField('Дата рождения')
    email = models.EmailField('Электронная почта', max_length=100, unique=True)
    position = models.ForeignKey(
        Position, verbose_name='Должность', on_delete=models.PROTECT,
        null=True, blank=True,
    )
    registered_at = models.DateTimeField('Дата регистрации', auto_now_add=True)

    # служебные поля Django
    is_active = models.BooleanField('Активна', default=True)
    is_staff = models.BooleanField('Доступ в admin', default=False)

    objects = AccountManager()

    USERNAME_FIELD = 'username'
    REQUIRED_FIELDS = ['full_name', 'birth_date', 'email']

    class Meta:
        verbose_name = 'Учётная запись'
        verbose_name_plural = 'Учётные записи'

    def __str__(self):
        return self.username

    @property
    def role_name(self):
        """Название роли или None, если роль не задана."""
        return self.role.name if self.role_id else None

    @property
    def role_permissions(self):
        """Набор прав по роли."""
        return ROLE_PERMISSIONS.get(self.role_name, set())

    def can(self, permission):
        """Суперпользователь (createsuperuser) может всё."""
        return self.is_superuser or permission in self.role_permissions

    def has_role(self, *names):
        return self.is_superuser or self.role_name in names


# ---------- Сотрудники и квалификации ----------

class Qualification(models.Model):
    """Квалификация."""
    name = models.CharField('Название квалификации', max_length=150)
    description = models.TextField('Описание', blank=True)

    class Meta:
        verbose_name = 'Квалификация'
        verbose_name_plural = 'Квалификации'

    def __str__(self):
        return self.name


class Employee(models.Model):
    """Сотрудник: человек, чьи сертификаты учитываются."""
    full_name = models.CharField('ФИО', max_length=150)
    position = models.ForeignKey(
        Position, verbose_name='Должность', on_delete=models.PROTECT,
    )
    email = models.EmailField('Электронная почта', max_length=100)
    hire_date = models.DateField('Дата приёма')
    account = models.OneToOneField(
        Account, verbose_name='Учётная запись', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='employee',
    )
    qualifications = models.ManyToManyField(
        Qualification,
        through='EmployeeQualification',
        verbose_name='Квалификации',
        blank=True,
    )

    class Meta:
        verbose_name = 'Сотрудник'
        verbose_name_plural = 'Сотрудники'

    def __str__(self):
        return self.full_name


class EmployeeQualification(models.Model):
    """Связь «Сотрудник — Квалификация» (многие ко многим)."""
    employee = models.ForeignKey(
        Employee, verbose_name='Сотрудник', on_delete=models.CASCADE,
    )
    qualification = models.ForeignKey(
        Qualification, verbose_name='Квалификация', on_delete=models.CASCADE,
    )
    assigned_date = models.DateField('Дата присвоения', null=True, blank=True)

    class Meta:
        verbose_name = 'Квалификация сотрудника'
        verbose_name_plural = 'Квалификации сотрудников'
        constraints = [
            models.UniqueConstraint(
                fields=['employee', 'qualification'],
                name='unique_employee_qualification',
            ),
        ]

    def __str__(self):
        return f'{self.employee} — {self.qualification}'


# ---------- Сертификаты ----------

class CertificateType(models.Model):
    """Вид сертификата."""
    name = models.CharField('Название вида', max_length=100)
    description = models.TextField('Описание')

    class Meta:
        verbose_name = 'Вид сертификата'
        verbose_name_plural = 'Виды сертификатов'

    def __str__(self):
        return self.name


class CertificateStatus(models.Model):
    """Статус сертификата: «Действителен», «Истекает», «Просрочен»."""
    name = models.CharField('Название статуса', max_length=50)

    class Meta:
        verbose_name = 'Статус сертификата'
        verbose_name_plural = 'Статусы сертификатов'

    def __str__(self):
        return self.name


class Certificate(models.Model):
    """Сертификат сотрудника."""
    employee = models.ForeignKey(
        Employee, verbose_name='Сотрудник', on_delete=models.CASCADE,
    )
    type = models.ForeignKey(
        CertificateType, verbose_name='Вид сертификата',
        on_delete=models.PROTECT,
    )
    qualification = models.ForeignKey(
        Qualification, verbose_name='Подтверждаемая квалификация',
        on_delete=models.PROTECT,
    )
    issue_date = models.DateField('Дата выдачи')
    expiry_date = models.DateField('Срок действия до', null=True, blank=True)
    file = models.FileField(
        'Файл (PDF или PNG, до 30 МБ)',
        upload_to='certificates/',
        validators=[validate_certificate_file],
    )
    status = models.ForeignKey(
        CertificateStatus, verbose_name='Статус сертификата',
        on_delete=models.PROTECT,
    )

    class Meta:
        verbose_name = 'Сертификат'
        verbose_name_plural = 'Сертификаты'

    def __str__(self):
        return f'{self.type} — {self.employee}'


# ---------- Архив ----------

class EmployeeArchive(models.Model):
    """Архив сотрудников."""
    employee = models.OneToOneField(
        Employee, verbose_name='Сотрудник', on_delete=models.CASCADE,
    )

    class Meta:
        verbose_name = 'Сотрудник в архиве'
        verbose_name_plural = 'Архив сотрудников'

    def __str__(self):
        return f'Архив: {self.employee}'


class CertificateArchive(models.Model):
    """Архив сертификатов."""
    certificate = models.OneToOneField(
        Certificate, verbose_name='Сертификат', on_delete=models.CASCADE,
    )

    class Meta:
        verbose_name = 'Сертификат в архиве'
        verbose_name_plural = 'Архив сертификатов'

    def __str__(self):
        return f'Архив: {self.certificate}'