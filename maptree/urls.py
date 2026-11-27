from django.contrib import admin
from django.urls import include, path

from genealogy.views import media_file

admin.site.site_header = "mapTree — редактирование"
admin.site.site_title = "mapTree"
admin.site.index_title = "Данные древа"

urlpatterns = [
    path("admin/", admin.site.urls),
    # Сканы и фото отдаются только владельцу древа (а не всем подряд, как static() в DEBUG).
    path("media/<path:path>", media_file, name="media"),
    path("", include("genealogy.urls")),
]
