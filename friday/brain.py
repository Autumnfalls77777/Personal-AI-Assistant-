import asyncio
import time
import warnings
import traceback

# Suppress FutureWarnings for cleaner output
warnings.filterwarnings("ignore", category=FutureWarning)

try:
    import google.generativeai as genai
    GEMINI_AVAILABLE = True
except ImportError:
    GEMINI_AVAILABLE = False
    print("[Warning] google.generativeai not installed. Install with: pip install google-generativeai")

import ollama

from friday.config import AI_PROVIDER, GEMINI_API_KEY, OLLAMA_MODEL, OLLAMA_HOST
from friday.app_config import settings
from friday.memory import (
    add_short_term,
    extract_memory,
    build_context,
)
from friday.cache import cache, get_cache_key
from friday.smart_routing import handle_simple_query
from friday.tools import route_local_intent
from friday.observability import logger, metrics, timed

SYSTEM_PROMPT = """
You are Friday, a highly advanced local personal AI assistant.

Rules:
- Be concise, direct, and conversational.
- Answer directly in 1-2 sentences.
- Never ramble.
- Never repeat the user's question.
- Do not randomly change topics.
- Use context and memories naturally, only if relevant.
- For coding or technical help, be clear and precise.
- Say "I'm not sure" if uncertain.
"""

STOP_WORDS = {"the", "a", "an", "is", "are", "was", "were", "to", "in", "for", "of", "on", "and", "but", "with", "at", "by", "it", "this", "that", "i", "you", "he", "she", "we", "they", "my", "your", "what", "where", "when", "why", "how"}

# Initialize Gemini if available and configured
if AI_PROVIDER == "gemini" and GEMINI_AVAILABLE:
    try:
        genai.configure(api_key=GEMINI_API_KEY)
    except Exception as e:
        print("[ GEMINI ERROR ]")
        print("CONFIGURATION_FAILED")
        print(str(e))
        logger.exception("Could not configure Gemini")


def _gemini_error_category(exc: Exception) -> str:
    """Map Gemini/google exceptions to terminal-friendly failure categories."""
    details = f"{type(exc).__name__} {exc}".lower()
    status_code = getattr(exc, "code", None) or getattr(exc, "status_code", None)

    if "empty response" in details:
        return "EMPTY_RESPONSE"
    if status_code in (401, 403) or "api key" in details or "permission" in details or "unauthenticated" in details:
        return "INVALID_API_KEY"
    if status_code == 429 or "resource_exhausted" in details or "quota" in details:
        return "429 RESOURCE_EXHAUSTED"
    if "rate" in details or "too many requests" in details:
        return "RATE_LIMITED"
    if "timeout" in details or "deadline" in details:
        return "TIMEOUT"
    if "network" in details or "connection" in details or "dns" in details or "unavailable" in details:
        return "NETWORK_ERROR"
    return "API_FAILURE"


def _gemini_fallback(category: str, exc: Exception = None) -> str:
    if category == "429 RESOURCE_EXHAUSTED":
        return "Sorry sir, I'm tired. Please let me sleep."
    if category in {"RATE_LIMITED", "TIMEOUT", "NETWORK_ERROR"}:
        return "Sorry sir, Gemini seems unavailable right now. I'd recommend trying again in a moment."
    if category == "INVALID_API_KEY":
        return "Apologies sir, my Gemini access appears misconfigured at the moment."
    if category == "EMPTY_RESPONSE":
        return "Apologies sir, Gemini returned an empty response. Please try again in a moment."
        
    error_detail = ""
    if settings.debug_mode and exc:
        error_detail = f" The error was: {type(exc).__name__}."
    return f"Sorry sir, I seem unable to think clearly right now.{error_detail}"


def _print_gemini_error(exc: Exception) -> str:
    category = _gemini_error_category(exc)
    print("\n" + "="*50)
    print(f"[ GEMINI ERROR ] Category: {category}")
    print(f"Message: {str(exc) or type(exc).__name__}")
    
    if hasattr(exc, "status_code"):
        print(f"Status Code: {exc.status_code}")
    
    if settings.debug_mode:
        print("\n--- Full Traceback ---")
        traceback.print_exception(type(exc), exc, exc.__traceback__)
    print("="*50 + "\n")
    
    logger.exception("Gemini Error")
    return category


def _usage_value(usage, name: str):
    if not usage:
        return None
    if isinstance(usage, dict):
        return usage.get(name)
    return getattr(usage, name, None)


async def think_with_gemini(full_prompt):
    """Get response from Google Gemini (optimized for minimal tokens)"""
    if not GEMINI_AVAILABLE:
        return "Apologies sir, Gemini is not installed on this system."
    
    start = time.perf_counter()
    prompt_tokens = metrics.estimate_tokens(full_prompt)
    print("[Gemini API] Request started")
    print(f"[TOKENS] Prompt chars: {len(full_prompt)}")
    print(f"[TOKENS] Estimated prompt tokens: {prompt_tokens}")

    try:
        metrics.gemini_calls += 1
        metrics.add_prompt(full_prompt)
        model = genai.GenerativeModel(settings.gemini_model)
        response = await asyncio.wait_for(
            asyncio.to_thread(
                model.generate_content,
                full_prompt,
                generation_config={
                    "temperature": 0.6,
                    "max_output_tokens": settings.max_output_tokens,
                },
            ),
            timeout=settings.tool_timeout_seconds,
        )

        usage = getattr(response, "usage_metadata", None)
        actual_prompt_tokens = _usage_value(usage, "prompt_token_count")
        total_tokens = _usage_value(usage, "total_token_count")
        if actual_prompt_tokens is not None:
            print(f"[TOKENS] Gemini prompt tokens: {actual_prompt_tokens}")
        if total_tokens is not None:
            print(f"[TOKENS] Gemini total tokens: {total_tokens}")

        reply = getattr(response, "text", "")
        if not reply or not reply.strip():
            raise ValueError("Empty response from Gemini")

        reply = reply.strip()
        reply = reply.replace("\n", " ")
        reply = " ".join(reply.split())
        reply = reply.strip()
        
        metrics.add_output(reply)
        print("[Gemini API] Response received")
        print(f"[INFO] Response generated in {time.perf_counter() - start:.1f}s")
        return reply
    except asyncio.TimeoutError as e:
        category = _print_gemini_error(e)
        print(f"[INFO] Response failed in {time.perf_counter() - start:.1f}s")
        return _gemini_fallback(category, e)
    except Exception as e:
        category = _print_gemini_error(e)
        print(f"[INFO] Response failed in {time.perf_counter() - start:.1f}s")
        return _gemini_fallback(category, e)


async def think_with_ollama(full_prompt):
    """Get response from Ollama (Llama) - local and unlimited"""
    client = ollama.AsyncClient(host=OLLAMA_HOST)
    try:
        metrics.ollama_calls += 1
        metrics.add_prompt(full_prompt)
        response = await client.chat(
            model=OLLAMA_MODEL,
            options={
                "num_predict": 100,
                "temperature": 0.6
            },
            messages=[
                {
                    "role": "user",
                    "content": full_prompt
                }
            ]
        )
        
        reply = response["message"]["content"]
        reply = reply.replace("\n", " ")
        reply = " ".join(reply.split())
        reply = reply.strip()
        
        metrics.add_output(reply)
        return reply
    except Exception as e:
        logger.exception("Ollama Error: %s", e)
        return "Apologies sir, my local reasoning system appears unstable at the moment."


async def think(user):
    with timed("think"):
        return await _think(user)


async def _think(user):
    # MEMORY SAVE
    memory_response = extract_memory(user)
    if memory_response:
        return memory_response

    # HANDLE DETERMINISTIC LOCAL INTENTS FIRST (zero AI tokens)
    local_response = await route_local_intent(user)
    if local_response:
        add_short_term(f"User: {user}")
        add_short_term(f"Friday: {local_response}")
        return local_response

    # CHECK CACHE FIRST (saves API calls!)
    cache_key = get_cache_key(user)
    cached_response = cache.get(cache_key)
    if cached_response:
        print("[Cache Hit] Using cached response")
        metrics.cache_hits += 1
        add_short_term(f"User: {user}")
        add_short_term(f"Friday: {cached_response}")
        return cached_response
    
    # HANDLE SIMPLE QUERIES LOCALLY (no API call needed!)
    is_simple, simple_response = handle_simple_query(user)
    if is_simple:
        print("[Local Response] Handling simple query locally")
        metrics.local_routes += 1
        add_short_term(f"User: {user}")
        add_short_term(f"Friday: {simple_response}")
        return simple_response

    if settings.local_only_mode:
        return "Local-only mode is enabled, and this request needs reasoning."
    
    context = build_context(user)
    context_section = f"\n{context}\n" if context else ""
    full_prompt = f"""{SYSTEM_PROMPT}

{context_section}
User: {user}
Friday:"""

    if len(full_prompt) > settings.max_prompt_chars:
        full_prompt = full_prompt[-settings.max_prompt_chars :]

    # ROUTE TO APPROPRIATE AI PROVIDER
    if AI_PROVIDER == "gemini":
        if not GEMINI_AVAILABLE:
            reply = "Apologies sir, Gemini is not installed on this system."
        else:
            print("[Gemini API] Calling Gemini Flash with compressed context")
            reply = await think_with_gemini(full_prompt)
    else:  # ollama
        print("[Ollama] Using local Llama")
        reply = await think_with_ollama(full_prompt)

    # CACHE THE RESPONSE (so repeated questions don't use API calls)
    if not reply.startswith(("Sorry sir,", "Apologies sir,")):
        cache.set(cache_key, reply)

    # SHORT TERM SAVE
    add_short_term(f"User: {user}")
    add_short_term(f"Friday: {reply}")
    metrics.save()

    return reply
