import os
from pathlib import Path
DATA_DIR = Path(os.environ["HOME"]) / "homehub-beta" / "files-state"
TRANSFERS_DB_PATH = DATA_DIR / "transfers.db"
FILE_ROOTS = {
    "torrents": {"name": "Torrents", "path": Path("/storage/emulated/0/HomeHub-Beta/Torrents")},
    "files": {"name": "Arquivos gerais", "path": Path("/storage/emulated/0/HomeHub-Beta/AHS-Files")},
}
DOWNLOADS_ROOT = FILE_ROOTS["files"]["path"].parent.parent / "Download"
TEST_FILES_ONLY = True
EXTERNAL_QUARANTINE_ENABLED = True
EXTERNAL_UPLOAD_ENABLED = True
EXTERNAL_FILE_OPERATIONS_ENABLED = True
