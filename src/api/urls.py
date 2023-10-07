from django.urls import path
from .views import CatalogueView

urlpatterns = [
    path("catalogue/", CatalogueView.as_view(), name="catalogue"),
]
