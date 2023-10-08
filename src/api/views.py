from django.http import JsonResponse, HttpResponse
from django.views import View
from django.db.models import Min, Max
from django.utils.decorators import method_decorator
from django.views.decorators.cache import cache_page

from .models import Sitting, ParliamentaryCycle
from .serializers import SittingSerializer


class CatalogueView(View):
    """
    API endpoint that returns a list of sittings based on query parameters.
    """

    @method_decorator(cache_page(60 * 60 * 2))
    def get(self, request):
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
        sitting_type = request.GET.get("house", 0)

        # filter Sitting model based on query parameters
        sittings = Sitting.objects.filter(cycle__house=sitting_type)

        # build nested term -> session -> meeting structure
        cycles = ParliamentaryCycle.objects.filter(house=sitting_type)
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

        data = {"catalogue_list": cycle_map, "total_count": sittings.count()}
        for sitting in sittings:
            term = sitting.cycle.term
            session = sitting.cycle.session
            meeting = sitting.cycle.meeting

            if meeting not in data["catalogue_list"][term][session]:
                data["catalogue_list"][term][session][meeting] = {
                    "start_date": sitting.cycle.start_date.strftime("%Y-%m-%d"),
                    "end_date": sitting.cycle.end_date.strftime("%Y-%m-%d"),
                    "sitting_list": [],
                }

            data["catalogue_list"][term][session][meeting]["sitting_list"].append(
                SittingSerializer(sitting).data
            )

        return JsonResponse(data)
