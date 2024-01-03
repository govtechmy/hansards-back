from django.http import (
    HttpResponseNotFound,
    HttpResponseBadRequest,
    JsonResponse,
    HttpResponse,
)
from django.views import View
from django.db.models import (
    Min,
    Max,
    Count,
    Sum,
    Func,
    F,
    Q,
    FloatField,
    ExpressionWrapper,
    Value,
)
from django.db.models.functions import ExtractYear, Coalesce
from django.utils.decorators import method_decorator
from django.views.decorators.cache import cache_page
from django.core.paginator import Paginator, EmptyPage
from django.contrib.postgres.search import SearchHeadline, SearchQuery

from rest_framework.exceptions import MethodNotAllowed
from rest_framework.views import APIView
from rest_framework import permissions, viewsets, status

import ast
import json
import datetime
import pandas as pd
from collections import Counter
from sklearn.feature_extraction.text import CountVectorizer

from .models import (
    Sitting,
    ParliamentaryCycle,
    Speech,
    SpeechChunk,
    Author,
    AuthorHistory,
    Attendance,
    HansardUser,
)
from .serializers import (
    SittingSerializer,
    ParliamentaryCycleSerializer,
    HansardUserSerializer,
    SpeechChunkSerializer,
)

WINDOW_CHAR_SIZE = 120
DEFAULT_PAGE_SIZE = 9
TOP_K_FREQ = 20
TOP_N_SPEAKERS = 5


# class HansardView(APIView):
#     """
#     Return speeches and metadata for a single sitting.
#     """

#     def get(self, request) -> JsonResponse:
#         house = request.query_params.get("house")
#         house_int = ParliamentaryCycle.get_integer_value(house)
#         if house_int is None:
#             return HttpResponseBadRequest("House type not valid.")

#         date = request.query_params.get("date")
#         try:
#             date_dt = datetime.datetime.strptime(date, "%Y-%m-%d")
#         except ValueError:
#             return HttpResponseBadRequest(
#                 "Invalid date format. Date should be in YYYY-MM-DD format."
#             )

#         try:
#             sitting = Sitting.objects.get(date=date_dt, cycle__house=house_int)
#         except Sitting.DoesNotExist:
#             return HttpResponseNotFound("Sitting ID does not exist.")

#         data = {
#             "meta": SittingSerializer(sitting).data,
#             "speeches": json.loads(sitting.speech_data),
#         }
#         return JsonResponse(data)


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
        filter_obj &= Q(speech_vector=SearchQuery(query, config="english"))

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
        subcorpus = queryset.annotate(
            array=Func(F("speech_tokens"), function="unnest")
        ).values_list("array", flat=True)

        X = Counter(list(subcorpus))
        word_freq_dict = dict(X.most_common(TOP_K_FREQ))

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

    # @method_decorator(cache_page(60 * 60 * 2))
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
            "index",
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
                    "index": speech["index"],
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

        # for dropdown menu
        is_dropdown = request.GET.get("dropdown", None)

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
            }
            if not is_dropdown:
                cycle_map[meeting["term"]][meeting["session"]][meeting["meeting"]][
                    "sitting_list"
                ] = []

        data = {"catalogue_list": cycle_map, "total_count": sittings.count()}

        if not is_dropdown:
            for sitting in sittings:
                term = sitting.cycle.term
                session = sitting.cycle.session
                meeting = sitting.cycle.meeting

                data["catalogue_list"][term][session][meeting]["sitting_list"].append(
                    SittingSerializer(sitting).data
                )

        return JsonResponse(data)


age_groups = {
    30: "18-29",
    40: "30-39",
    50: "40-49",
    60: "50-59",
    70: "60-69",
    float("inf"): "70+",
}


def age_to_group(age):
    for key in sorted(age_groups.keys()):
        if age < key:
            return age_groups[key]
    return age_groups[max(age_groups.keys())]


def generate_barmeter_data(df, key):
    """Generate chart data for barmeters by grouping key"""
    return (
        df.groupby(key)
        .attendance_pct.mean()
        .reset_index()
        .apply(lambda row: {"x": row[key], "y": row["attendance_pct"]}, axis=1)
        .tolist()
    )


class AttendanceView(APIView):
    def get(self, request):
        """Returns attendance statistics by term, session or meeting."""

        # TODO: use generic handle_search_params function to replace this
        house = request.query_params.get("house", "dewan-rakyat")
        house_int = ParliamentaryCycle.get_integer_value(house)
        if house_int is None:
            return HttpResponseBadRequest("House type not valid.")

        term = request.query_params.get("term")
        session = request.query_params.get("session")
        meeting = request.query_params.get("meeting")

        # build filters matching house, term, session, meeting if provided
        sittings_filter = Q(cycle__house=house_int)
        sitting_annotation_filter = Q(attendance__sitting__cycle__house=house_int)
        if term:
            sittings_filter &= Q(cycle__term=term)
            sitting_annotation_filter &= Q(attendance__sitting__cycle__term=term)
        if session:
            sittings_filter &= Q(cycle__session=session)
            sitting_annotation_filter &= Q(attendance__sitting__cycle__session=session)
        else:
            # handle 14th parliament different due to partial data availability
            if term == "14":
                # if all sessions, only include session 4 onwards
                sittings_filter &= Q(cycle__session__gte=4)
                sitting_annotation_filter &= Q(
                    attendance__sitting__cycle__session__gte=4
                )
        if meeting:
            sittings_filter &= Q(cycle__meeting=meeting)
            sitting_annotation_filter &= Q(attendance__sitting__cycle__meeting=meeting)

        total_sittings = Sitting.objects.filter(sittings_filter).count()

        # Main query
        attendance_data = (
            AuthorHistory.objects.filter(sitting_annotation_filter)
            .annotate(
                total_attended=Count(
                    "attendance__attended", filter=Q(attendance__attended=True)
                ),
                attendance_pct=F("total_attended") * 100.0 / total_sittings,
            )
            .annotate(
                age=ExtractYear(datetime.datetime.now()) - F("author__birth_year")
            )
            .order_by("-attendance_pct")
            .values(
                "author__name",
                "author__ethnicity",
                "author__sex",
                "age",
                "party",
                "area__name",
                "total_attended",
                "attendance_pct",
            )
        )

        dfa = pd.DataFrame.from_records(attendance_data)
        dfa["total"] = total_sittings
        dfa["rank"] = dfa.attendance_pct.rank(ascending=False, method="min").astype(int)
        dfa["age_group"] = dfa["age"].apply(age_to_group)
        dfa = dfa.rename(
            columns={
                "author__name": "name",
                "author__ethnicity": "ethnicity",
                "author__sex": "sex",
                "area__name": "area",
            }
        )

        # if total attendend is zero, most likely no data
        if dfa.total_attended.sum() == 0:
            return HttpResponseNotFound(
                "No attendance data found with the given query."
            )

        dfa_party = (
            dfa.groupby("party")
            .agg(
                attendance_pct=("attendance_pct", "mean"),
                total_attended=("total_attended", "sum"),
                total=("total", "sum"),
                total_seats=("party", "count"),
            )
            .reset_index()
        )

        chart_data = {
            "sex": generate_barmeter_data(dfa, "sex"),
            "age": generate_barmeter_data(dfa, "age_group"),
            "ethnicity": generate_barmeter_data(dfa, "ethnicity"),
        }

        res = {
            "charts": chart_data,
            "tab_individual": dfa.to_dict(orient="records"),
            "tab_party": dfa_party.to_dict(orient="records"),
        }
        return JsonResponse(res)


class IsAdminUser(permissions.BasePermission):
    message = "Only admin users can access this."

    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.role == "admin"


class IsEditorUser(permissions.BasePermission):
    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.role == "editor"


class ParliamentaryCycleViewSet(viewsets.ModelViewSet):
    queryset = ParliamentaryCycle.objects.all()
    serializer_class = ParliamentaryCycleSerializer
    # permission_classes = [permissions.IsAuthenticated]

    # create new cycle


class SittingViewSet(viewsets.ModelViewSet):
    """
    This ViewSet automatically provides `list`, `create`, `retrieve`,
    `update` and `destroy` actions.

    Additionally we also provide an extra `highlight` action.
    """

    queryset = Sitting.objects.all()
    serializer_class = SittingSerializer

    def get_permissions(self):
        if self.action == "create":
            permission_classes = [IsAdminUser | IsEditorUser]

        return [permission() for permission in permission_classes]

    def get_current_user(self, request):
        return request.user

    # used by hansard catalogue viewer
    def retrieve(self, request, house, date):
        queryset = self.get_queryset()
        house_int = ParliamentaryCycle.get_integer_value(house)
        sitting = queryset.get(cycle__house=house_int, date=date)
        data = {
            "meta": SittingSerializer(sitting).data,
            "speeches": json.loads(sitting.speech_data),
        }
        return JsonResponse(data)

    # TODO: integrate catalague viewer with Sittings list view

    def create(self, request, *args, **kwargs):
        # create a new sitting for the first time
        current_user = self.get_current_user(request)
        request.data["last_updated_by"] = current_user

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)

        # create 10 min chunks based on start and end time
        start_time = serializer.data["start_time"]
        end_time = serializer.data["end_time"]
        start_time_dt = datetime.datetime.strptime(start_time, "%H:%M")
        end_time_dt = datetime.datetime.strptime(end_time, "%H:%M")
        timestamps = pd.date_range(
            start=start_time_dt, end=end_time_dt, freq="10min"
        ).time
        chunks = []
        for ts in timestamps:
            chunks.append(
                SpeechChunk(
                    sitting_id=serializer.data["sitting_id"],
                    timestamp=ts,
                )
            )
        SpeechChunk.objects.bulk_create(chunks)

        headers = self.get_success_headers(serializer.data)
        return HttpResponse(
            serializer.data, status=status.HTTP_201_CREATED, headers=headers
        )


class SpeechChunkViewSet(viewsets.ModelViewSet):
    """
    Only updates via API
    """

    queryset = SpeechChunk.objects.all()
    serializer_class = SpeechChunkSerializer
    permission_classes = [permissions.IsAuthenticated]

    # can be updated by reporters and above, everyone except guests

    def create(self, request, *args, **kwargs):
        raise MethodNotAllowed("POST")

    def update(self, request, *args, **kwargs):
        current_user = self.get_current_user(request)
        request.data["last_updated_by"] = current_user

        return super().create(request, *args, **kwargs)

    def get_current_user(self, request):
        return request.user


class HansardUserViewSet(viewsets.ModelViewSet):
    queryset = HansardUser.objects.all()
    serializer_class = HansardUserSerializer

    def get_permissions(self):
        if self.action == "create":
            # anyone authenticated can their own user record
            permission_classes = [permissions.IsAuthenticated]
        elif self.action in ["update", "partial_update"]:
            # only admin and editor can update user records
            permission_classes = [IsAdminUser | IsEditorUser]
        else:
            permission_classes = [permissions.IsAuthenticated]
        return [permission() for permission in permission_classes]

    def update(self, request, *args, **kwargs):
        # only admins can update their own roles and those of editors
        if request.user.role != "admin" and request.data.get("role") in [
            "admin",
            "editor",
        ]:
            return HttpResponseBadRequest(
                "Only admins can update their own role or the role of editors."
            )
        # editors can update the rest, so no further checks needed
        return super().update(request, *args, **kwargs)
