from django.urls import path
from .views import CatalogueView, SearchResultsList, HansardView

urlpatterns = [
    path("catalogue/", CatalogueView.as_view(), name="catalogue"),
    path("search/", SearchResultsList.as_view(), name="search"),
    path("sitting/<int:sitting_id>/", HansardView.as_view(), name="sitting"),
]
