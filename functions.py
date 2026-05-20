import webbrowser
import os

def chill_mode():
    webbrowser.open_new_tab("https://youtube.com")
    webbrowser.open_new_tab("https://altitudesmp.live")

def study_mode():
    os.startfile("spotify")
    os.startfile("discord")
    os.startfile("brave")

# Keyword mappings for mode activation
MODE_KEYWORDS = {
    "chill mode": chill_mode,
    "study mode": study_mode,
}

def activate_mode(user_input):
    """
    Checks if user input contains a mode activation keyword.
    If found, activates the corresponding function.
    
    Returns: (activated, response) tuple
        - activated: True if a mode was activated, False otherwise
        - response: Message describing what was activated or None
    """
    lower_input = user_input.lower()
    
    for keyword, mode_function in MODE_KEYWORDS.items():
        # Check for variations like "activate", "enable", "turn on", etc.
        if keyword in lower_input:
            try:
                mode_function()
                mode_name = keyword.replace(" mode", "").title()
                return True, f"Activating {mode_name} mode."
            except Exception as e:
                return True, f"Error activating {keyword}: {str(e)}"
    
    return False, None