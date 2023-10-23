from django.http import (
    HttpResponseNotFound,
    HttpResponseBadRequest,
    JsonResponse,
)
from django.views import View
from django.db.models import Min, Max, Count, Sum, Func, F
from django.utils.decorators import method_decorator
from django.views.decorators.cache import cache_page
from django.core.paginator import Paginator, EmptyPage
from django.contrib.postgres.search import SearchHeadline

from rest_framework.views import APIView

import ast
import json
import datetime
import pandas as pd
from collections import Counter
from sklearn.feature_extraction.text import CountVectorizer

from .models import Sitting, ParliamentaryCycle, Speech
from .serializers import SittingSerializer

WINDOW_CHAR_SIZE = 120
DEFAULT_PAGE_SIZE = 9
TOP_K_FREQ = 20
TOP_N_SPEAKERS = 5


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


from django.db.models import Q


def handle_search_params(request):
    # TODO: cache this
    max_term = ParliamentaryCycle.objects.aggregate(Max("term"))["term__max"]
    term_start_date = ParliamentaryCycle.objects.filter(
        house=0, term=max_term
    ).aggregate(Min("start_date"))["start_date__min"]

    # get query parameters and create filter object that can be applied to queryset
    filter_obj = Q()

    # common mandatory filters:
    # date_start (start of current term), date_end (today), window_size
    house = request.query_params.get("house", "dewan-rakyat")
    house_int = ParliamentaryCycle.get_integer_value(house)
    filter_obj &= Q(sitting__cycle__house=house_int)
    date_start = request.query_params.get("start_date", term_start_date)
    filter_obj &= Q(sitting__date__gte=date_start)
    date_end = request.query_params.get("end_date", datetime.date.today())
    filter_obj &= Q(sitting__date__lte=date_end)

    window_size = int(request.query_params.get("window_size", WINDOW_CHAR_SIZE))

    # common filters: party, sex, age-group, ethnicity, state
    party = request.query_params.get("party")
    if party:
        filter_obj &= Q(author__party=party)
    # TODO: fill up the rest of the filters

    # if q exists: keyword search (what did who say?)
    query = request.query_params.get("q")
    if query:
        query = query.lower().strip()
        filter_obj &= Q(speech_vector=query)

    # if MP id exists: specific MP search (who said what?)
    # mp_id = request.query_params.get("mp_id")
    # if mp_id:
    #     filter_obj &= Q(speaker_id=mp_id)

    return filter_obj, window_size, query


class SearchPlotView(APIView):
    """
    Keyword search: returns the frequency of a keyword based on date range.
    Entity search: returns the count of speeches in date range.
    """

    @method_decorator(cache_page(60 * 60 * 2))
    def get(self, request):
        filters, _, query = handle_search_params(request)
        queryset = Speech.objects.filter(filters)

        if query:
            # filter by keyword - calcuate frequency
            speeches = (
                queryset.values("sitting__date")
                .annotate(count=Count("speech_id"))
                .order_by("sitting__date")
            )
        else:
            # filter by entity - calculate sum of words
            speeches = (
                queryset.values("sitting__date")
                .annotate(count=Sum("length"))
                .order_by("sitting__date")
            )

        # calculate top N speakers
        top_speakers = (
            queryset.values("speaker")
            .annotate(count=Count("speaker"))
            .order_by("-count")[:TOP_N_SPEAKERS]
        )
        top_speakers_list = [{row["speaker"]: row["count"]} for row in top_speakers]

        # calculate top word frequencies for word bubble
        # subcorpus = queryset.annotate(
        #     array=Func(F("speech_tokens"), function="unnest")
        # ).values_list("array", flat=True)

        # combined word_freq, slower TODO: fix this
        wf = queryset.values_list("word_freq", flat=True)
        wf_list = [Counter(ast.literal_eval(wfd)) for wfd in wf]
        X = sum(wf_list, Counter())
        word_freq_dict = dict(X.most_common(TOP_K_FREQ))

        # use CountVectorizer - n-grams but slower
        # cv = CountVectorizer(ngram_range=(1, 3))
        # X = cv.fit_transform(list(subcorpus))
        # df_bow = pd.DataFrame(X.toarray(), columns=cv.get_feature_names_out())
        # word_freq_dict = (
        #     df_bow.sum().sort_values(ascending=False)[:TOP_K_FREQ].to_dict()
        # )

        if not speeches:
            return HttpResponseNotFound("No speeches found with the given filters.")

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
            "total_results": int(dfc["freq"].sum()),
            "top_word_freq": word_freq_dict,
            "top_speakers": top_speakers_list,
        }
        return JsonResponse(res)


class SearchResultsList(APIView):
    """
    Live search API endpoint that returns matching speeches based on query parameters.
    Keyword search: Query by keyword q
    Entity search: Query by entity/group
    Sorted by recency.
    """

    @method_decorator(cache_page(60 * 60 * 2))
    def get(self, request) -> JsonResponse:
        filters, window_size, query = handle_search_params(request)

        queryset = Speech.objects.filter(filters)
        if query:
            search_headline = SearchHeadline(
                "speech",
                query,
                start_sel="==",
                stop_sel="==",
                min_words=window_size - 10,
                max_words=window_size,
            )
            queryset = queryset.annotate(headline=search_headline)

        queryset = queryset.order_by("-sitting__date").values(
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
                    "trimmed_speech": speech[
                        "headline"
                    ],  # TODO: only for keyword search
                    "sitting": {
                        "date": speech["sitting__date"],
                        "term": speech["sitting__cycle__term"],
                        "session": speech["sitting__cycle__session"],
                        "meeting": speech["sitting__cycle__meeting"],
                    },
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
