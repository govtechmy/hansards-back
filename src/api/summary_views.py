import logging
from typing import Dict, Any

from django.http import JsonResponse, HttpResponseNotFound, HttpResponseBadRequest
from django.views import View
from django.utils import timezone
from django.db import transaction
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

from .models import Sitting
from .services import get_ai_service

logger = logging.getLogger(__name__)


class SummaryView(APIView):
    """
    API endpoint for retrieving and generating AI summaries of parliament hansards.
    
    GET: Retrieve existing summary for a sitting
    POST: Generate new summary for a sitting (if not exists or force regenerate)
    """
    
    def get(self, request) -> JsonResponse:
        """Retrieve existing summary for a sitting."""
        house = request.query_params.get("house")
        date = request.query_params.get("date")
        language = request.query_params.get("language", "en").lower()
        
        if not house or not date:
            return HttpResponseBadRequest("house and date parameters are required")
        
        try:
            from .views import ParliamentaryCycle
            house_int = ParliamentaryCycle.get_integer_value(house)
            if house_int is None:
                return HttpResponseBadRequest("House type not valid.")
            
            import datetime
            date_dt = datetime.datetime.strptime(date, "%Y-%m-%d")
            
            sitting = Sitting.objects.get(date=date_dt, cycle__house=house_int)
            
        except Sitting.DoesNotExist:
            return HttpResponseNotFound("Sitting not found")
        except ValueError:
            return HttpResponseBadRequest("Invalid date format. Use YYYY-MM-DD")
        
        # Check if summary exists
        if not sitting.summary_en and not sitting.summary_bm:
            return JsonResponse({
                "summary_exists": False,
                "status": sitting.summary_status,
                "message": "No summary available for this sitting"
            })
        
        # Return appropriate summary based on language
        if language == "bm" and sitting.summary_bm:
            summary = sitting.summary_bm
            summary_language = "Bahasa Malaysia"
        elif language == "en" and sitting.summary_en:
            summary = sitting.summary_en
            summary_language = "English"
        else:
            # Fallback to available summary
            if sitting.summary_en:
                summary = sitting.summary_en
                summary_language = "English"
            else:
                summary = sitting.summary_bm
                summary_language = "Bahasa Malaysia"
        
        return JsonResponse({
            "summary_exists": True,
            "summary": summary,
            "language": summary_language,
            "status": sitting.summary_status,
            "generated_at": sitting.summary_generated_at.isoformat() if sitting.summary_generated_at else None,
            "sitting_id": sitting.sitting_id,
            "date": sitting.date.isoformat(),
            "filename": sitting.filename
        })
    
    def post(self, request) -> JsonResponse:
        """Generate new summary for a sitting."""
        house = request.data.get("house")
        date = request.data.get("date")
        force_regenerate = request.data.get("force_regenerate", False)
        
        if not house or not date:
            return HttpResponseBadRequest("house and date parameters are required")
        
        try:
            from .views import ParliamentaryCycle
            house_int = ParliamentaryCycle.get_integer_value(house)
            if house_int is None:
                return HttpResponseBadRequest("House type not valid.")
            
            import datetime
            date_dt = datetime.datetime.strptime(date, "%Y-%m-%d")
            
            sitting = Sitting.objects.get(date=date_dt, cycle__house=house_int)
            
        except Sitting.DoesNotExist:
            return HttpResponseNotFound("Sitting not found")
        except ValueError:
            return HttpResponseBadRequest("Invalid date format. Use YYYY-MM-DD")
        
        # Check if summary already exists and force_regenerate is False
        if not force_regenerate and (sitting.summary_en or sitting.summary_bm):
            return JsonResponse({
                "message": "Summary already exists. Use force_regenerate=true to regenerate.",
                "summary_exists": True,
                "status": sitting.summary_status
            })
        
        # Check if already processing
        if sitting.summary_status == "processing":
            return JsonResponse({
                "message": "Summary is already being generated",
                "status": "processing"
            })
        
        # Start generation
        try:
            # Update status to processing
            sitting.summary_status = "processing"
            sitting.save()
            
            # Generate summary using the service directly
            ai_service = get_ai_service()
            result = ai_service.generate_bilingual_summaries_sync(sitting.speech_data)
            
            if result["success"]:
                # Update sitting with generated summaries
                with transaction.atomic():
                    sitting.summary_en = result["summary_en"]
                    sitting.summary_bm = result["summary_bm"]
                    sitting.summary_generated_at = result["generated_at"]
                    sitting.summary_status = "completed"
                    sitting.summary_error = None
                    sitting.save()
                
                return JsonResponse({
                    "success": True,
                    "message": "Summary generated successfully",
                    "summary_en": result["summary_en"],
                    "summary_bm": result["summary_bm"],
                    "generated_at": result["generated_at"].isoformat(),
                    "sitting_id": sitting.sitting_id
                })
            else:
                # Update sitting with error
                with transaction.atomic():
                    sitting.summary_status = "failed"
                    sitting.summary_error = result["error"]
                    sitting.save()
                
                return JsonResponse({
                    "success": False,
                    "error": result["error"]
                })
            
        except Exception as e:
            logger.error(f"Error in summary generation: {e}")
            # Reset status on error
            sitting.summary_status = "failed"
            sitting.summary_error = str(e)
            sitting.save()
            
            return JsonResponse({
                "success": False,
                "error": "Failed to generate summary",
                "details": str(e)
            }, status=500)
    



class SummaryStatusView(APIView):
    """
    API endpoint to check the status of summary generation for a sitting.
    """
    
    def get(self, request) -> JsonResponse:
        """Check summary generation status."""
        house = request.query_params.get("house")
        date = request.query_params.get("date")
        
        if not house or not date:
            return HttpResponseBadRequest("house and date parameters are required")
        
        try:
            from .views import ParliamentaryCycle
            house_int = ParliamentaryCycle.get_integer_value(house)
            if house_int is None:
                return HttpResponseBadRequest("House type not valid.")
            
            import datetime
            date_dt = datetime.datetime.strptime(date, "%Y-%m-%d")
            
            sitting = Sitting.objects.get(date=date_dt, cycle__house=house_int)
            
        except Sitting.DoesNotExist:
            return HttpResponseNotFound("Sitting not found")
        except ValueError:
            return HttpResponseBadRequest("Invalid date format. Use YYYY-MM-DD")
        
        return JsonResponse({
            "sitting_id": sitting.sitting_id,
            "date": sitting.date.isoformat(),
            "filename": sitting.filename,
            "summary_status": sitting.summary_status,
            "summary_exists": bool(sitting.summary_en or sitting.summary_bm),
            "generated_at": sitting.summary_generated_at.isoformat() if sitting.summary_generated_at else None,
            "error": sitting.summary_error
        })


class BulkSummaryView(APIView):
    """
    API endpoint for bulk summary operations.
    """
    
    def post(self, request) -> JsonResponse:
        """Generate summaries for multiple sittings."""
        sittings = request.data.get("sittings", [])
        force_regenerate = request.data.get("force_regenerate", False)
        
        if not sittings:
            return HttpResponseBadRequest("sittings parameter is required")
        
        results = []
        
        for sitting_data in sittings:
            house = sitting_data.get("house")
            date = sitting_data.get("date")
            
            if not house or not date:
                results.append({
                    "house": house,
                    "date": date,
                    "success": False,
                    "error": "Missing house or date"
                })
                continue
            
            try:
                from .views import ParliamentaryCycle
                house_int = ParliamentaryCycle.get_integer_value(house)
                if house_int is None:
                    results.append({
                        "house": house,
                        "date": date,
                        "success": False,
                        "error": "Invalid house type"
                    })
                    continue
                
                import datetime
                date_dt = datetime.datetime.strptime(date, "%Y-%m-%d")
                
                sitting = Sitting.objects.get(date=date_dt, cycle__house=house_int)
                
                # Check if summary already exists and force_regenerate is False
                if not force_regenerate and (sitting.summary_en or sitting.summary_bm):
                    results.append({
                        "house": house,
                        "date": date,
                        "success": True,
                        "message": "Summary already exists",
                        "status": sitting.summary_status
                    })
                    continue
                
                # Check if already processing
                if sitting.summary_status == "processing":
                    results.append({
                        "house": house,
                        "date": date,
                        "success": False,
                        "error": "Summary is already being generated",
                        "status": "processing"
                    })
                    continue
                
                # Start generation
                sitting.summary_status = "processing"
                sitting.save()
                
                # Generate summary using the service directly
                ai_service = get_ai_service()
                result = ai_service.generate_bilingual_summaries_sync(sitting.speech_data)
                
                results.append({
                    "house": house,
                    "date": date,
                    "success": result["success"],
                    "message": result.get("message", ""),
                    "error": result.get("error", ""),
                    "status": sitting.summary_status
                })
                
            except Sitting.DoesNotExist:
                results.append({
                    "house": house,
                    "date": date,
                    "success": False,
                    "error": "Sitting not found"
                })
            except ValueError:
                results.append({
                    "house": house,
                    "date": date,
                    "success": False,
                    "error": "Invalid date format"
                })
            except Exception as e:
                results.append({
                    "house": house,
                    "date": date,
                    "success": False,
                    "error": str(e)
                })
        
        return JsonResponse({
            "results": results,
            "total": len(sittings),
            "successful": len([r for r in results if r["success"]]),
            "failed": len([r for r in results if not r["success"]])
        })
    
 