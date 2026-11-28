from django.db import migrations

ROLES = [
    'Администратор',
    'Руководитель',
    'Менеджер по продажам',
    'Клиент-менеджер',
    'Специалист по сопровождению',
]

STATUSES = ['Действителен', 'Истекает', 'Просрочен']


def seed(apps, schema_editor):
    Role = apps.get_model('employees', 'Role')
    CertificateStatus = apps.get_model('employees', 'CertificateStatus')
    for name in ROLES:
        Role.objects.get_or_create(name=name)
    for name in STATUSES:
        CertificateStatus.objects.get_or_create(name=name)


def unseed(apps, schema_editor):
    Role = apps.get_model('employees', 'Role')
    CertificateStatus = apps.get_model('employees', 'CertificateStatus')
    Role.objects.filter(name__in=ROLES).delete()
    CertificateStatus.objects.filter(name__in=STATUSES).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('employees', '0002_employee_account'),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]