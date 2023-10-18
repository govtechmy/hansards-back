from django.http import (
    HttpResponseNotFound,
    HttpResponseBadRequest,
    JsonResponse,
)
from django.views import View
from django.db.models import Min, Max, Count
from django.utils.decorators import method_decorator
from django.views.decorators.cache import cache_page
from django.core.paginator import Paginator, EmptyPage
from django.contrib.postgres.search import SearchHeadline

from rest_framework.views import APIView

import json
import datetime
import pandas as pd

from .models import Sitting, ParliamentaryCycle, Speech
from .serializers import SittingSerializer

WINDOW_CHAR_SIZE = 120
DEFAULT_PAGE_SIZE = 9


class HansardView(APIView):
    """
    Return speeches and metadata for a single sitting.
    """

    def get(self, request) -> JsonResponse:
        house = request.query_params.get("house")
        house_int = ParliamentaryCycle.get_integer_value(house)
        if house_int is None:
            return HttpResponseBadRequest("House type not valid.")

        date = request.query_params.get("date")
        try:
            date_dt = datetime.datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            return HttpResponseBadRequest(
                "Invalid date format. Date should be in YYYY-MM-DD format."
            )

        try:
            sitting = Sitting.objects.get(date=date_dt, cycle__house=house_int)
        except Sitting.DoesNotExist:
            return HttpResponseNotFound("Sitting ID does not exist.")

        data = {
            "meta": SittingSerializer(sitting).data,
            "speeches": json.loads(sitting.speech_data),
        }
        return JsonResponse(data)


def handle_search_params(request):
    query = request.query_params.get("q")
    if not query:
        return HttpResponseBadRequest("Missing required parameter 'q'.")
    else:
        query = query.lower().strip()
    window_size = int(request.query_params.get("window_size", WINDOW_CHAR_SIZE))
    house = request.query_params.get("house", "dewan-rakyat")
    house_int = ParliamentaryCycle.get_integer_value(house)
    return query, window_size, house_int


class SearchPlotView(APIView):
    """
    Keyword search: returns the frequency of a keyword based on date range.
    Entity search: returns the count of speeches in date range.
    """

    @method_decorator(cache_page(60 * 60 * 2))
    def get(self, request):
        query, _, house_int = handle_search_params(request)

        # filter by keyword
        speeches = (
            Speech.objects.filter(speech_vector=query)
            .filter(sitting__cycle__house=house_int)
            .values("sitting__date")
            .annotate(count=Count("speech_id"))
            .order_by("sitting__date")
        )

        # TODO: filter by entity (MP, state, etc)

        if not speeches:
            return HttpResponseNotFound("No speeches found with the given query.")

        chart_data = {"date": [], "freq": []}
        for row in speeches:
            chart_data["date"].append(row["sitting__date"])  # sitting__date year_month
            chart_data["freq"].append(row["count"])

        dfc = pd.DataFrame(chart_data)
        dfc["date"] = pd.to_datetime(dfc.date)
        # # fill missing dates
        dfc = dfc.set_index("date").resample("D").asfreq()
        dfc = dfc.fillna(0).astype(int).reset_index()
        dfc["date"] = dfc.date.dt.strftime("%Y-%m-%d")
        res = {
            "chart_data": dfc.to_dict(orient="list"),
            "total": int(dfc["freq"].sum()),
        }
        return JsonResponse(res)


class SearchResultsList(APIView):
    """
    Keyword search API endpoint that returns matching speeches based on query parameters.
    Sorted by recency.
    """

    @method_decorator(cache_page(60 * 60 * 2))
    def get(self, request) -> JsonResponse:
        query, window_size, house_int = handle_search_params(request)
        search_headline = SearchHeadline(
            "speech",
            query,
            start_sel="==",
            stop_sel="==",
            min_words=window_size - 10,
            max_words=window_size,
        )
        queryset = (
            Speech.objects.filter(sitting__cycle__house=house_int)
            .filter(speech_vector=query)
            .annotate(headline=search_headline)
            .order_by("-sitting__date")
            # .prefetch_related("sitting")
            .values(
                "speech_id",
                "speaker",
                "speech",
                "timestamp",
                "sitting__date",
                "sitting__cycle__term",
                "sitting__cycle__session",
                "sitting__cycle__meeting",
                "headline",
            )
        )
        if not queryset:
            return HttpResponseNotFound("No speeches found with the given query.")

        # paginate the queryset
        page = request.query_params.get("page")
        paginator = Paginator(
            queryset, request.query_params.get("page_size", DEFAULT_PAGE_SIZE)
        )

        try:
            results = paginator.page(page)
        except EmptyPage:
            results = paginator.page(paginator.num_pages)

        speech_list = []
        for speech in results:
            if speech["speech"] is None:
                continue
            speech_list.append(
                {
                    "id": speech["speech_id"],
                    "speaker": speech["speaker"],
                    # "speech": speech.speech,
                    "trimmed_speech": speech["headline"],
                    "sitting": {
                        "date": speech["sitting__date"],
                        "term": speech["sitting__cycle__term"],
                        "session": speech["sitting__cycle__session"],
                        "meeting": speech["sitting__cycle__meeting"],
                    },
                    # "highlight_start": highlight_start,
                }
            )
        res = {
            "results": speech_list,
            "count": paginator.count,
            "next": results.next_page_number() if results.has_next() else None,
            "previous": results.previous_page_number()
            if results.has_previous()
            else None,
        }
        return JsonResponse(res)


class CatalogueView(View):
    """
    API endpoint that returns a list of sittings by house.
    """

    @method_decorator(cache_page(60 * 60 * 48))
    def get(self, request) -> JsonResponse:
        """
        Returns a JSON response containing a list of sittings based on query parameters.

        Query Parameters:
        house: 0 for Dewan Rakyat, 1 for Dewan Negara

        Response Format:
        {
            "catalogue_list": {  # list of sitting files
                "<term>": {  # term
                    "<session>": {  # session
                        "<meeting>": {  # meeting
                            "start_date": "<start_date>",
                            "end_date": "<end_date>",
                            "sitting_list": [  # list of sittings
                                {
                                    "date": "<date>",
                                    "volume": <volume>,
                                    "filename": "<filename>",
                                    "download_count": <download_count>,
                                    "view_count": <view_count>,
                                    "cite_count": <cite_count>
                                },
                                ...
                            ]
                        },
                        ...
                    },
                    ...
                },
                ...
            }
        }
        """
        # get query parameters, default DR
        house_type = request.GET.get("house", "dewan-rakyat")

        # filter Sitting model based on query parameters
        sittings = Sitting.objects.filter(
            cycle__house=ParliamentaryCycle.get_integer_value(house_type)
        ).order_by("date")

        # build nested term -> session -> meeting structure
        cycles = ParliamentaryCycle.objects.filter(
            house=ParliamentaryCycle.get_integer_value(house_type)
        )
        terms = cycles.values("term").annotate(
            start_date=Min("start_date"),
            end_date=Max("end_date"),
        )
        cycle_map = {
            term["term"]: {
                "start_date": term["start_date"],
                "end_date": term["end_date"],
            }
            for term in terms
        }
        sessions = cycles.values("term", "session").annotate(
            start_date=Min("start_date"),
            end_date=Max("end_date"),
        )
        for session in sessions:
            cycle_map[session["term"]][session["session"]] = {
                "start_date": session["start_date"],
                "end_date": session["end_date"],
            }

        meetings = cycles.values("term", "session", "meeting").annotate(
            start_date=Min("start_date"),
            end_date=Max("end_date"),
        )
        for meeting in meetings:
            cycle_map[meeting["term"]][meeting["session"]][meeting["meeting"]] = {
                "start_date": meeting["start_date"],
                "end_date": meeting["end_date"],
                "sitting_list": [],
            }

        data = {"catalogue_list": cycle_map, "total_count": sittings.count()}

        for sitting in sittings:
            term = sitting.cycle.term
            session = sitting.cycle.session
            meeting = sitting.cycle.meeting

            data["catalogue_list"][term][session][meeting]["sitting_list"].append(
                SittingSerializer(sitting).data
            )

        return JsonResponse(data)
