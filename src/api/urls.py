from django.urls import path
from .views import (
    CatalogueView,
    SearchResultsList,
    # HansardView,
    SearchPlotView,
    AttendanceView,
    SittingViewSet,
    ParliamentaryCycleViewSet,
    HansardUserViewSet,
    SpeechChunkViewSet,
)
from rest_framework import routers

router = routers.DefaultRouter()
router.register(r"users", HansardUserViewSet)
router.register(r"speech-chunks", SpeechChunkViewSet)

# sitting_list = SittingViewSet.as_view({"get": "list"})
sitting_detail = SittingViewSet.as_view({"get": "retrieve"})

urlpatterns = [
    path("catalogue/", CatalogueView.as_view(), name="catalogue"),
    path("search/", SearchResultsList.as_view(), name="search"),
    path("search-plot/", SearchPlotView.as_view(), name="search-plot"),
    # path(
    #     "sitting/", HansardView.as_view(), name="sitting"
    # ),
    # path("sittings/", sitting_list, name="sitting-list"),
    path("sittings/<str:house>/<str:date>/", sitting_detail, name="sitting-detail"),
    path(
        "cycles/", ParliamentaryCycleViewSet.as_view({"post": "create"}), name="cycles"
    ),
    path("attendance/", AttendanceView.as_view(), name="attendance"),
]

urlpatterns += router.urls
