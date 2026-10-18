"""Entry point used by PyInstaller."""

import multiprocessing
import sys

from rayonite.app import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
