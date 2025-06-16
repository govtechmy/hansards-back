from django.http import (
    HttpResponseNotFound,
    HttpResponseBadRequest,
    JsonResponse,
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
from django.contrib.postgres.search import SearchHeadline, SearchQuery, SearchRank

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import IsAuthenticated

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
    Author,
    AuthorHistory,
    Attendance,
)
from .serializers import (
    SittingSerializer,
    ParliamentaryCycleSerializer,
    SpeechSerializer,
    AuthorSerializer,
    AuthorHistorySerializer,
)

WINDOW_CHAR_SIZE = 120
DEFAULT_PAGE_SIZE = 9
TOP_K_FREQ = 20
TOP_N_SPEAKERS = 5

import logging

logger = logging.getLogger(__name__)


def _add_to_result(levels, data, result):
    # If no heading, append data directly to result
    if not any(levels):
        result.append(data)
        return

    # For cases with headings
    current_level = result
    for level in levels:
        if not level:  # Skip empty levels
            continue

        # Check if current level has the heading
        found = False
        for item in current_level:
            if level in item:
                current_level = item[level]
                found = True
                break

        # If not found, create new entry
        if not found:
            new_entry = {level: []}
            current_level.append(new_entry)
            current_level = new_entry[level]

    # Append the data
    current_level.append(data)


def _speeches_to_json(speech_data: list[dict]):
    # df_sitting = pd.DataFrame(json.loads(speech_data))
    result = []
    for row in speech_data:
        speech_dict = {
            "speech": row["proc_speech"],
            "author": row["author"] if pd.notna(row["author"]) else None,
            "author_id": int(row["speaker"]) if pd.notna(row["speaker"]) else None,
            "timestamp": row["timestamp"],
            "is_annotation": row["is_annotation"],
            "index": row["index"],
        }

        # Create a list with levels
        levels = [
            level
            for level in [row["level_1"], row["level_2"], row["level_3"]]
            if pd.notna(level)
        ]

        # Add to result
        _add_to_result(levels, speech_dict, result)
    return result


class HansardView(APIView):
    """
    GET: Return speeches and metadata for a single sitting.
    POST: Create a new Sitting record together with Speech records.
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

    def post(self, request):
        # Check if a Sitting with the same filename already exists
        existing_sitting = None
        try:
            existing_sitting = Sitting.objects.get(
                filename=request.data.get("filename")
            )
        except Sitting.DoesNotExist:
            # No existing sitting found, proceed with create workflow
            pass

        # Use the serializer in update mode if existing sitting found, otherwise in create mode
        if existing_sitting:
            serializer = SittingSerializer(existing_sitting, data=request.data)
        else:
            serializer = SittingSerializer(data=request.data)

        if serializer.is_valid():
            try:
                speech_data = request.data.get("speech_data")
                speeches_list = json.loads(speech_data)

                # Convert and serialize speeches to nested JSON format for frontend catalogue
                speech_data_json = _speeches_to_json(speeches_list)
                serializer.validated_data["speech_data"] = json.dumps(speech_data_json)

                cycle = ParliamentaryCycle.objects.get(
                    house=ParliamentaryCycle.get_integer_value(
                        request.data.get("house")
                    ),
                    start_date__lte=request.data.get("date"),
                    end_date__gte=request.data.get("date"),
                )
                serializer.validated_data["cycle_id"] = cycle.cycle_id

                if existing_sitting:
                    Speech.objects.filter(sitting=existing_sitting).delete()

                sitting = serializer.save()

                try:
                    # Prepare speech records for speech searching
                    df_speech = pd.DataFrame(speeches_list)
                    df_speech = df_speech[df_speech.is_annotation == False]

                    author_ids = [
                        int(speaker)
                        for speaker in df_speech["speaker"].dropna().unique()
                    ]

                    # Prefetch all relevant AuthorHistory records in a single query
                    # Get records where sitting date is between start_date and end_date
                    active_history_records = (
                        AuthorHistory.objects.filter(
                            author__new_author_id__in=author_ids,
                            start_date__lte=sitting.date,
                        )
                        .filter(
                            Q(end_date__gte=sitting.date) | Q(end_date__isnull=True)
                        )
                        .select_related("author")
                    )

                    # Create lookup {author_id: author_history_record_id}
                    author_history_lookup = {}

                    # Process records with end_dates (more specific)
                    for record in active_history_records.filter(end_date__isnull=False):
                        author_history_lookup[
                            record.author.new_author_id
                        ] = record.record_id

                    # Then process records with null end_dates (current records)
                    # Only add if author_id not already in the lookup
                    for record in active_history_records.filter(end_date__isnull=True):
                        if record.author.new_author_id not in author_history_lookup:
                            author_history_lookup[
                                record.author.new_author_id
                            ] = record.record_id

                    missing_authors = set(author_ids) - set(
                        author_history_lookup.keys()
                    )
                    if missing_authors:
                        logger.warning(
                            f"No valid AuthorHistory records found for Author IDs: {missing_authors} on date {sitting.date}"
                        )

                    speech_records = []
                    for idx, speech in df_speech.iterrows():
                        author_history_id = None
                        if pd.notna(speech["speaker"]):
                            author_id = int(speech["speaker"])
                            author_history_id = author_history_lookup.get(author_id)

                        speech_records.append(
                            {
                                "sitting_id": sitting.sitting_id,
                                "index": int(speech["index"]),
                                "speaker_id": author_history_id,
                                "timestamp": speech["timestamp"],
                                "speech": speech["speech"],
                                "speech_tokens": speech["speech_tokens"],
                                "length": int(speech["length"]),
                                "level_1": speech["level_1"],
                                "level_2": speech["level_2"],
                                "level_3": speech["level_3"],
                                "is_annotation": bool(speech["is_annotation"]),
                            }
                        )

                    # Bulk create the speeches
                    speech_serializer = SpeechSerializer(data=speech_records, many=True)
                    if speech_serializer.is_valid():
                        created_speeches = speech_serializer.save()
                        # Verify all expected records were created
                        if len(created_speeches) != len(df_speech):
                            return Response(
                                {
                                    "sitting": serializer.data,
                                    "warning": f"Data integrity issue: {len(created_speeches)} speeches created but {len(df_speech)} expected",
                                },
                                status=status.HTTP_201_CREATED,
                            )
                        else:
                            return Response(
                                serializer.data, status=status.HTTP_201_CREATED
                            )
                    else:
                        # If speech creation fails, still return success for sitting
                        # but include the speech errors in the response
                        return Response(
                            {
                                "sitting": serializer.data,
                                "speech_errors": speech_serializer.errors,
                            },
                            status=status.HTTP_201_CREATED,
                        )
                except json.JSONDecodeError:
                    # If speech_data is invalid JSON, still return success for sitting
                    return Response(
                        {
                            "sitting": serializer.data,
                            "speech_errors": "Invalid JSON in speech_data",
                        },
                        status=status.HTTP_201_CREATED,
                    )

                return Response(serializer.data, status=status.HTTP_201_CREATED)
            except Exception as e:
                return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


def filter_authors_by_age_group(age_group):
    current_year = datetime.datetime.now().year

    # Special case for explicitly searching for unknown ages
    # TODO: UI to support unknown age group
    if age_group == "unknown":
        return Q(speaker__author__birth_year__isnull=True)

    if age_group == "70":
        start_year = 0
        end_year = current_year - 70
    else:
        start_year = current_year - int(age_group.split("-")[1])
        end_year = current_year - int(age_group.split("-")[0])

    # Filter based on calculated year range
    age_group_filter = Q(speaker__author__birth_year__range=(start_year, end_year))
    return age_group_filter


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
    if type(date_start) == str:
        date_start = datetime.datetime.strptime(date_start, "%Y-%m-%d").date()
    filter_obj &= Q(sitting__date__gte=date_start)
    date_end = request.query_params.get("end_date", datetime.date.today())
    if type(date_end) == str:
        date_end = datetime.datetime.strptime(date_end, "%Y-%m-%d").date()
    filter_obj &= Q(sitting__date__lte=date_end)

    window_size = int(request.query_params.get("window_size", WINDOW_CHAR_SIZE))

    # calculate query period size for chart handling
    period_window_size = (date_end - date_start).days

    # common filters: party, sex, age-group, ethnicity, state
    party = request.query_params.get("party")
    if party:
        filter_obj &= Q(speaker__party=party)
    age_group = request.query_params.get("age_group")
    if age_group:
        filter_obj &= filter_authors_by_age_group(age_group)
    sex = request.query_params.get("sex")
    if sex:
        filter_obj &= Q(speaker__author__sex=sex)
    ethnicity = request.query_params.get("ethnicity")
    if ethnicity:
        # bumiputera, chinese, indian, others
        filter_obj &= Q(speaker__author__ethnicity=ethnicity)

    # if q exists: keyword search (what did who say?)
    query = request.query_params.get("q")
    if query:
        query = query.lower().strip()
        filter_obj &= Q(speech_vector=SearchQuery(query, config="english"))
        # partial matching to cover corner cases
        # filter_obj |= Q(speech_vector=SearchQuery(query + ":*", search_type="raw"))

    # if UID exists: specific MP search (who said what?)
    speaker_uid = request.query_params.get("uid")
    if speaker_uid:
        filter_obj &= Q(speaker__author__new_author_id=int(speaker_uid))

    return filter_obj, window_size, query, period_window_size


class SearchPlotView(APIView):
    """
    Keyword search: returns the frequency of a keyword based on date range.
    Entity search: returns the count of speeches in date range.
    """

    @method_decorator(cache_page(60 * 60 * 2))
    def get(self, request):
        filters, _, query, period_window_size = handle_search_params(request)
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
            queryset.values("speaker__author__new_author_id")
            .annotate(count=Count("speaker"))
            .order_by("-count")[:TOP_N_SPEAKERS]
        )
        top_speakers_list = [
            {row["speaker__author__new_author_id"]: row["count"]}
            for row in top_speakers
        ]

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
        # resample by month if query period longer than 3 years
        resampling_freq = "D" if period_window_size < 1095 else "M"
        dfc = dfc.set_index("date").resample(resampling_freq).asfreq()
        # fill missing dates
        dfc = dfc.fillna(0).astype(int).reset_index()
        dfc["date"] = (
            dfc.date.dt.strftime("%Y-%m-%d")
            if period_window_size < 1095
            else dfc.date.dt.strftime("%Y-%m")
        )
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

    @method_decorator(cache_page(60 * 60 * 1))
    def get(self, request) -> JsonResponse:
        filters, window_size, query, _ = handle_search_params(request)

        queryset = Speech.objects.filter(filters)

        query_values = [
            "index",
            "speaker__author__name",
            "speaker__author__new_author_id",
            "speech",
            "timestamp",
            "sitting__date",
            "sitting__cycle__term",
            "sitting__cycle__session",
            "sitting__cycle__meeting",
        ]
        if query:
            # Note: ts_headline uses the original document, not a tsvector summary,
            # so it can be slow and should be used with care.
            search_headline = SearchHeadline(
                "speech",
                query,
                start_sel="==",
                stop_sel="==",
                min_words=window_size - 10,
                max_words=window_size,
                config="english",
            )
            # Add search ranking for relevance-based ordering
            search_query = SearchQuery(query, config="english")
            search_rank = SearchRank(F("speech_vector"), search_query)

            queryset = queryset.annotate(headline=search_headline, rank=search_rank)
            query_values += ["headline", "rank"]
            # Order by relevance (rank) first, then by recency as secondary sort
            queryset = queryset.order_by("-rank", "-sitting__date")
        else:
            # For non-search queries, still order by recency
            queryset = queryset.order_by("-sitting__date")

        queryset = queryset.values(*query_values)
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
                    "speaker": speech["speaker__author__name"],
                    "author_id": speech["speaker__author__new_author_id"],
                    "trimmed_speech": (
                        speech["headline"]
                        if query
                        else speech["speech"][:window_size] + "..."
                    ),
                    "relevance_score": speech.get("rank", 0) if query else None,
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
            "previous": (
                results.previous_page_number() if results.has_previous() else None
            ),
        }
        return JsonResponse(res)


class AutocompleteView(APIView):
    """
    API endpoint for search autocomplete functionality.
    Returns keyword suggestions based on actual speech content.
    Supports multi-word queries using + (AND) operator for FTS.
    Only filters by house for optimal performance/relevance balance.
    """

    @method_decorator(cache_page(60 * 15))  # Cache for 15 minutes
    def get(self, request) -> JsonResponse:
        autocomplete_query = request.query_params.get("q", "").strip().lower()
        max_suggestions = int(request.query_params.get("limit", 8))

        if len(autocomplete_query) < 2:
            return JsonResponse({"suggestions": []})

        # Simple caching with just house + query
        from django.core.cache import cache

        house = request.query_params.get("house", "dewan-rakyat")
        cache_key = f"autocomplete:{house}:{autocomplete_query}:{max_suggestions}"

        cached_result = cache.get(cache_key)
        if cached_result:
            return JsonResponse(cached_result)

        # Simple house filtering only
        house_int = ParliamentaryCycle.get_integer_value(house)

        suggestions = []

        try:
            # Multi-word support: split and join with + for FTS
            words = [w for w in autocomplete_query.split() if w]
            if len(words) > 1:
                # For "Batu Puteh" -> "Batu + Puteh"
                fts_query = " + ".join(words)
            else:
                fts_query = autocomplete_query

            prefix_suggestions = self._get_prefix_suggestions(
                autocomplete_query, house_int, max_suggestions, fts_query
            )
            suggestions.extend(prefix_suggestions)

        except Exception as e:
            logger.error(f"Autocomplete error: {str(e)}")
            return JsonResponse({"suggestions": []})

        # Remove duplicates while preserving order and relevance
        unique_suggestions = []
        seen = set()
        for suggestion in suggestions:
            suggestion_clean = suggestion.strip().lower()
            if (
                suggestion_clean not in seen
                and suggestion_clean != autocomplete_query
                and len(suggestion_clean) > 1
            ):
                unique_suggestions.append(suggestion.strip())
                seen.add(suggestion_clean)

        result = {
            "suggestions": unique_suggestions[:max_suggestions],
            "query": autocomplete_query,
        }

        # Cache result - longer cache for popular queries
        cache_timeout = 3600 if len(unique_suggestions) > 3 else 900
        cache.set(cache_key, result, cache_timeout)

        return JsonResponse(result)

    def _get_prefix_suggestions(self, query, house_int, limit, fts_query=None):
        """
        Fast prefix matching using the indexed speech_vector field with PostgreSQL FTS.
        Supports multi-word queries using + (AND) operator.
        """
        from django.db.models import Q, F
        from django.contrib.postgres.search import SearchQuery, SearchRank

        # Use fts_query if provided (for multi-word), else fallback to query
        if fts_query is None:
            fts_query = query

        # Try exact FTS match first (multi-word AND if + present)
        search_query = SearchQuery(fts_query, search_type="plain", config="english")

        speeches = (
            Speech.objects.filter(
                sitting__cycle__house=house_int,
                is_annotation=False,
                speech_vector=search_query,
            )
            .values_list("speech", flat=True)[:100]
        )

        # If no results, try prefix search using raw query with :* for each word
        if not speeches:
            # For multi-word, build raw query: "batu:* & puteh:*"
            words = [w for w in query.split() if w]
            if words:
                raw_query = " & ".join(f"{w}:*" for w in words)
            else:
                raw_query = f"{query}:*"
            prefix_query = SearchQuery(raw_query, search_type="raw", config="english")
            speeches = (
                Speech.objects.filter(
                    sitting__cycle__house=house_int,
                    is_annotation=False,
                    speech_vector=prefix_query,
                )
                .values_list("speech", flat=True)[:100]
            )

        # Extract words/phrases from speeches
        words_set = set()
        query_words = [w for w in query.lower().split() if w]
        min_word_len = 2

        for speech in speeches:
            if not speech:
                continue
            # For multi-word, look for phrases as well as individual words
            speech_lower = speech.lower()
            # Add phrase suggestion if all words appear in order
            if len(query_words) > 1:
                phrase = " ".join(query_words)
                if phrase in speech_lower and len(words_set) < limit * 3:
                    words_set.add(phrase)
            # Add individual word suggestions
            speech_words = speech_lower.split()
            for word in speech_words:
                clean_word = "".join(c for c in word if c.isalpha())
                for qword in query_words:
                    if (
                        len(clean_word) > min_word_len
                        and clean_word.startswith(qword)
                        and len(words_set) < limit * 3
                    ):
                        words_set.add(clean_word)

        # Return sorted list, phrase suggestions first if present
        sorted_suggestions = sorted(
            words_set, key=lambda w: (0 if w in [" ".join(query_words)] else 1, w)
        )
        return sorted_suggestions[:limit]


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
        dropdown: If present, only returns the structure without sitting details
        term: Filter by specific term (optional)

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
                                    "cite_count": <cite_count>,
                                    "is_final": <is_final>
                                },
                                ...
                            ]
                        },
                        ...
                    },
                    ...
                },
                ...
            },
            "total_count": <total_count>
        }
        """
        # get query parameters, default DR
        house_type = request.GET.get("house", "dewan-rakyat")
        house_int = ParliamentaryCycle.get_integer_value(house_type)

        # Filter parameters (optional)
        term_filter = int(request.GET.get("term", 15))

        # For dropdown menu
        is_dropdown = request.GET.get("dropdown", None)

        # Start with base query
        cycles_query = ParliamentaryCycle.objects.filter(house=house_int)

        # Apply term filter if provided
        if term_filter:
            cycles_query = cycles_query.filter(term=term_filter)

        # Build nested term -> session -> meeting structure more efficiently
        terms = cycles_query.values("term").annotate(
            start_date=Min("start_date"),
            end_date=Max("end_date"),
        )

        cycle_map = {}
        for term in terms:
            term_id = term["term"]
            cycle_map[term_id] = {
                "start_date": term["start_date"],
                "end_date": term["end_date"],
            }

            # Get sessions for this term
            sessions = (
                cycles_query.filter(term=term_id)
                .values("session")
                .annotate(
                    start_date=Min("start_date"),
                    end_date=Max("end_date"),
                )
            )

            for session in sessions:
                session_id = session["session"]
                cycle_map[term_id][session_id] = {
                    "start_date": session["start_date"],
                    "end_date": session["end_date"],
                }

                # Get meetings for this session
                meetings = (
                    cycles_query.filter(term=term_id, session=session_id)
                    .values("meeting")
                    .annotate(
                        start_date=Min("start_date"),
                        end_date=Max("end_date"),
                    )
                )

                for meeting in meetings:
                    meeting_id = meeting["meeting"]
                    cycle_map[term_id][session_id][meeting_id] = {
                        "start_date": meeting["start_date"],
                        "end_date": meeting["end_date"],
                    }
                    if not is_dropdown:
                        cycle_map[term_id][session_id][meeting_id]["sitting_list"] = []

        # Get all sittings for this house
        sittings_query = Sitting.objects.filter(cycle__house=house_int)

        # Apply term filter to sittings if provided
        if term_filter:
            sittings_query = sittings_query.filter(cycle__term=term_filter)

        total_count = sittings_query.count()

        data = {
            "catalogue_list": cycle_map,
            "total_count": total_count,
        }

        if not is_dropdown:
            # Use select_related to efficiently fetch related cycle data
            for sitting in sittings_query.order_by("date").select_related("cycle"):
                term = sitting.cycle.term
                session = sitting.cycle.session
                meeting = sitting.cycle.meeting

                # Use a minimal serializer or manually create dict to avoid serialization overhead
                sitting_data = {
                    "sitting_id": sitting.sitting_id,
                    "date": sitting.date,
                    "filename": sitting.filename,
                    "is_final": sitting.is_final,
                    # "has_dataset": sitting.has_dataset,
                }

                cycle_map[term][session][meeting]["sitting_list"].append(sitting_data)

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


def health_check(request):
    return JsonResponse({"status": "healthy"})


class ParliamentaryCycleCreateView(APIView):
    """
    [May not be needed, during Sitting ingestion it is assumed that the ParliamentaryCycle already exists]
    API endpoint for creating new parliamentary cycles.
    Requires token authentication.
    """

    def post(self, request):
        serializer = ParliamentaryCycleSerializer(data=request.data)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class SpeechView(APIView):
    """
    GET: Return a specific speech by ID.
    [May not be needed] POST: Create a new speech record (requires authentication).
    """

    def post(self, request):
        # only bulk creation is supported
        is_bulk = isinstance(request.data, list)

        if not is_bulk:
            return Response(
                {"error": "Bulk creation is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = SpeechSerializer(data=request.data, many=True)

        if serializer.is_valid():
            try:
                speeches = serializer.save()
                # after saving, update the sitting with the new speech data
                # sitting = Sitting.objects.get(id=speeches.sitting_id)
                # sitting.speech_data = json.dumps(speeches.speech_data)
                # sitting.save()
                return Response(
                    SpeechSerializer(speeches, many=True).data,
                    status=status.HTTP_201_CREATED,
                )
            except Exception as e:
                return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class AuthorView(APIView):
    #     def post(self, request):
    #         serializer = AuthorSerializer(data=request.data, many=True)
    #         if serializer.is_valid():
    #             serializer.save()
    #             return Response(serializer.data, status=status.HTTP_201_CREATED)
    #         return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    def get(self, request):
        author = Author.objects.all()
        serializer = AuthorSerializer(author, many=True)
        return Response(serializer.data)


class AuthorHistoryView(APIView):
    # def post(self, request):
    #     serializer = AuthorHistorySerializer(data=request.data, many=True)
    #     if serializer.is_valid():
    #         serializer.save()
    #         return Response(serializer.data, status=status.HTTP_201_CREATED)
    #     return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    def get(self, request):
        # Get all author history records
        author_history = AuthorHistory.objects.all()

        # Serialize the records
        serializer = AuthorHistorySerializer(author_history, many=True)
        return Response(serializer.data)
