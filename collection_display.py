"""Display metadata per collection (presentation data not stored in WorkflowConfig).

Standalone so it can be imported freely (by generate_share_pages.py, etc.)
without pulling in supabase_sync.py, which connects to Supabase on import.
"""

COLLECTION_DISPLAY = {
    "sonic_twist": {
        "name": "Sonic Twist",
        "artist": "Jackie Puppet Band",
        "color": "#3b82f6",
        "description": "Sonic Twist newsletter archive with audio tracks and lyrics"
    },
    "even_more_cake": {
        "name": "Even More Cake",
        "artist": "Jackie Puppet Band",
        "color": "#ec4899",
        "description": "Even More Cake radio show archives"
    },
    "off_the_grid": {
        "name": "Off the Grid",
        "artist": "Jackie Puppet Band",
        "color": "#10b981",
        "description": "Off the Grid radio show archives"
    },
    "mixed_nuts": {
        "name": "Mixed Nuts",
        "artist": "Jackie Puppet Band",
        "color": "#f59e0b",
        "description": "One-off tracks and miscellaneous recordings"
    },
    "nice_threads": {
        "name": "Nice Threads",
        "artist": "Jackie Puppet Band",
        "color": "#facc15",
        "description": "Thematic, dramatic trips through the Puppetscape"
    },
    "snooparoni_files": {
        "name": "The Snooparoni Files",
        "artist": "Jackie Puppet Band",
        "color": "#a855f7",
        "description": "Detective Snooparoni and the cases that define him"
    },
    "halloween_files": {
        "name": "The Halloween Files",
        "artist": "Jackie Puppet Band",
        "color": "#f97316",
        "description": "The Jackie Puppet Band's Halloween songs"
    },
    "smores": {
        "name": "S'Mores",
        "artist": "Jackie Puppet Band",
        "color": "#ff9f43",
        "description": "S'Mores radio show archives"
    },
}
