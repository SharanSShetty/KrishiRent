from django.urls import path
from . import views

urlpatterns = [
    path('', views.login_view, name='login'),
    path('dashboard/', views.dashboard_view, name='dashboard_view'),
    path('admin_logout/', views.logout_view, name='admin_logout'),
    path('approve/', views.admin_approval, name='admin_approval'),
    path('approve/<int:equipment_id>/', views.approve_equipment, name='approve_equipment'),
    path('reject/<int:equipment_id>/', views.reject_equipment, name='reject_equipment'),
    path('controll/', views.admin_manage_equipment, name='admin_manage_equipment'),
    path('equipment/<int:equipment_id>/delete/', views.admin_delete_equipment, name='admin_delete_equipment'),
    path('sellers/', views.seller_list, name='seller_list'),
    path('toggle_block/<int:seller_id>/', views.toggle_block, name='toggle_block'),
    path('reset/', views.forgot_reset_view, name='forgot_reset'),
    path('feedback/', views.admin_feedback_view, name='admin_feedback_view'),
    path('feedback/clear/', views.admin_feedback_clear, name='admin_feedback_clear'),
]