from django.urls import path
from . import views

urlpatterns = [
    path('', views.dashboard_view, name='dashboard'),

    path('upload/', views.upload, name='upload_file'),
    path('documents/', views.all_documents, name='all_documents'),
    path('documents/export/', views.export_csv, name='export_csv'),
    path('activity/', views.activity_log, name='activity_log'),
    path('revoke/<str:hash_value>/', views.revoke_document, name='revoke_document'),
    path('print/<str:hash_value>/', views.print_sheet, name='print_sheet'),
    path('retry/<str:hash_value>/', views.retry_registration, name='retry_registration'),
    path('chain-status/', views.chain_status, name='chain_status'),
    path('verify/', views.verify, name='verify_page'),

    path('register/', views.register, name='register'),
    path('login/', views.login, name='login'),
    path('logout/', views.logout, name='logout'),

    path('detail/<str:hash_value>/', views.file_detail, name='file_detail'),
    path('instructions/', views.instructions, name='instructions'),

]