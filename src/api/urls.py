from django.urls import path
from .views import (
    CatalogueView,
    SearchResultsList,
    HansardView,
    SearchPlotView,
    AttendanceView,
    health_check,
)

urlpatterns = [
    path("catalogue/", CatalogueView.as_view(), name="catalogue"),
    path("search/", SearchResultsList.as_view(), name="search"),
    path("search-plot/", SearchPlotView.as_view(), name="search-plot"),
    path("sitting/", HansardView.as_view(), name="sitting"),
    path("attendance/", AttendanceView.as_view(), name="attendance"),
    path("health/", health_check, name="health"),
]
