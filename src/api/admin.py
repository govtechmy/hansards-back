from django.contrib import admin

# Register your models here.
from .models import Sitting, ParliamentaryCycle


class ParliamentaryCycleAdmin(admin.ModelAdmin):
    list_display = [
        "term",
        "session",
        "meeting",
        "house",
        "start_date",
        "end_date",
    ]


admin.site.register(ParliamentaryCycle, ParliamentaryCycleAdmin)
