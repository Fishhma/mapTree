from django.contrib.auth import views as auth_views
from django.urls import path

from . import accounts, onboarding, views
from .login_limit import LimitedAuthenticationForm

urlpatterns = [
    path("login/", auth_views.LoginView.as_view(redirect_authenticated_user=True,
                                                authentication_form=LimitedAuthenticationForm), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("invite/<str:code>/", accounts.register, name="register"),
    path("account/", accounts.account, name="account"),
    path("lang/<str:code>/", accounts.set_language, name="set-language"),
    path("jsi18n/", views.js_translations, name="jsi18n"),
    path("start/self/", onboarding.start_self, name="start-self"),
    path("start/gedcom/", onboarding.start_gedcom, name="start-gedcom"),
    path("", views.tree_page, name="tree"),
    path("people/<str:code>/", views.person_page, name="person-page"),
    path("people/<str:code>/materials/", views.add_material_view, name="person-add-material"),
    path("people/<str:code>/materials/<int:source_id>/delete/", views.delete_material_view,
         name="person-delete-material"),
    path("tree.svg", views.tree_svg, name="tree-svg"),
    path("tree/download/", views.download_tree, name="tree-download"),
    path("api/tree/", views.tree_api, name="tree-api"),
    path("api/people/<int:pk>/", views.person_api, name="person-api"),
    path("api/people/<int:pk>/add/", views.add_relative_api, name="person-add"),
]
