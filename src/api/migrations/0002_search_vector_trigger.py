from django.contrib.postgres.search import SearchVector
from django.db import migrations


def compute_search_vector(apps, schema_editor):
    Speech = apps.get_model("api", "Speech")
    Speech.objects.update(speech_vector=SearchVector("speech"))


class Migration(migrations.Migration):
    dependencies = [
        ("api", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(
            sql="""
            CREATE TRIGGER search_vector_trigger
            BEFORE INSERT OR UPDATE OF speech, speech_vector
            ON speech
            FOR EACH ROW EXECUTE PROCEDURE
            tsvector_update_trigger(
                speech_vector, 'pg_catalog.english', speech
            );
            UPDATE speech SET speech_vector = NULL;
            """,
            reverse_sql="""
            DROP TRIGGER IF EXISTS search_vector_trigger
            ON speech;
            """,
        ),
        migrations.RunPython(
            compute_search_vector, reverse_code=migrations.RunPython.noop
        ),
    ]
