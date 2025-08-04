import asyncio
import logging
from typing import List, Optional

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from api.models import Sitting
from api.services import ai_service

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Generate AI summaries for parliament hansards"

    def add_arguments(self, parser):
        parser.add_argument(
            "--house",
            type=str,
            choices=["dewan-rakyat", "dewan-negara", "kamar-khas"],
            help="House type to process",
        )
        parser.add_argument(
            "--date",
            type=str,
            help="Specific date to process (YYYY-MM-DD)",
        )
        parser.add_argument(
            "--term",
            type=int,
            help="Parliamentary term to process",
        )
        parser.add_argument(
            "--session",
            type=int,
            help="Parliamentary session to process",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Force regenerate existing summaries",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show what would be processed without actually generating summaries",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=10,
            help="Maximum number of sittings to process (default: 10)",
        )

    def handle(self, *args, **options):
        if not ai_service.client:
            raise CommandError(
                "OpenAI API key not configured. Please set OPENAI_API_KEY environment variable."
            )

        # Build query
        queryset = Sitting.objects.all()

        if options["house"]:
            from api.views import ParliamentaryCycle
            house_int = ParliamentaryCycle.get_integer_value(options["house"])
            if house_int is None:
                raise CommandError(f"Invalid house type: {options['house']}")
            queryset = queryset.filter(cycle__house=house_int)

        if options["date"]:
            try:
                import datetime
                date_dt = datetime.datetime.strptime(options["date"], "%Y-%m-%d").date()
                queryset = queryset.filter(date=date_dt)
            except ValueError:
                raise CommandError("Invalid date format. Use YYYY-MM-DD")

        if options["term"]:
            queryset = queryset.filter(cycle__term=options["term"])

        if options["session"]:
            queryset = queryset.filter(cycle__session=options["session"])

        # Filter based on summary status
        if options["force"]:
            # Include all sittings for force regenerate
            pass
        else:
            # Only process sittings without summaries or with failed status
            queryset = queryset.filter(
                summary_status__in=["pending", "failed"]
            )

        # Limit results
        queryset = queryset.order_by("date")[:options["limit"]]

        sittings = list(queryset)
        
        if not sittings:
            self.stdout.write(
                self.style.WARNING("No sittings found matching the criteria.")
            )
            return

        if options["dry_run"]:
            self.stdout.write(
                self.style.SUCCESS(f"Would process {len(sittings)} sittings:")
            )
            for sitting in sittings:
                self.stdout.write(
                    f"  - {sitting.date} ({sitting.filename}) - Status: {sitting.summary_status}"
                )
            return

        self.stdout.write(
            self.style.SUCCESS(f"Processing {len(sittings)} sittings...")
        )

        # Process sittings
        success_count = 0
        error_count = 0

        for sitting in sittings:
            try:
                self.stdout.write(f"Processing {sitting.date} ({sitting.filename})...")
                
                # Update status to processing
                sitting.summary_status = "processing"
                sitting.save()

                # Generate summary
                result = asyncio.run(self._generate_summary_async(sitting))

                if result["success"]:
                    self.stdout.write(
                        self.style.SUCCESS(f"✓ Successfully generated summary for {sitting.date}")
                    )
                    success_count += 1
                else:
                    self.stdout.write(
                        self.style.ERROR(f"✗ Failed to generate summary for {sitting.date}: {result['error']}")
                    )
                    error_count += 1

            except Exception as e:
                self.stdout.write(
                    self.style.ERROR(f"✗ Error processing {sitting.date}: {str(e)}")
                )
                error_count += 1
                
                # Update status to failed
                sitting.summary_status = "failed"
                sitting.summary_error = str(e)
                sitting.save()

        # Summary
        self.stdout.write(
            self.style.SUCCESS(
                f"\nSummary: {success_count} successful, {error_count} failed"
            )
        )

    async def _generate_summary_async(self, sitting: Sitting) -> dict:
        """Async method to generate summary."""
        try:
            result = await ai_service.generate_bilingual_summaries(sitting.speech_data)

            if result["success"]:
                with transaction.atomic():
                    sitting.summary_en = result["summary_en"]
                    sitting.summary_bm = result["summary_bm"]
                    sitting.summary_generated_at = result["generated_at"]
                    sitting.summary_status = "completed"
                    sitting.summary_error = None
                    sitting.save()

                return {
                    "success": True,
                    "message": "Summary generated successfully"
                }
            else:
                with transaction.atomic():
                    sitting.summary_status = "failed"
                    sitting.summary_error = result["error"]
                    sitting.save()

                return {
                    "success": False,
                    "error": result["error"]
                }

        except Exception as e:
            logger.error(f"Error in async summary generation: {e}")
            with transaction.atomic():
                sitting.summary_status = "failed"
                sitting.summary_error = str(e)
                sitting.save()

            return {
                "success": False,
                "error": str(e)
            } 