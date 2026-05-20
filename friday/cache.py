import json
import os
from datetime import datetime, timedelta
from pathlib import Path

CACHE_FILE = "friday/response_cache.json"
CACHE_EXPIRY_HOURS = 24
UNCACHEABLE_RESPONSES = {
    "I'm sorry, I'm having trouble thinking right now.",
}

class ResponseCache:
    def __init__(self):
        self.cache_file = CACHE_FILE
        self.load_cache()
    
    def load_cache(self):
        """Load cache from file"""
        if os.path.exists(self.cache_file):
            try:
                with open(self.cache_file, 'r') as f:
                    self.cache = json.load(f)
            except:
                self.cache = {}
        else:
            self.cache = {}
    
    def save_cache(self):
        """Save cache to file"""
        try:
            with open(self.cache_file, 'w') as f:
                json.dump(self.cache, f)
        except:
            pass
    
    def get(self, key):
        """Get cached response if not expired"""
        if key in self.cache:
            entry = self.cache[key]
            expiry = datetime.fromisoformat(entry['expiry'])
            if datetime.now() < expiry:
                response = entry['response']
                if response in UNCACHEABLE_RESPONSES:
                    del self.cache[key]
                    self.save_cache()
                    return None
                return response
            else:
                del self.cache[key]
                self.save_cache()
        return None
    
    def set(self, key, response):
        """Cache a response"""
        if response in UNCACHEABLE_RESPONSES or response.startswith(("Sorry sir,", "Apologies sir,")):
            return
        self.cache[key] = {
            'response': response,
            'expiry': (datetime.now() + timedelta(hours=CACHE_EXPIRY_HOURS)).isoformat()
        }
        self.save_cache()
    
    def clear_expired(self):
        """Remove expired entries"""
        now = datetime.now()
        expired = [k for k, v in self.cache.items() 
                   if datetime.fromisoformat(v['expiry']) < now]
        for k in expired:
            del self.cache[k]
        if expired:
            self.save_cache()

cache = ResponseCache()

def get_cache_key(user_input):
    """Generate cache key from user input"""
    return user_input.lower().strip()
