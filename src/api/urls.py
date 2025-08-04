from django.urls import path
from .views import (
    CatalogueView,
    SearchResultsList,
    HansardView,
    SearchPlotView,
    AttendanceView,
    ParliamentaryCycleCreateView,
    SpeechView,
    AuthorHistoryView,
    AuthorView,
    AutocompleteView,
    health_check,
)
from .summary_views import (
    SummaryView,
    SummaryStatusView,
    BulkSummaryView,
)

urlpatterns = [
    path("catalogue/", CatalogueView.as_view(), name="catalogue"),
    path("search/", SearchResultsList.as_view(), name="search"),
    path("search-plot/", SearchPlotView.as_view(), name="search-plot"),
    path("autocomplete/", AutocompleteView.as_view(), name="autocomplete"),
    path("sitting/", HansardView.as_view(), name="sitting"),
    path("speech/", SpeechView.as_view(), name="speech"),
    path("attendance/", AttendanceView.as_view(), name="attendance"),
    path(
        "parliamentary-cycle/",
        ParliamentaryCycleCreateView.as_view(),
        name="parliamentary-cycle-create",
    ),
    path("author-history/", AuthorHistoryView.as_view(), name="author-history"),
    path("author/", AuthorView.as_view(), name="author"),
    path("health/", health_check, name="health"),
    
    # Summary endpoints
    path("summary/", SummaryView.as_view(), name="summary"),
    path("summary/status/", SummaryStatusView.as_view(), name="summary-status"),
    path("summary/bulk/", BulkSummaryView.as_view(), name="summary-bulk"),
]
