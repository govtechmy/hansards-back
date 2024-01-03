from django.db import models
from django.contrib.postgres.search import SearchVectorField
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.fields import ArrayField
from django.contrib.auth.models import AbstractUser, BaseUserManager


from postgres_copy import CopyManager


class HansardUser(AbstractUser):
    """Model for e-Hansard users"""

    ROLE_CHOICES = (
        ("admin", "Admin"),
        ("editor", "Editor"),
        ("subeditor", "Sub-Editor"),
        ("guest", "Guest"),
        ("reporter", "Reporter"),
    )
    name = models.CharField(max_length=255)
    role = models.CharField(max_length=10, choices=ROLE_CHOICES)


class HansardsUserManager(BaseUserManager):
    def create_user(self, name, email, role):
        """
        Creates and saves a User with the given email, date of
        birth and password.
        """
        if not email:
            raise ValueError("Users must have an email address")

        user = self.model(
            email=self.normalize_email(email),
            first_name=name,
            role=role,
        )

        user.save(using=self._db)
        return user


class Area(models.Model):
    """Model for constituency seats."""

    id = models.AutoField(primary_key=True)
    name = models.TextField()
    type = models.CharField(max_length=8)
    state = models.TextField()

    class Meta:
        db_table = "area"


class ParliamentaryCycle(models.Model):
    """Model for metadata of parliament session segments."""

    HOUSE_TYPES = {
        "dewan-rakyat": 0,
        "dewan-negara": 1,
        "kamar-khas": 2,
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
    filename = models.CharField(max_length=255, unique=True)
    has_dataset = models.BooleanField(default=False)
    is_final = models.BooleanField(default=False)
    speech_data = models.TextField(default="[]")  # TODO: remove null=True
    last_updated = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        HansardUser, on_delete=models.SET_NULL, null=True
    )

    class Meta:
        db_table = "sitting"


class SpeechChunk(models.Model):
    """Model for 10 min speech chunks"""

    speech_chunk_id = models.AutoField(primary_key=True)
    sitting = models.ForeignKey(Sitting, on_delete=models.CASCADE)
    status = models.BooleanField(default=False)
    start_time = models.TimeField()
    last_updated = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        HansardUser, on_delete=models.SET_NULL, null=True
    )

    class Meta:
        db_table = "speech_chunk"
        # unique_together = (("sitting", "index"),)


class Speech(models.Model):
    """Model for speeches made in parliament."""

    speech_id = models.AutoField(primary_key=True)
    sitting = models.ForeignKey(
        Sitting, on_delete=models.CASCADE, null=True
    )  # TODO: remove null=True; speeches will always be part of a sitting
    speech_chunk = models.ForeignKey(SpeechChunk, on_delete=models.CASCADE, null=True)
    index = models.IntegerField()
    # TODO: map this to author table
    speaker = models.CharField(max_length=255, null=True)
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
        db_table = "speech"
        indexes = [
            GinIndex(fields=["speech_vector"]),
        ]
        unique_together = (("sitting", "index"),)


class Author(models.Model):
    """
    Model for author of speeches: MPs and ADUNs.
    """

    new_author_id = models.AutoField(primary_key=True)
    name = models.TextField()
    birth_year = models.IntegerField()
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
        db_table = "author"


class AuthorHistory(models.Model):
    """
    Captures changes in party affiliation and seat over time.
    """

    record_id = models.AutoField(primary_key=True)
    author = models.ForeignKey(Author, on_delete=models.CASCADE)
    party = models.CharField(max_length=32)  # map to party table?
    area = models.ForeignKey(Area, on_delete=models.CASCADE)
    # seat = models.ForeignKey(Seat, on_delete=models.CASCADE)
    exec_posts = models.TextField(null=True)
    service_posts = models.TextField(null=True)
    start_date = models.DateField()
    end_date = models.DateField(null=True)
    # current = models.BooleanField(default=True)

    class Meta:
        db_table = "author_history"


class Attendance(models.Model):
    author = models.ForeignKey(AuthorHistory, on_delete=models.CASCADE)
    sitting = models.ForeignKey(Sitting, on_delete=models.CASCADE)
    attended = models.BooleanField(default=True)

    class Meta:
        db_table = "attendance"
        unique_together = (("author", "sitting"),)
