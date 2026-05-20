# SETUP INSTRUCTIONS

## Quick Start

### 1. Install Dependencies

Your project has limited disk space. Install only essential packages:

```powershell
python -m pip install google-generativeai python-dotenv
```

Or install all at once:
```powershell
python -m pip install -r requirements.txt
```

### 2. Get Your Gemini API Key

1. Go to https://aistudio.google.com/app/apikeys
2. Click "Create API Key"
3. Copy the key

### 3. Configure .env File

Edit the `.env` file in the project root with your API key:

```
AI_PROVIDER=gemini
GEMINI_API_KEY=your_actual_key_here
```

### 4. Run the Project

```powershell
python main.py
```

---

## Optimization Features (Gemini Cost Saving)

Your project now has multiple optimizations to minimize API usage:

### 1. **Smart Response Caching**
- Identical questions are answered from cache (no API call!)
- Cache expires after 24 hours
- Responses stored in `friday/response_cache.json`

### 2. **Local Simple Query Handling**
- Greetings, thanks, goodbyes handled locally
- No API call for: "Hi", "Thanks", "How are you?", etc.
- See `friday/smart_routing.py` for full list

### 3. **Token Optimization**
- Response limited to 150 tokens max (faster, cheaper)
- Memory limited to 10 recent entries (reduces prompt size)
- Recent context limited to 3 messages
- Shorter prompts = fewer tokens = lower cost

### 4. **Intelligent Routing**
- Simple queries use local handlers
- Complex queries use Gemini
- Automatic fallback if API fails

---

## Switching Between Providers

### Use Gemini (Cloud, Free Tier - Recommended)

Edit `.env`:
```
AI_PROVIDER=gemini
GEMINI_API_KEY=your_gemini_api_key
```

### Use Ollama/Llama (Local, Unlimited, No Cost)

Edit `.env`:
```
AI_PROVIDER=ollama
```

Make sure Ollama is running:
```powershell
ollama serve
```

Switch back to Gemini anytime by changing `.env` to `AI_PROVIDER=gemini`

---

## Troubleshooting

### "ModuleNotFoundError: No module named 'google.generativeai'"
- Install: `pip install google-generativeai`

### "GEMINI_API_KEY is required"
- Check that `GEMINI_API_KEY` is set in `.env` file
- Make sure it's your actual API key, not a placeholder

### "Failed to connect to Ollama"
- Make sure Ollama is running: `ollama serve`
- Check that `OLLAMA_HOST` matches your Ollama configuration

### Disk space low?
- The project is optimized for minimal storage
- If needed, delete `friday/response_cache.json` to free ~1MB
- Delete old logs/audio files

---

## How the Optimization Works

```
User Input
    ↓
1. Check Memory Save
    ↓ (if found, return)
    ↓
2. Check Cache (saves API calls!)
    ↓ (if found, return)
    ↓
3. Check Simple Query List (handles locally!)
    ↓ (if found, return)
    ↓
4. Call Gemini/Ollama (only if needed!)
    ↓
5. Cache & Save Response
```

This means most conversations use ZERO API calls after the first response!

---

## Monitoring API Usage

When Friday responds, you'll see console output:
- `[Cache Hit]` - Used cached response (no API cost)
- `[Local Response]` - Handled locally (no API cost)
- `[Gemini API]` - Called Gemini (uses 1 API call)
- `[Ollama]` - Used local Ollama (no cost)

