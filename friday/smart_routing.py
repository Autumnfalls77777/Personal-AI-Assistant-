"""
Smart routing to avoid unnecessary API calls
Routes simple queries to local handlers instead of using Gemini
"""

import re
from datetime import datetime

SIMPLE_RESPONSES = {
    # Greetings
    r"(hello|hi|hey|greetings)": "Hey there! How can I help?",
    r"(how are you|how's it going|whats up)": "I'm doing great! Ready to assist you.",
    r"(good morning|good afternoon|good evening|good night)": "You too! What can I do for you?",
    
    # Thanks
    r"(thanks|thank you|appreciate it|thanks a lot)": "Happy to help! Let me know if you need anything else.",
    
    # Goodbye
    r"(bye|goodbye|see you|talk later|farewell)": "Take care! See you soon.",
    
    # Self references
    r"(what is your name|who are you|who's talking)": "I'm Friday, your personal AI assistant.",
    r"(what can you do|your capabilities|what are you)": "I can chat with you, remember information, and control your computer. Ask me anything!",
}

def handle_simple_query(user_input):
    """
    Check if input matches a simple pre-defined response.
    Returns (is_simple, response) tuple.
    Returns (False, None) if query needs AI processing.
    """
    lower_input = user_input.lower().strip()
    
    for pattern, response in SIMPLE_RESPONSES.items():
        if re.search(pattern, lower_input):
            return True, response
    
    return False, None

def should_use_gemini(user_input):
    """
    Determine if Gemini is needed or if local processing suffices.
    Returns False for simple queries, True for complex ones.
    """
    is_simple, _ = handle_simple_query(user_input)
    return not is_simple
