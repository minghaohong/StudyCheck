from django.urls import path

from . import views

app_name = "statistics"

urlpatterns = [
    path("", views.statistics_page, name="statistics"),
    path("export.csv", views.export_csv, name="statistics-export"),
]
