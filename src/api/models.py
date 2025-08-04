from django.db import models
from django.contrib.postgres.search import SearchVectorField
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.fields import ArrayField

from postgres_copy import CopyManager


class Area(models.Model):
    """Model for constituency seats."""

    id = models.AutoField(primary_key=True)
    name = models.TextField()
    type = models.CharField(max_length=8)
    state = models.TextField()

    class Meta:
        db_table = "api_area"


class ParliamentaryCycle(models.Model):
    """Model for metadata of parliament session segments."""

    HOUSE_TYPES = {
        "dewan-rakyat": 0,
        "dewan-negara": 1,
        "kamar-khas": 2,
    }

    HOUSE_CHOICES = [
        (0, "dewan-rakyat"),
        (1, "dewan-negara"),
        (2, "kamar-khas"),
    ]

    cycle_id = models.AutoField(primary_key=True)
    start_date = models.DateField()
    end_date = models.DateField()
    house = models.IntegerField(choices=HOUSE_CHOICES)
    term = models.IntegerField()
    session = models.IntegerField()
    meeting = models.IntegerField()

    @classmethod
    def get_integer_value(cls, string_name: str) -> int:
        return cls.HOUSE_TYPES.get(string_name, None)

    class Meta:
        db_table = "api_parliamentary_cycle"


class Sitting(models.Model):
    """Model for a sitting of parliament."""

    sitting_id = models.AutoField(primary_key=True)
    cycle = models.ForeignKey(ParliamentaryCycle, on_delete=models.CASCADE)
    date = models.DateField()
    filename = models.CharField(max_length=255, unique=True)
    has_dataset = models.BooleanField(default=False)  # not used
    is_final = models.BooleanField(default=False)  # not used
    speech_data = models.TextField(default="[]")  # TODO: remove null=True
    
    # AI Summarization fields
    summary_en = models.TextField(null=True, blank=True, help_text="AI-generated summary in English")
    summary_bm = models.TextField(null=True, blank=True, help_text="AI-generated summary in Bahasa Malaysia")
    summary_generated_at = models.DateTimeField(null=True, blank=True, help_text="Timestamp when summary was generated")
    summary_status = models.CharField(
        max_length=20, 
        default="pending", 
        choices=[
            ("pending", "Pending"),
            ("processing", "Processing"),
            ("completed", "Completed"),
            ("failed", "Failed")
        ],
        help_text="Status of summary generation"
    )
    summary_error = models.TextField(null=True, blank=True, help_text="Error message if summary generation failed")

    class Meta:
        db_table = "api_sitting"


class Author(models.Model):
    """
    Model for author of speeches: MPs and ADUNs.
    """

    new_author_id = models.AutoField(primary_key=True)
    name = models.TextField()
    birth_year = models.IntegerField(null=True)
    ethnicity = models.TextField()  # possible choices?
    sex = models.CharField(max_length=1, choices=(("m", "male"), ("f", "female")))

    # non-static
    # party = models.CharField(max_length=32)  # map to party table?
    # seat = models.TextField()  # TODO: map to seat table?

    # SCD Type 2
    # start_date = models.DateField()
    # end_date = models.DateField(null=True)
    # current = models.BooleanField(default=True)

    class Meta:
        db_table = "api_author"


class AuthorHistory(models.Model):
    """
    Captures changes in party affiliation and seat over time.
    """

    record_id = models.AutoField(primary_key=True)
    author = models.ForeignKey(Author, on_delete=models.CASCADE)
    party = models.CharField(max_length=32, null=True)  # map to party table?
    area = models.ForeignKey(Area, on_delete=models.CASCADE, null=True)
    # seat = models.ForeignKey(Seat, on_delete=models.CASCADE)
    exec_posts = models.TextField(null=True)
    service_posts = models.TextField(null=True)
    start_date = models.DateField()
    end_date = models.DateField(null=True)
    # current = models.BooleanField(default=True)

    class Meta:
        db_table = "api_author_history"


class Speech(models.Model):
    """Model for speeches made in parliament."""

    speech_id = models.AutoField(primary_key=True)
    sitting = models.ForeignKey(
        Sitting, on_delete=models.CASCADE, null=True
    )  # TEMP null=True
    index = models.IntegerField()
    # speaker has to be linked to author_history due to party changes
    speaker = models.ForeignKey(AuthorHistory, on_delete=models.CASCADE, null=True)
    timestamp = models.CharField(max_length=10)  # should this be a datetime? or 1000
    speech = models.TextField(null=True)
    speech_vector = SearchVectorField(null=True)
    speech_tokens = ArrayField(models.TextField(), default=list)
    # word_freq = models.TextField(null=True) # KIV
    length = models.IntegerField(default=0)
    level_1 = models.TextField(null=True)
    level_2 = models.TextField(null=True)
    level_3 = models.TextField(null=True)
    is_annotation = models.BooleanField(default=False)

    objects = CopyManager()

    class Meta:
        db_table = "api_speech"
        indexes = [
            GinIndex(fields=["speech_vector"]),
        ]
        unique_together = (("sitting", "index"),)


class Attendance(models.Model):
    author = models.ForeignKey(AuthorHistory, on_delete=models.CASCADE)
    sitting = models.ForeignKey(Sitting, on_delete=models.CASCADE)
    attended = models.BooleanField(default=True)

    class Meta:
        db_table = "api_attendance"
        unique_together = (("author", "sitting"),)
