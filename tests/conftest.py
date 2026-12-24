import os
import sys

# Pastikan folder Desktop/ ada di sys.path agar test dapat dijalankan dari
# direktori mana pun (pytest rootdir tidak selalu sama dengan cwd).
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)
