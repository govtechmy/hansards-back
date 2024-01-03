from rest_framework import serializers
from .models import Sitting, ParliamentaryCycle, HansardUser, SpeechChunk


class HouseField(serializers.Field):
    def to_representation(self, value):
        # Convert integer to string representation
        houses = {0: "dewan-rakyat", 1: "dewan-negara", 2: "kamar-khas"}
        return houses.get(value, None)

    def to_internal_value(self, data):
        # Convert string to corresponding integer
        houses = {"dewan-rakyat": 0, "dewan-negara": 1, "kamar-khas": 2}
        if data in houses:
            return houses[data]
        raise serializers.ValidationError("Invalid house value")


class ParliamentaryCycleSerializer(serializers.ModelSerializer):
    house = HouseField()

    class Meta:
        model = ParliamentaryCycle
        fields = ["house", "term", "session", "meeting", "start_date", "end_date"]


class SittingSerializer(serializers.ModelSerializer):
    cycle = ParliamentaryCycleSerializer()

    class Meta:
        model = Sitting
        fields = ["cycle", "date", "filename"]


class HansardUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = HansardUser
        fields = ["email", "first_name", "role"]


class SpeechChunkSerializer(serializers.ModelSerializer):
    class Meta:
        model = SpeechChunk
        fields = ["start_time", "status", "last_updated", "last_updated_by"]
