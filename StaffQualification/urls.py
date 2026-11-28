from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path

from employees import views

urlpatterns = [
    path('admin/', admin.site.urls),

    # ---------- администратор: вход и регистрация ----------
    path('panel/enter/', views.panel_entry, name='panel_entry'),
    path('panel/register-admin/', views.panel_register, name='panel_register'),
    path('panel/login/', views.panel_login, name='panel_login'),
    path('panel/logout/', views.panel_logout, name='panel_logout'),

    # ---------- администратор: панель ----------
    path('panel/', views.panel_home, name='panel_home'),

    # сотрудники
    path('panel/employees/add/', views.employee_add, name='employee_add'),
    path('panel/employees/update/', views.employee_update, name='employee_update'),
    path('panel/employees/<int:pk>/edit/', views.employee_edit, name='employee_edit'),

    # архивация
    path('panel/employees/archive/', views.employee_archive, name='employee_archive'),
    path('panel/employees/certificates-archive/', views.employee_certificates_archive,
         name='employee_certificates_archive'),
    path('panel/certificates/archive/', views.certificate_archive,
         name='certificate_archive'),

    # архив
    path('panel/archive/', views.archive_list, name='archive_list'),
    path('panel/archive/restore-employee/', views.employee_restore,
         name='employee_restore'),
    path('panel/archive/restore-certificate/', views.certificate_restore,
         name='certificate_restore'),

    # ---------- файлы ----------
    path('certificates/<int:pk>/download/', views.certificate_download,
         name='certificate_download'),

    # ---------- сотрудники ----------
    path('employee/enter/', views.employee_entry, name='employee_entry'),
    path('employee/login/', views.employee_login, name='employee_login'),
    path('employee/logout/', views.employee_logout, name='employee_logout'),
    path('employee/', views.employee_home, name='employee_home'),

    # добавление сертификата (руководитель, специалист и обычный сотрудник)
    path('employee/certificates/add/', views.employee_certificate_add,
         name='employee_certificate_add'),

    # ---------- отчёты ----------
    path('employee/report/', views.employee_report, name='employee_report'),
    path('employee/report/excel/', views.employee_report_excel,
         name='employee_report_excel'),
    path('employee/report/pdf/', views.employee_report_pdf,
         name='employee_report_pdf'),
]

urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)