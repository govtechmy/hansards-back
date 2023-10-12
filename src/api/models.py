from django.db import models
from django.contrib.postgres.search import SearchVectorField
from django.contrib.postgres.indexes import GinIndex


class ParliamentaryCycle(models.Model):
    """Model for metadata of parliament session segments."""

    HOUSE_TYPES = [
        (0, "DEWAN RAKYAT"),  # house of commons
        (1, "DEWAN NEGARA"),  # senate
    ]
    cycle_id = models.AutoField(primary_key=True)
    start_date = models.DateField()
    end_date = models.DateField()
    house = models.IntegerField(choices=HOUSE_TYPES)
    term = models.IntegerField()
    session = models.IntegerField()
    meeting = models.IntegerField()

    class Meta:
        db_table = "parliamentary_cycle"


class Sitting(models.Model):
    """Model for a sitting of parliament."""

    sitting_id = models.AutoField(primary_key=True)
    cycle = models.ForeignKey(ParliamentaryCycle, on_delete=models.CASCADE)
    date = models.DateField()
    volume = models.IntegerField()
    filename = models.CharField(max_length=255)
    has_dataset = models.BooleanField(default=False)
    is_final = models.BooleanField(default=False)
    download_count = models.IntegerField(default=0)
    view_count = models.IntegerField(default=0)
    cite_count = models.IntegerField(default=0)
    speech_data = models.TextField(null=True)  # TODO: remove null=True

    class Meta:
        db_table = "sitting"


class Speech(models.Model):
    """Model for speeches made in parliament."""

    speech_id = models.AutoField(primary_key=True)
    # sitting = models.ForeignKey(Sitting, on_delete=models.CASCADE)
    index = models.IntegerField()
    sitting = models.DateField()
    speaker = models.CharField(max_length=255, null=True)
    timestamp = models.CharField(max_length=10)  # should this be a datetime? or 1000
    speech = models.TextField(null=True)
    speech_vector = SearchVectorField(null=True)
    level_1 = models.TextField(null=True)
    level_2 = models.TextField(null=True)
    level_3 = models.TextField(null=True)

    class Meta:
        db_table = "speech"
        indexes = [
            GinIndex(fields=["speech_vector"]),
        ]
