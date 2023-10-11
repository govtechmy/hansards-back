from django.urls import path
from .views import CatalogueView, SearchResultsList

urlpatterns = [
    path("catalogue/", CatalogueView.as_view(), name="catalogue"),
    path("search/", SearchResultsList.as_view(), name="search"),
]
