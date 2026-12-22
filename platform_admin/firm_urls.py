from django.urls import path

from platform_admin import firm_support as views

urlpatterns = [
    path("tickets/", views.TicketsView.as_view(), name="support-ticket-list"),
    path("tickets/<int:number>/", views.TicketView.as_view(), name="support-ticket-detail"),
    path("tickets/<int:number>/reply/", views.ReplyView.as_view(), name="support-ticket-reply"),
    path("tickets/<int:number>/resolve/", views.ResolveView.as_view(), name="support-ticket-resolve"),
    path("tickets/<int:number>/live/", views.LiveView.as_view(), name="support-ticket-live"),
    path("tickets/<int:number>/files/<uuid:file_id>/", views.FileView.as_view(), name="support-ticket-file"),
]
