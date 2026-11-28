from django.contrib import admin

from .models import (
    Account, Certificate, CertificateArchive, CertificateStatus,
    CertificateType, Employee, EmployeeArchive, EmployeeQualification,
    Position, Qualification, Role,
)


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display = ('username', 'full_name', 'email', 'role', 'position', 'is_staff')
    list_filter = ('role',)
    search_fields = ('username', 'full_name', 'email')
    readonly_fields = ('password', 'last_login', 'registered_at')
    fieldsets = (
        (None, {'fields': ('username', 'password')}),
        ('Личные данные', {'fields': ('full_name', 'birth_date', 'email', 'position', 'role')}),
        ('Права', {'fields': ('is_active', 'is_staff', 'is_superuser')}),
        ('Даты', {'fields': ('registered_at', 'last_login')}),
    )


@admin.register(Employee)
class EmployeeAdmin(admin.ModelAdmin):
    list_display = ('full_name', 'position', 'email', 'hire_date', 'account')
    search_fields = ('full_name', 'email')


@admin.register(Certificate)
class CertificateAdmin(admin.ModelAdmin):
    list_display = ('employee', 'type', 'qualification', 'expiry_date', 'status')
    list_filter = ('status', 'type')


admin.site.register([
    Role, Position, Qualification, EmployeeQualification,
    CertificateType, CertificateStatus, EmployeeArchive, CertificateArchive,
])