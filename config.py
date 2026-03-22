import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

AGENT_SECRET       = os.getenv("AGENT_SECRET")
GITHUB_TOKEN       = os.getenv("GITHUB_TOKEN")
HEXXY_CALLBACK_URL = os.getenv("HEXXY_CALLBACK_URL", "http://hexxy.hexpi.ca/agent-callback")
MAX_FILES_CHANGED  = 5

REPO_MAP = {
    "cdms": {
        "local_path":     r"C:\Repos\CDMS",
        "github_repo":    "landryjeanluc/CDMS",
        "default_branch": "master"
    },
    "cdecb": {
        "local_path":     r"C:\Repos\CDECB",
        "github_repo":    "landryjeanluic/CDECB",
        "default_branch": "main"
    },
    "tail-activewear": {
        "local_path":     r"C:\Repos\Tailactivewear Website Inventory Updater",
        "github_repo":    "hexpi/tail-activewear",
        "default_branch": "main"
    },
    "peel-mutual": {
        "local_path":     r"C:\Users\johnn\source\repos\PeelBrokerPortal",
        "github_repo":    "landryjeanluc/PeelBrokerPortal",
        "default_branch": "main"
    },
    "hexpi": {
        "local_path":     r"C:\Repos\HexPi",
        "github_repo":    "landryjeanluc/HexPi",
        "default_branch": "main"
    },
}
