import asyncio
import logging
import json
from typing import Dict, Any, Optional

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from api.models import Sitting
from api.services import ai_service

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Process long hansards with chunking and PDF text extraction"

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
            help="Force reprocess existing summaries",
        )

        parser.add_argument(
            "--chunk-size",
            type=int,
            default=6000,
            help="Character size per chunk (default: 6000)",
        )
        parser.add_argument(
            "--max-chunks",
            type=int,
            default=10,
            help="Maximum number of chunks to process (default: 10)",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=5,
            help="Maximum number of sittings to process (default: 5)",
        )

    def handle(self, *args, **options):
        if not ai_service.client:
            raise CommandError(
                "OpenAI API key not configured. Please set OPENAI_API_KEY environment variable."
            )

        # Update AI service configuration
        ai_service.chunk_size = options["chunk_size"]
        ai_service.max_chunks = options["max_chunks"]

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
            # Include all sittings for force reprocess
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

        self.stdout.write(
            self.style.SUCCESS(f"Processing {len(sittings)} sittings with chunking...")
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

                # Generate summary with chunking
                result = asyncio.run(self._generate_summary_with_chunking(sitting))

                if result["success"]:
                    self.stdout.write(
                        self.style.SUCCESS(f"✓ Successfully generated summary for {sitting.date}")
                    )
                    if result.get("chunks_processed"):
                        self.stdout.write(f"  - Processed {result['chunks_processed']} chunks")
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

    async def _generate_summary_with_chunking(self, sitting: Sitting) -> Dict[str, Any]:
        """Generate summary using chunking for long hansards."""
        try:
            # Generate bilingual summaries
            result = await ai_service.generate_bilingual_summaries(sitting.speech_data)

            if result["success"]:
                # Update sitting with generated summaries
                with transaction.atomic():
                    sitting.summary_en = result["summary_en"]
                    sitting.summary_bm = result["summary_bm"]
                    sitting.summary_generated_at = result["generated_at"]
                    sitting.summary_status = "completed"
                    sitting.summary_error = None
                    sitting.save()

                return {
                    "success": True,
                    "message": "Summary generated successfully",
                    "chunks_processed": result.get("chunks_processed", 1)
                }
            else:
                # Update sitting with error
                with transaction.atomic():
                    sitting.summary_status = "failed"
                    sitting.summary_error = result["error"]
                    sitting.save()

                return {
                    "success": False,
                    "error": result["error"]
                }

        except Exception as e:
            logger.error(f"Error in chunked summary generation: {e}")
            # Update sitting with error
            with transaction.atomic():
                sitting.summary_status = "failed"
                sitting.summary_error = str(e)
                sitting.save()

            return {
                "success": False,
                "error": str(e)
            } 