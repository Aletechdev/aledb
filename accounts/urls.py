from django.urls import include, re_path, reverse_lazy
from django.contrib.auth import views as auth_views

app_name = 'accounts'

urlpatterns = [
    re_path(r'^login/$', auth_views.LoginView.as_view(), {'next_page': '/'}, name='login'),
    re_path(r'^logout/$', auth_views.LogoutView.as_view(), {'next_page': '/'}, name='logout'),
    # Password change for every logged-in user. /admin/password_change/ admits staff only, so a
    # normal user could not change the temporary password they were given. The templates are under
    # accounts/ on purpose: registration/password_change_form.html is the name the admin's own
    # page uses, and a file of that name in templates/ would replace it too.
    re_path(r'^password_change/$',
            auth_views.PasswordChangeView.as_view(
                template_name='accounts/password_change_form.html',
                success_url=reverse_lazy('accounts:password_change_done')),
            name='password_change'),
    re_path(r'^password_change/done/$',
            auth_views.PasswordChangeDoneView.as_view(
                template_name='accounts/password_change_done.html'),
            name='password_change_done'),
]
