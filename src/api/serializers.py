from rest_framework import serializers
from .models import ParliamentaryCycle, Sitting, Speech, AuthorHistory, Author


class ParliamentaryCycleSerializer(serializers.ModelSerializer):
    class Meta:
        model = ParliamentaryCycle
        fields = [
            "cycle_id",
            "start_date",
            "end_date",
            "house",
            "term",
            "session",
            "meeting",
        ]
        read_only_fields = ["cycle_id"]


class SittingSerializer(serializers.ModelSerializer):
    # cycle_id = serializers.PrimaryKeyRelatedField(
    #     source="cycle", queryset=ParliamentaryCycle.objects.all(), write_only=True
    # )
    cycle = ParliamentaryCycleSerializer(read_only=True)

    class Meta:
        model = Sitting
        fields = [
            "sitting_id",
            "cycle",
            "cycle_id",
            "date",
            "filename",
            "has_dataset",
            "is_final",
        ]
        read_only_fields = ["sitting_id"]


class SpeechSerializer(serializers.ModelSerializer):
    sitting_id = serializers.PrimaryKeyRelatedField(
        source="sitting", queryset=Sitting.objects.all(), write_only=True
    )
    speaker_id = serializers.PrimaryKeyRelatedField(
        source="speaker",
        queryset=AuthorHistory.objects.all(),
        write_only=True,
        required=False,
        allow_null=True,
    )

    class Meta:
        model = Speech
        fields = [
            "speech_id",
            "sitting_id",
            "index",
            "speaker_id",
            "timestamp",
            "speech",
            "speech_tokens",
            "length",
            "level_1",
            "level_2",
            "level_3",
            "is_annotation",
        ]
        read_only_fields = ["speech_id", "speech_vector"]


class AuthorSerializer(serializers.ModelSerializer):
    class Meta:
        model = Author
        fields = ["new_author_id", "name", "birth_year", "ethnicity", "sex"]


class AuthorHistorySerializer(serializers.ModelSerializer):
    author = serializers.PrimaryKeyRelatedField(
        queryset=Author.objects.all(), write_only=True
    )
    area_name = serializers.CharField(source="area.name", read_only=True, default=None)
    new_author_id = serializers.ReadOnlyField(source="author.new_author_id")

    class Meta:
        model = AuthorHistory
        fields = [
            "record_id",
            "author",
            "new_author_id",
            "party",
            "area",
            "area_name",
            "exec_posts",
            "service_posts",
            "start_date",
            "end_date",
        ]
