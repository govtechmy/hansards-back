from rest_framework import serializers
from .models import Sitting


class SittingSerializer(serializers.ModelSerializer):
    class Meta:
        model = Sitting
        fields = [
            "date",
            "filename",
            "download_count",
            "view_count",
            "cite_count",
        ]
