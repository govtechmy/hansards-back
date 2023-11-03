from django.db import models
from django.contrib.postgres.search import SearchVectorField
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.fields import ArrayField

import uuid

# class Seat(models.Model):
#     """Model for constituency seats."""

#     id = models.AutoField(primary_key=True)  # P.117 or N.18
#     name = models.TextField()
#     type = models.IntegerField(choices=((0, "Parliament"), (1, "DUN")))
#     state = models.TextField()


class ParliamentaryCycle(models.Model):
    """Model for metadata of parliament session segments."""

    HOUSE_TYPES = {
        "dewan-rakyat": 0,
        "dewan-negara": 1,
    }

    cycle_id = models.AutoField(primary_key=True)
    start_date = models.DateField()
    end_date = models.DateField()
    house = models.IntegerField(choices=list(HOUSE_TYPES.items()))
    term = models.IntegerField()
    session = models.IntegerField()
    meeting = models.IntegerField()

    @classmethod
    def get_integer_value(cls, string_name: str) -> int:
        return cls.HOUSE_TYPES.get(string_name, None)

    class Meta:
        db_table = "parliamentary_cycle"


class Sitting(models.Model):
    """Model for a sitting of parliament."""

    sitting_id = models.AutoField(primary_key=True)
    cycle = models.ForeignKey(ParliamentaryCycle, on_delete=models.CASCADE)
    date = models.DateField()
    filename = models.CharField(max_length=255)
    has_dataset = models.BooleanField(default=False)
    is_final = models.BooleanField(default=False)
    download_count = models.IntegerField(default=0)
    view_count = models.IntegerField(default=0)
    cite_count = models.IntegerField(default=0)
    speech_data = models.TextField(default="[]")  # TODO: remove null=True

    class Meta:
        db_table = "sitting"


class Speech(models.Model):
    """Model for speeches made in parliament."""

    speech_id = models.AutoField(primary_key=True)
    sitting = models.ForeignKey(
        Sitting, on_delete=models.CASCADE, null=True
    )  # TEMP null=True
    index = models.IntegerField()
    speaker = models.CharField(max_length=255, null=True)
    timestamp = models.CharField(max_length=10)  # should this be a datetime? or 1000
    speech = models.TextField(null=True)
    speech_vector = SearchVectorField(null=True)
    speech_tokens = ArrayField(models.TextField(), default=list)
    # word_freq = models.TextField(null=True)
    length = models.IntegerField(default=0)
    level_1 = models.TextField(null=True)
    level_2 = models.TextField(null=True)
    level_3 = models.TextField(null=True)
    is_annotation = models.BooleanField(default=False)

    class Meta:
        db_table = "speech"
        indexes = [
            GinIndex(fields=["speech_vector"]),
        ]


class Author(models.Model):
    """
    Model for author of speeches: MPs and ADUNs.
    Captures changes in party affiliation and seat over time.
    """

    record_id = models.AutoField(primary_key=True)
    author_id = models.UUIDField(default=uuid.uuid4, editable=False)
    name = models.TextField()
    birth_year = models.IntegerField()
    ethnicity = models.TextField()  # possible choices?
    sex = models.CharField(max_length=1, choices=(("m", "male"), ("f", "female")))

    # non-static
    party = models.CharField(max_length=32)  # map to party table?
    seat = models.TextField()  # TODO: map to seat table?
    # seat = models.ForeignKey(Seat, on_delete=models.CASCADE)

    # SCD Type 2
    start_date = models.DateField()
    end_date = models.DateField(null=True)
    current = models.BooleanField(default=True)

    class Meta:
        db_table = "author"


class Attendance(models.Model):
    author = models.ForeignKey(Author, on_delete=models.CASCADE)
    sitting = models.ForeignKey(Sitting, on_delete=models.CASCADE)
    attended = models.BooleanField(default=True)

    class Meta:
        db_table = "attendance"
        unique_together = (("author", "sitting"),)
