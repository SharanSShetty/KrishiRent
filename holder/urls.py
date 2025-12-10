from django.urls import path
from . import views

urlpatterns = [
    path('', views.index, name='index'),
    path('login/', views.email_login, name='email_login'),
    path('verify/', views.verify_otp, name='verify_otp'),
    path('home/', views.home, name='home'),
    path('logout/', views.logout, name='logout'),
    path('resend-otp/', views.resend_otp, name='resend_otp'),
    path('add/', views.add_equipment, name='add_equipment'),
    path('success/', views.equipment_success, name='equipment_success'),
    path('handlee/', views.manage_equipment, name='manage_equipment'),
    path('equipment/<int:equipment_id>/delete/', views.delete_equipment, name='delete_equipment'),
    path('delete-equipment-image/', views.delete_equipment_image, name='delete_equipment_image'),
    path('blocked/', views.blocked_page, name='blocked_page'),
    path('chatbot/', views.chatbot_view, name='chatbot'),
    path('upload_file/', views.upload_file, name='upload_file'),
    path('chat/', views.chat_interface, name='chat_interface'),
    path('rental-requests/', views.rental_requests_view, name='rental_requests_view'),
    path('rental-requests/<int:request_id>/update-to-date/', views.update_rental_to_date, name='update_rental_to_date'),
    path('rental-requests/<int:request_id>/<str:action>/', views.update_rental_request_status, name='update_rental_request_status'),
    path('booked-equipments/', views.booked_equipments_view, name='booked_equipments_view'),
    path('sold-equipments/', views.sold_equipments_view, name='sold_equipments_view'),
    path('feedback/', views.seller_complaints_reviews, name='seller_complaints_reviews'),
]
