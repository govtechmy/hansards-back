from rest_framework import serializers
from .models import Sitting


class SittingSerializer(serializers.ModelSerializer):
    class Meta:
        model = Sitting
        fields = [
            "date",
            "volume",
            "filename",
            "download_count",
            "view_count",
            "cite_count",
        ]
