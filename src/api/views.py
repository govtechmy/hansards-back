from django.http import HttpResponseNotFound, JsonResponse, HttpResponse
from django.views import View
from django.db.models import Min, Max
from django.utils.decorators import method_decorator
from django.views.decorators.cache import cache_page
from django.contrib.postgres.search import (
    SearchVector,
    SearchQuery,
    SearchRank,
    SearchHeadline,
)
from django.db.models import Q
from django.views.generic import ListView

from rest_framework.views import APIView
from rest_framework.response import Response

import datetime

from .models import Sitting, ParliamentaryCycle, Speech
from .serializers import SittingSerializer

WINDOW_CHAR_SIZE = 120


def trim_indices_around_keyword(text: str, keyword: str, window_size: int) -> tuple:
    # Find the index of the keyword in the text (case-insensitive)
    keyword_lower = keyword.lower()
    keyword_index = text.lower().find(keyword_lower)

    if keyword_index == -1:
        # Keyword not found in the text, return None
        return None

    # Calculate the start and end indices for the trimmed portion
    start_index = max(0, keyword_index - window_size)
    end_index = min(len(text), keyword_index + len(keyword) + window_size)

    return start_index, end_index, keyword_index


class HansardView(APIView):
    """
    Return speeches and metadata for a single sitting.
    """

    def get(self, request) -> JsonResponse:
        house = request.query_params.get("house")
        house_int = ParliamentaryCycle.get_integer_value(house)
        if house_int is None:
            return HttpResponseNotFound("House does not exist.")

        date = request.query_params.get("date")
        try:
            date_dt = datetime.datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            return HttpResponseNotFound(
                "Invalid date format. Date should be in YYYY-MM-DD format."
            )

        try:
            sitting = Sitting.objects.get(date=date_dt, cycle__house=house_int)
        except Sitting.DoesNotExist:
            return HttpResponseNotFound("Sitting ID does not exist.")

        print(len(sitting.speech_data))
        data = {
            "meta": SittingSerializer(sitting).data,
            "speeches": sitting.speech_data,
        }
        return JsonResponse(data)


class SearchResultsList(APIView):
    """
    Keyword search API endpoint that returns matching speeches based on query parameters.
    """

    def get(self, request) -> JsonResponse:
        query = request.query_params.get("q")
        window_size = int(request.GET.get("window_size", WINDOW_CHAR_SIZE))

        speeches = Speech.objects.filter(speech_vector=query)[:50]
        if not speeches:
            return HttpResponseNotFound("No speeches found with the given query.")

        # search_vector = SearchVector("speech")
        # search_query = SearchQuery(query)
        #
        # search_headline = SearchHeadline("speech", search_query)
        # speeches = (
        #     Speech.objects.annotate(
        #         search=search_vector, rank=SearchRank(search_vector, search_query)
        #     )
        #     .annotate(headline=search_headline)
        #     .filter(search=search_query)
        #     .order_by("-rank")[:20]
        # )

        # speeches = Speech.objects.filter(speech__search=query)[
        #     :20
        # ]  # limit to 20 results
        results = []
        for speech in speeches:
            if speech.speech is None:
                continue
            start_index, end_index, keyword_index = trim_indices_around_keyword(
                speech.speech, query, window_size
            )
            # trim excerpt for display
            end_ellipsis, start_ellipsis = "...", "..."
            start_offset = 3
            if len(speech.speech) - keyword_index < window_size:
                # keyword towards the end of excerpt
                end_ellipsis = ""
            if keyword_index < window_size:
                # keyword in front of excerpt
                start_offset = 0
                start_ellipsis = ""
            trimmed_text = (
                start_ellipsis + speech.speech[start_index:end_index] + end_ellipsis
            )
            highlight_start = keyword_index - start_index + start_offset
            highlight_end = highlight_start + len(query)
            results.append(
                {
                    "id": speech.speech_id,
                    "speaker": speech.speaker,
                    # "speech": speech.speech,
                    "trimmed_speech": trimmed_text,
                    "sitting": speech.sitting.sitting_id,
                    "highlight_start": highlight_start,
                    "highlight_end": highlight_end,
                }
            )
        return JsonResponse({"results": results})


class CatalogueView(View):
    """
    API endpoint that returns a list of sittings by house.
    """

    @method_decorator(cache_page(60 * 60 * 2))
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
        )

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
