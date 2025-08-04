import os
import json
import logging
import re
from typing import Optional, Dict, Any, List, Tuple
from datetime import datetime

import openai
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)


class AISummarizationService:
    """Service for generating AI summaries of parliament hansards using OpenAI."""
    
    def __init__(self):
        # Get configuration from environment variables (set by Django settings)
        self.api_key = os.getenv("OPENAI_API_KEY")
        self.base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
        self.model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
        self.max_tokens = int(os.getenv("OPENAI_MAX_TOKENS", "2000"))
        self.chunk_size = int(os.getenv("OPENAI_CHUNK_SIZE", "6000"))
        self.chunk_overlap = int(os.getenv("OPENAI_CHUNK_OVERLAP", "500"))
        self.max_chunks = int(os.getenv("OPENAI_MAX_CHUNKS", "10"))
        
        # Initialize client only if API key is available
        if self.api_key:
            try:
                # Try to create client with minimal configuration to avoid proxy issues
                import httpx
                
                # Create a custom httpx client without proxy settings
                http_client = httpx.Client(
                    timeout=httpx.Timeout(30.0),
                    follow_redirects=True
                )
                
                # Use the custom client with OpenAI
                self.client = openai.OpenAI(
                    api_key=self.api_key,
                    http_client=http_client
                )
                logger.info(f"OpenAI client initialized with model: {self.model}")
            except Exception as e:
                logger.error(f"Failed to initialize OpenAI client: {e}")
                # Try fallback without custom http_client
                try:
                    self.client = openai.OpenAI(api_key=self.api_key)
                    logger.info(f"OpenAI client initialized with fallback method")
                except Exception as e2:
                    logger.error(f"Fallback OpenAI client initialization also failed: {e2}")
                    self.client = None
        else:
            self.client = None
            logger.warning("OpenAI API key not set. AI summarization will not be available.")
    
    def _extract_speech_text(self, speech_data: str) -> str:
        """Extract and concatenate speech text from speech_data JSON."""
        try:
            speeches = json.loads(speech_data)
            if not speeches:
                return ""
            
            # Flatten the nested structure and extract speech text
            speech_texts = []
            
            def extract_speeches_recursive(data):
                if isinstance(data, list):
                    for item in data:
                        extract_speeches_recursive(item)
                elif isinstance(data, dict):
                    # Check if this dict has a "speech" key
                    if "speech" in data and data["speech"]:
                        # Only include non-annotation speeches
                        if not data.get("is_annotation", False):
                            speech_texts.append(data["speech"])
                    # Recursively process nested structures
                    for value in data.values():
                        if isinstance(value, (list, dict)):
                            extract_speeches_recursive(value)
            
            extract_speeches_recursive(speeches)
            
            # Join all speeches with proper spacing
            full_text = " ".join(speech_texts)
            
            logger.info(f"Extracted {len(speech_texts)} speech items, total length: {len(full_text)}")
            
            return full_text
            
        except (json.JSONDecodeError, KeyError) as e:
            logger.error(f"Error extracting speech text: {e}")
            return ""
    
    def _chunk_text(self, text: str) -> List[str]:
        """Split long text into manageable chunks for processing."""
        if len(text) <= self.chunk_size:
            return [text]
        
        chunks = []
        start = 0
        
        while start < len(text) and len(chunks) < self.max_chunks:
            end = start + self.chunk_size
            
            # Try to break at sentence boundaries
            if end < len(text):
                # Look for sentence endings within the last 200 characters
                search_start = max(start + self.chunk_size - 200, start)
                search_end = min(end + 200, len(text))
                search_text = text[search_start:search_end]
                
                # Find sentence boundaries (period, exclamation, question mark followed by space)
                sentence_endings = list(re.finditer(r'[.!?]\s+', search_text))
                
                if sentence_endings:
                    # Use the last sentence ending within the chunk
                    last_ending = sentence_endings[-1]
                    end = search_start + last_ending.end()
            
            chunk = text[start:end].strip()
            if chunk:
                chunks.append(chunk)
            
            # Move start position with overlap
            start = end - self.chunk_overlap
            if start >= len(text):
                break
        
        logger.info(f"Split text into {len(chunks)} chunks")
        return chunks
    
    def _generate_chunk_summary_prompt(self, chunk_text: str, chunk_num: int, total_chunks: int, language: str = "English") -> str:
        """Generate the prompt for summarizing a single chunk."""
        if language.lower() == "bahasa malaysia":
            return f"""Berdasarkan bahagian {chunk_num} daripada {total_chunks} teks perbahasan parlimen Malaysia berikut, buat ringkasan yang komprehensif dalam Bahasa Malaysia:

Bahagian {chunk_num}:
{chunk_text}

Arahan:
1. Buat ringkasan dalam format bullet points (•) yang jelas dan objektif
2. Fokus pada isu-isu utama yang dibincangkan dalam bahagian ini
3. Kenal pasti keputusan atau resolusi penting
4. Gunakan bahasa formal yang sesuai untuk dokumen parlimen
5. Setiap bullet point hendaklah ringkas dan fokus pada satu perkara utama
6. Jangan masukkan pendapat peribadi atau tafsiran
7. Ringkasan ini akan digabungkan dengan bahagian lain untuk membentuk ringkasan lengkap

Format ringkasan:
• [Perkara utama 1]
• [Perkara utama 2]
• [Perkara utama 3]
• [dan seterusnya...]

Ringkasan Bahagian {chunk_num}:"""
        else:
            return f"""Based on part {chunk_num} of {total_chunks} of the following Malaysian parliamentary debate text, create a comprehensive summary in English:

Part {chunk_num}:
{chunk_text}

Instructions:
1. Create a summary in bullet point format (•) that is clear and objective
2. Focus on the main issues discussed in this part
3. Identify important decisions or resolutions
4. Use formal language appropriate for parliamentary documents
5. Each bullet point should be concise and focus on one main point
6. Do not include personal opinions or interpretations
7. This summary will be combined with other parts to form a complete summary

Summary format:
• [Main point 1]
• [Main point 2]
• [Main point 3]
• [and so on...]

Part {chunk_num} Summary:"""
    
    def _generate_final_summary_prompt(self, chunk_summaries: List[str], language: str = "English") -> str:
        """Generate the prompt for creating a final summary from chunk summaries."""
        combined_summaries = "\n\n".join([f"Bahagian {i+1}:\n{summary}" for i, summary in enumerate(chunk_summaries)])
        
        if language.lower() == "bahasa malaysia":
            return f"""Berdasarkan ringkasan bahagian-bahagian perbahasan parlimen Malaysia berikut, buat ringkasan akhir yang komprehensif dan bersepadu dalam Bahasa Malaysia:

Ringkasan Bahagian-bahagian:
{combined_summaries}

Arahan:
1. Gabungkan semua bahagian untuk membentuk ringkasan yang koheren dan lengkap
2. Fokus pada isu-isu utama yang dibincangkan dalam keseluruhan sesi
3. Kenal pasti keputusan atau resolusi penting
4. Gunakan bahasa formal yang sesuai untuk dokumen parlimen
5. Ringkasan akhir hendaklah dalam format bullet points (•) yang teratur
6. Jangan masukkan pendapat peribadi atau tafsiran
7. Pastikan ringkasan mengalir dengan baik dan tidak berulang
8. Setiap bullet point hendaklah ringkas dan fokus pada satu perkara utama

Format ringkasan akhir:
• [Perkara utama 1]
• [Perkara utama 2]
• [Perkara utama 3]
• [dan seterusnya...]

Ringkasan Akhir:"""
        else:
            return f"""Based on the following part summaries of Malaysian parliamentary debate, create a comprehensive and integrated final summary in English:

Part Summaries:
{combined_summaries}

Instructions:
1. Combine all parts to form a coherent and complete summary
2. Focus on the main issues discussed throughout the entire session
3. Identify important decisions or resolutions
4. Use formal language appropriate for parliamentary documents
5. Final summary should be in organized bullet point format (•)
6. Do not include personal opinions or interpretations
7. Ensure the summary flows well and avoids repetition
8. Each bullet point should be concise and focus on one main point

Final summary format:
• [Main point 1]
• [Main point 2]
• [Main point 3]
• [and so on...]

Final Summary:"""
    
    def _generate_translation_prompt(self, text: str, target_language: str) -> str:
        """Generate the prompt for translation."""
        if target_language.lower() == "bahasa malaysia":
            return f"""Translate the following English text to Bahasa Malaysia. Maintain the formal tone and parliamentary context:

English Text:
{text}

Bahasa Malaysia Translation:"""
        else:
            return f"""Translate the following Bahasa Malaysia text to English. Maintain the formal tone and parliamentary context:

Bahasa Malaysia Text:
{text}

English Translation:"""
    
    async def _summarize_chunk(self, chunk_text: str, chunk_num: int, total_chunks: int, language: str = "English") -> Optional[str]:
        """Summarize a single chunk of text."""
        try:
            prompt = self._generate_chunk_summary_prompt(chunk_text, chunk_num, total_chunks, language)
            
            response = await self.client.chat.completions.acreate(
                model=self.model,
                messages=[
                    {
                        "role": "system",
                        "content": "You are an expert parliamentary analyst specializing in Malaysian parliamentary proceedings. Provide clear, objective summaries of parliamentary debate sections."
                    },
                    {
                        "role": "user",
                        "content": prompt
                    }
                ],
                max_tokens=self.max_tokens,
                temperature=0.3,
            )
            
            summary = response.choices[0].message.content.strip()
            logger.info(f"Successfully generated summary for chunk {chunk_num}/{total_chunks}")
            return summary
            
        except Exception as e:
            logger.error(f"Error generating summary for chunk {chunk_num}: {e}")
            return None
    
    async def _create_final_summary(self, chunk_summaries: List[str], language: str = "English") -> Optional[str]:
        """Create a final summary from chunk summaries."""
        try:
            prompt = self._generate_final_summary_prompt(chunk_summaries, language)
            
            response = await self.client.chat.completions.acreate(
                model=self.model,
                messages=[
                    {
                        "role": "system",
                        "content": "You are an expert parliamentary analyst specializing in Malaysian parliamentary proceedings. Create comprehensive final summaries by combining multiple section summaries."
                    },
                    {
                        "role": "user",
                        "content": prompt
                    }
                ],
                max_tokens=self.max_tokens,
                temperature=0.3,
            )
            
            summary = response.choices[0].message.content.strip()
            logger.info("Successfully generated final summary")
            return summary
            
        except Exception as e:
            logger.error(f"Error generating final summary: {e}")
            return None
    
    async def generate_summary(self, speech_data: str, language: str = "English") -> Optional[str]:
        """Generate AI summary for the given speech data using chunking for long documents."""
        if not self.client:
            logger.error("OpenAI client not initialized. Please set OPENAI_API_KEY environment variable.")
            return None
            
        try:
            speech_text = self._extract_speech_text(speech_data)
            if not speech_text:
                logger.warning("No speech text extracted for summarization")
                return None
            
            logger.info(f"Extracted {len(speech_text)} characters of speech text")
            
            # Check if text is long enough to need chunking
            if len(speech_text) <= self.chunk_size:
                # Use simple summarization for short texts
                prompt = self._generate_chunk_summary_prompt(speech_text, 1, 1, language)
                
                response = await self.client.chat.completions.acreate(
                    model=self.model,
                    messages=[
                        {
                            "role": "system",
                            "content": "You are an expert parliamentary analyst specializing in Malaysian parliamentary proceedings. Provide clear, objective summaries of parliamentary debates."
                        },
                        {
                            "role": "user",
                            "content": prompt
                        }
                    ],
                    max_tokens=self.max_tokens,
                    temperature=0.3,
                )
                
                summary = response.choices[0].message.content.strip()
                logger.info("Successfully generated summary for short text")
                return summary
            else:
                # Use chunking for long texts
                chunks = self._chunk_text(speech_text)
                logger.info(f"Processing {len(chunks)} chunks for summarization")
                
                # Summarize each chunk
                chunk_summaries = []
                for i, chunk in enumerate(chunks):
                    chunk_summary = await self._summarize_chunk(chunk, i + 1, len(chunks), language)
                    if chunk_summary:
                        chunk_summaries.append(chunk_summary)
                    else:
                        logger.warning(f"Failed to summarize chunk {i + 1}")
                
                if not chunk_summaries:
                    logger.error("No chunk summaries generated")
                    return None
                
                # Create final summary from chunk summaries
                final_summary = await self._create_final_summary(chunk_summaries, language)
                return final_summary
            
        except Exception as e:
            logger.error(f"Error generating {language} summary: {e}")
            return None
    
    async def translate_summary(self, summary: str, target_language: str) -> Optional[str]:
        """Translate a summary to the target language."""
        if not self.client:
            logger.error("OpenAI client not initialized. Please set OPENAI_API_KEY environment variable.")
            return None
            
        try:
            prompt = self._generate_translation_prompt(summary, target_language)
            
            response = await self.client.chat.completions.acreate(
                model=self.model,
                messages=[
                    {
                        "role": "system",
                        "content": "You are a professional translator specializing in parliamentary and government documents. Provide accurate translations while maintaining the formal tone."
                    },
                    {
                        "role": "user",
                        "content": prompt
                    }
                ],
                max_tokens=self.max_tokens,
                temperature=0.2,  # Very low temperature for translation accuracy
            )
            
            translation = response.choices[0].message.content.strip()
            logger.info(f"Successfully translated summary to {target_language}")
            return translation
            
        except Exception as e:
            logger.error(f"Error translating summary to {target_language}: {e}")
            return None
    
    async def generate_bilingual_summaries(self, speech_data: str) -> Dict[str, Any]:
        """Generate summaries in both English and Bahasa Malaysia."""
        if not self.client:
            return {
                "success": False,
                "error": "OpenAI API key not configured. Please set OPENAI_API_KEY environment variable."
            }
            
        try:
            # Generate English summary first
            summary_en = await self.generate_summary(speech_data, "English")
            if not summary_en:
                return {
                    "success": False,
                    "error": "Failed to generate English summary"
                }
            
            # Translate to Bahasa Malaysia
            summary_bm = await self.translate_summary(summary_en, "Bahasa Malaysia")
            if not summary_bm:
                return {
                    "success": False,
                    "error": "Failed to translate summary to Bahasa Malaysia"
                }
            
            return {
                "success": True,
                "summary_en": summary_en,
                "summary_bm": summary_bm,
                "generated_at": timezone.now()
            }
            
        except Exception as e:
            logger.error(f"Error generating bilingual summaries: {e}")
            return {
                "success": False,
                "error": str(e)
            }


    def generate_bilingual_summaries_sync(self, speech_data: str) -> Dict[str, Any]:
        """
        Synchronous version of generate_bilingual_summaries for use in Django views.
        
        Args:
            speech_data: JSON string containing speech data
            
        Returns:
            Dict with success status, summaries, and metadata
        """
        try:
            logger.info(f"Starting bilingual summary generation. Speech data length: {len(speech_data)}")
            
            if not self.client:
                logger.error("OpenAI client not initialized")
                return {
                    "success": False,
                    "error": "OpenAI client not initialized. Please check API key configuration."
                }
            
            # Extract text from speech data
            full_text = self._extract_speech_text(speech_data)
            if not full_text.strip():
                logger.error("No speech text extracted")
                return {
                    "success": False,
                    "error": "No speech text found in the provided data."
                }
            
            logger.info(f"Generating bilingual summaries for text of length: {len(full_text)}")
            
            # Generate English summary first
            english_summary = self.generate_summary_sync(full_text, "English")
            if not english_summary:
                logger.error("Failed to generate English summary")
                return {
                    "success": False,
                    "error": "Failed to generate English summary."
                }
            
            logger.info(f"English summary generated successfully, length: {len(english_summary)}")
            
            # Translate to Bahasa Malaysia
            bm_summary = self.translate_summary_sync(english_summary, "Bahasa Malaysia")
            if not bm_summary:
                logger.error("Failed to translate to Bahasa Malaysia")
                return {
                    "success": False,
                    "error": "Failed to translate summary to Bahasa Malaysia."
                }
            
            logger.info(f"BM summary generated successfully, length: {len(bm_summary)}")
            
            return {
                "success": True,
                "summary_en": english_summary,
                "summary_bm": bm_summary,
                "generated_at": timezone.now(),
                "text_length": len(full_text)
            }
            
        except Exception as e:
            logger.error(f"Error generating bilingual summaries: {e}")
            return {
                "success": False,
                "error": str(e)
            }

    def generate_summary_sync(self, speech_text: str, language: str = "English") -> Optional[str]:
        """Synchronous version of generate_summary."""
        try:
            if not self.client:
                logger.error("OpenAI client not initialized. Please set OPENAI_API_KEY environment variable.")
                return None
            
            # speech_text is already extracted text, not JSON
            if not speech_text.strip():
                logger.warning("No speech text provided.")
                return None
            
            logger.info(f"Generating {language} summary for text of length: {len(speech_text)}")
            
            # Use chunking for long texts
            chunks = self._chunk_text(speech_text)
            logger.info(f"Processing {len(chunks)} chunks for summarization")
            
            # Summarize each chunk
            chunk_summaries = []
            for i, chunk in enumerate(chunks):
                chunk_summary = self._summarize_chunk_sync(chunk, i + 1, len(chunks), language)
                if chunk_summary:
                    chunk_summaries.append(chunk_summary)
                else:
                    logger.warning(f"Failed to summarize chunk {i + 1}")
            
            if not chunk_summaries:
                logger.error("No chunk summaries generated")
                return None
            
            # Create final summary from chunk summaries
            final_summary = self._create_final_summary_sync(chunk_summaries, language)
            return final_summary
            
        except Exception as e:
            logger.error(f"Error generating {language} summary: {e}")
            return None

    def _summarize_chunk_sync(self, chunk_text: str, chunk_num: int, total_chunks: int, language: str = "English") -> Optional[str]:
        """Synchronous version of _summarize_chunk."""
        try:
            prompt = self._generate_chunk_summary_prompt(chunk_text, chunk_num, total_chunks, language)
            
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {
                        "role": "system",
                        "content": "You are a professional parliamentary analyst. Provide concise, accurate summaries of parliamentary proceedings."
                    },
                    {
                        "role": "user",
                        "content": prompt
                    }
                ],
                max_tokens=self.max_tokens,
                temperature=0.3,
            )
            
            summary = response.choices[0].message.content.strip()
            logger.info(f"Successfully summarized chunk {chunk_num}/{total_chunks}")
            return summary
            
        except Exception as e:
            logger.error(f"Error summarizing chunk {chunk_num}: {e}")
            return None

    def _create_final_summary_sync(self, chunk_summaries: List[str], language: str = "English") -> Optional[str]:
        """Synchronous version of _create_final_summary."""
        try:
            prompt = self._generate_final_summary_prompt(chunk_summaries, language)
            
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {
                        "role": "system",
                        "content": "You are a professional parliamentary analyst. Create comprehensive summaries from multiple chunk summaries."
                    },
                    {
                        "role": "user",
                        "content": prompt
                    }
                ],
                max_tokens=self.max_tokens,
                temperature=0.3,
            )
            
            final_summary = response.choices[0].message.content.strip()
            logger.info(f"Successfully created final {language} summary")
            return final_summary
            
        except Exception as e:
            logger.error(f"Error creating final summary: {e}")
            return None

    def translate_summary_sync(self, summary: str, target_language: str) -> Optional[str]:
        """Synchronous version of translate_summary."""
        if not self.client:
            logger.error("OpenAI client not initialized. Please set OPENAI_API_KEY environment variable.")
            return None
            
        try:
            prompt = self._generate_translation_prompt(summary, target_language)
            
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {
                        "role": "system",
                        "content": "You are a professional translator specializing in parliamentary and government documents. Provide accurate translations while maintaining the formal tone."
                    },
                    {
                        "role": "user",
                        "content": prompt
                    }
                ],
                max_tokens=self.max_tokens,
                temperature=0.2,  # Very low temperature for translation accuracy
            )
            
            translation = response.choices[0].message.content.strip()
            logger.info(f"Successfully translated summary to {target_language}")
            return translation
            
        except Exception as e:
            logger.error(f"Error translating summary to {target_language}: {e}")
            return None


# Global instance for reuse - initialize lazily to avoid startup issues
ai_service = None

def get_ai_service():
    """Get the AI service instance, creating it if needed."""
    global ai_service
    if ai_service is None:
        ai_service = AISummarizationService()
    return ai_service 