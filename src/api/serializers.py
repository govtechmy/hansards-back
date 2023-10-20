from rest_framework import serializers
from .models import Sitting, ParliamentaryCycle


class ParliamentaryCycleSerializer(serializers.ModelSerializer):
    class Meta:
        model = ParliamentaryCycle
        fields = ["house", "term", "session", "meeting"]


class SittingSerializer(serializers.ModelSerializer):
    cycle = ParliamentaryCycleSerializer()

    class Meta:
        model = Sitting
        fields = [
            "cycle",
            "date",
            "filename",
            "download_count",
            "view_count",
            "cite_count",
        ]
