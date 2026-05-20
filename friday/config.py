import os
import warnings
from dotenv import load_dotenv
from friday.app_config import settings

# Suppress noisy warnings for cleaner output
warnings.filterwarnings("ignore", category=FutureWarning)
warnings.filterwarnings("ignore", category=UserWarning, module="torch")
warnings.filterwarnings("ignore", message=".*Defaulting repo_id.*")
warnings.filterwarnings("ignore", message=".*unauthenticated requests.*")

# Load environment variables from .env file
load_dotenv()

# AI Provider Configuration
AI_PROVIDER = settings.ai_provider

# Gemini Configuration
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

# Ollama Configuration
OLLAMA_MODEL = settings.ollama_model
OLLAMA_HOST = settings.ollama_host

# Validate configuration
if AI_PROVIDER not in ["gemini", "ollama"]:
    raise ValueError(f"Invalid AI_PROVIDER: {AI_PROVIDER}. Must be 'gemini' or 'ollama'")

if AI_PROVIDER == "gemini" and not GEMINI_API_KEY:
    raise ValueError("GEMINI_API_KEY is required in .env file when using Gemini provider")

print(f"[Config] AI Provider: {AI_PROVIDER.upper()}")
